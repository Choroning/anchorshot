import hashlib
import hmac
from http.cookies import SimpleCookie
import secrets
import threading
import time
from collections import defaultdict, deque
from urllib.parse import urlsplit

from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, RedirectResponse

from . import config

DEMO_COOKIE = 'as_demo'
DESK_COOKIE = 'ol_desk'
SESSION_SECONDS = 2 * 60 * 60
_attempts = defaultdict(deque)
_lock = threading.Lock()
processing = threading.BoundedSemaphore(1)


def validate_settings():
    if not config.PUBLIC_MODE:
        return
    if len(config.DESK_PASSCODE) < 16 or config.DESK_PASSCODE == '21jo':
        raise RuntimeError('공개 시연에는 16자 이상의 관리자 암호가 필요합니다.')
    if len(config.INVITE_CODE) < 12 or config.INVITE_CODE == config.DESK_PASSCODE:
        raise RuntimeError('관리자 암호와 다른 12자 이상의 초대코드가 필요합니다.')
    if len(config.SESSION_SECRET) < 32:
        raise RuntimeError('세션 서명 비밀값이 너무 짧습니다.')


def issue_session(kind):
    body = f'{int(time.time()) + SESSION_SECONDS}.{secrets.token_hex(16)}'
    signature = hmac.new(config.SESSION_SECRET.encode(), f'{kind}:{body}'.encode(), hashlib.sha256).hexdigest()
    return f'{body}.{signature}'


def valid_session(token, kind):
    try:
        expiry, nonce, signature = token.split('.')
        if len(nonce) != 32 or not int(time.time()) < int(expiry) <= int(time.time()) + SESSION_SECONDS:
            return False
        expected = hmac.new(config.SESSION_SECRET.encode(), f'{kind}:{expiry}.{nonce}'.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(signature.encode(), expected.encode())
    except (ValueError, AttributeError):
        return False


def rate_allowed(client, login=False):
    now = time.monotonic()
    key = (client, login)
    with _lock:
        if len(_attempts) > 1024:
            for old in list(_attempts):
                if not _attempts[old] or _attempts[old][-1] < now - 60:
                    del _attempts[old]
        bucket = _attempts[key]
        while bucket and bucket[0] < now - 60:
            bucket.popleft()
        if len(bucket) >= (6 if login else 30):
            return False
        bucket.append(now)
        return True


class SecurityMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        headers = {k.lower(): v for k, v in scope['headers']}
        path, method = scope['path'], scope['method']
        is_post = method in ('POST', 'PUT', 'PATCH')
        body_limit = config.MAX_UPLOAD_BYTES + 65536 if path in ('/api/tips', '/api/verify') else 8192
        try:
            if is_post and int(headers.get(b'content-length', b'0')) > body_limit:
                return await JSONResponse({'error': '요청이 너무 큽니다. 사진은 8MB 이하로 올려 주세요.'}, 413)(scope, receive, send)
        except ValueError:
            return await JSONResponse({'error': '잘못된 요청 길이입니다.'}, 400)(scope, receive, send)

        if config.PUBLIC_MODE:
            cookies = SimpleCookie()
            try:
                cookies.load(headers.get(b'cookie', b'').decode('latin-1'))
            except Exception:
                pass
            def token(name):
                return cookies[name].value if name in cookies else ''
            allowed = valid_session(token(DEMO_COOKIE), 'demo') or valid_session(token(DESK_COOKIE), 'desk')
            entry = path in ('/healthz', '/demo', '/desk', '/api/demo/login', '/api/desk/login') or path.startswith('/static/')
            if not allowed and not entry:
                response = JSONResponse({'error': '초대코드로 먼저 접속해 주세요.'}, 401) if path.startswith(('/api/', '/files/')) else RedirectResponse('/demo', 303)
                return await response(scope, receive, send)
            if is_post:
                origin = headers.get(b'origin', b'').decode('latin-1')
                host = headers.get(b'host', b'').decode('latin-1')
                if origin and urlsplit(origin).netloc not in (host, urlsplit(config.PUBLIC_BASE_URL).netloc):
                    return await JSONResponse({'error': '다른 사이트에서 보낸 요청입니다.'}, 403)(scope, receive, send)
                client = (scope.get('client') or ('unknown', 0))[0]
                if not rate_allowed(client, path.endswith('/login')):
                    return await JSONResponse({'error': '요청이 많습니다. 1분 후 다시 시도해 주세요.'}, 429, headers={'Retry-After': '60'})(scope, receive, send)

        received = 0
        async def limited_receive():
            nonlocal received
            message = await receive()
            if message['type'] == 'http.request':
                received += len(message.get('body', b''))
                if is_post and received > body_limit:
                    raise HTTPException(413, '요청이 너무 큽니다.')
            return message

        async def secured_send(message):
            if message['type'] == 'http.response.start':
                message['headers'] = list(message.get('headers', [])) + [
                    (b'x-content-type-options', b'nosniff'),
                    (b'x-frame-options', b'DENY'),
                    (b'referrer-policy', b'no-referrer'),
                    (b'permissions-policy', b'camera=(self), geolocation=(self), microphone=()'),
                ]
                if path.startswith(('/api/', '/files/', '/receipt/', '/r/')) or path == '/demo':
                    message['headers'].append((b'cache-control', b'no-store'))
                if config.PUBLIC_MODE:
                    message['headers'].append((b'strict-transport-security', b'max-age=31536000'))
            await send(message)
        await self.app(scope, limited_receive, secured_send)
