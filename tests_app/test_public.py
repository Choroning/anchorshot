from concurrent.futures import ThreadPoolExecutor
import io
import threading

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from app import config, db, security, service, c2pa_svc
from app.main import app
from tests_app.test_api import jpeg, trusted_photo


@pytest.fixture
def public(monkeypatch):
    monkeypatch.setattr(config, 'PUBLIC_MODE', True)
    monkeypatch.setattr(config, 'DESK_PASSCODE', 'tests-only-admin-password')
    monkeypatch.setattr(config, 'INVITE_CODE', 'tests-only-invite-code')
    monkeypatch.setattr(config, 'SESSION_SECRET', 'tests-only-session-secret-' * 3)
    security._attempts.clear()
    with TestClient(app, base_url='https://testserver') as client:
        yield client


def invite(client):
    assert client.post('/api/demo/login', json={'code': config.INVITE_CODE}).status_code == 200


def admin(client):
    assert client.post('/api/desk/login', json={'passcode': config.DESK_PASSCODE}).status_code == 200


def upload(client, seed, **form):
    result = client.post('/api/tips', data={'slug': 'jebo', **form},
                         files={'file': ('photo.jpg', jpeg(seed, exif=False), 'image/jpeg')})
    assert result.status_code == 200, result.text
    return result.json()['code']


def test_public_gate_and_admin_separation(public):
    assert public.get('/healthz').status_code == 200
    assert public.get('/t/jebo', follow_redirects=False).status_code == 303
    assert public.post('/api/live/nonce').status_code == 401
    invite(public)
    assert public.get('/t/jebo').status_code == 200
    assert public.get('/api/desk/tips').status_code == 401
    code = upload(public, 201)
    assert public.get(f'/files/{code}/original.jpg').status_code == 401
    assert public.get(f'/files/{code}/entry.json').status_code == 401
    admin(public)
    assert public.get(f'/files/{code}/original.jpg').status_code == 200


def test_bad_login_is_limited_and_cookie_is_secure(public):
    for _ in range(6):
        assert public.post('/api/demo/login', json={'code': 'wrong'}).status_code == 401
    assert public.post('/api/demo/login', json={'code': 'wrong'}).status_code == 429
    security._attempts.clear()
    response = public.post('/api/demo/login', json={'code': config.INVITE_CODE})
    cookie = response.headers['set-cookie'].lower()
    assert 'httponly' in cookie and 'secure' in cookie and 'samesite=strict' in cookie
    assert not security.valid_session('9999999999.bad.signature', 'demo')
    assert public.post('/api/desk/login', json={'passcode': '틀린 암호'}).status_code == 401


def test_cross_site_upload_and_large_request_rejected(public):
    invite(public)
    assert public.post('/api/live/nonce', headers={'Origin': 'https://unrelated.invalid'}).status_code == 403
    response = public.post('/api/verify', content=b'large', headers={'Content-Length': str(10 * 1024 * 1024)})
    assert response.status_code == 413
    body = [b'--test-boundary\r\nContent-Disposition: form-data; name="file"; filename="large.jpg"\r\nContent-Type: image/jpeg\r\n\r\n']
    body += [b'x' * (1024 * 1024)] * 9
    body += [b'\r\n--test-boundary--\r\n']
    response = public.post('/api/verify', content=iter(body),
                           headers={'Content-Type': 'multipart/form-data; boundary=test-boundary'})
    assert response.status_code == 413


def test_public_mode_rejects_demo_admin_password(monkeypatch):
    monkeypatch.setattr(config, 'PUBLIC_MODE', True)
    monkeypatch.setattr(config, 'DESK_PASSCODE', '21jo')
    with pytest.raises(RuntimeError, match='관리자 암호'):
        with TestClient(app):
            pass


def test_fresh_nonce_does_not_prove_camera_capture(public):
    invite(public)
    nonce = public.post('/api/live/nonce').json()['nonce']
    code = upload(public, 202, method='live', nonce=nonce)
    admin(public)
    tip = public.get(f'/api/desk/tips/{code}').json()
    assert tip['verdict'] == 'review'
    assert public.post(f'/api/desk/tips/{code}/action', json={'action': 'publish'}).status_code == 400


def test_no_self_signed_copy_is_issued(public):
    admin(public)
    code = upload(public, 203)
    assert public.get(f'/files/{code}/credential.jpg').status_code == 404
    tip = public.get(f'/api/desk/tips/{code}').json()
    assert tip['credential'] is False and tip['integrity']['ok'] is True


def test_third_party_signature_cannot_claim_registered_photo(public):
    admin(public)
    original = trusted_photo(204)
    response = public.post('/api/tips', files={'file': ('camera.jpg', original, 'image/jpeg')})
    code = response.json()['code']
    forged = c2pa_svc.sign(jpeg(205, exif=False), 'image/jpeg', signer='rogue', title='Other photo',
                           assertions=[{'label': 'kr.anchorshot.intake', 'data': {'tip': code}}], intent='create')
    response = public.post('/api/verify', files={'file': ('forged.jpg', forged, 'image/jpeg')}).json()
    assert response['c2pa']['state'] == 'Valid'
    assert response['match'] not in ('exact', 'credential')


def test_flag_revokes_public_badge(public):
    admin(public)
    response = public.post('/api/tips', files={'file': ('camera.jpg', trusted_photo(206), 'image/jpeg')})
    code = response.json()['code']
    published = public.post(f'/api/desk/tips/{code}/action', json={'action': 'publish'}).json()
    assert published['published'] is True
    flagged = public.post(f'/api/desk/tips/{code}/action', json={'action': 'flag'}).json()
    assert flagged['verdict'] == 'danger' and flagged['published'] is False
    assert '원본 확인' not in public.get(f"/badge/{published['public_id']}.svg").text


def test_completed_request_cannot_be_reused(public):
    admin(public)
    code = upload(public, 207)
    request = public.post(f'/api/desk/tips/{code}/action', json={'action': 'request'}).json()
    token = request['request_path'].split('/')[-1]
    upload(public, 208, request_token=token)
    again = public.post('/api/tips', data={'request_token': token},
                        files={'file': ('again.jpg', jpeg(209, exif=False), 'image/jpeg')})
    assert again.status_code == 400


def test_same_nonce_cannot_be_consumed_concurrently():
    nonce = service.issue_live_nonce()['nonce']
    start = threading.Barrier(2)
    def consume():
        start.wait(timeout=5)
        try:
            service._consume_nonce(nonce, service.now())
            return True
        except service.IntakeError:
            return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: consume(), range(2)))
    assert sum(results) == 1


def test_pixel_and_storage_limits(public, monkeypatch):
    admin(public)
    monkeypatch.setattr(service, 'MAX_TIPS', 0)
    response = public.post('/api/tips', files={'file': ('photo.jpg', jpeg(210), 'image/jpeg')})
    assert response.status_code == 400 and '한도' in response.json()['error']
    from app.engine import extract
    monkeypatch.setattr(extract, 'MAX_IMAGE_PIXELS', 100)
    image = io.BytesIO()
    Image.new('RGB', (20, 20)).save(image, 'PNG')
    with pytest.raises(ValueError, match='화소'):
        extract.extract_facts(image.getvalue(), 'too-big.png')
