import argparse
import ctypes
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'
DATA.mkdir(exist_ok=True)
STATE = DATA / 'server.json'
PYTHON = Path.home() / 'Desktop/Academia/_Bench/COSE352_anchorshot_v3/.venv/Scripts/pythonw.exe'
REGISTRY = Path.home() / 'Admin/port-management/ports.json'
SERVICE = 'anchorshot-v3'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--host', default='127.0.0.1', choices=['127.0.0.1'])
    parser.add_argument('--port', type=int)
    parser.add_argument('--background', action='store_true')
    parser.add_argument('--stop', action='store_true')
    args = parser.parse_args()
    registered = json.loads(REGISTRY.read_text(encoding='utf-8-sig'))['projects'][SERVICE]
    port = registered['port']
    if args.port is not None and args.port != port:
        raise RuntimeError('등록된 포트와 실행 포트가 다릅니다.')

    if args.stop:
        if not STATE.exists():
            return
        saved = json.loads(STATE.read_text(encoding='utf-8'))
        pid = int(saved['pid'])
        query = f'Get-CimInstance Win32_Process -Filter "ProcessId = {pid}" | Select-Object ExecutablePath,CommandLine | ConvertTo-Json -Compress'
        result = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', query],
                                capture_output=True, text=True, creationflags=0x08000000, check=True)
        if result.stdout.strip():
            process = json.loads(result.stdout)
            command = (process.get('CommandLine') or '').casefold()
            if str(Path(__file__).resolve()).casefold() not in command:
                raise RuntimeError('기록된 PID가 다른 프로그램입니다. 종료하지 않았습니다.')
            os.kill(pid, signal.SIGTERM)
        STATE.unlink()
        return

    with socket.socket() as probe:
        if probe.connect_ex(('127.0.0.1', port)) == 0:
            if args.background:
                return
            raise RuntimeError('등록 포트를 이미 사용 중입니다. 기존 프로세스는 종료하지 않았습니다.')

    if args.background:
        with (DATA / 'server.log').open('a', encoding='utf-8') as log:
            process = subprocess.Popen([str(PYTHON), str(Path(__file__).resolve()), '--host', '127.0.0.1',
                                        '--port', str(port)], cwd=ROOT, stdin=subprocess.DEVNULL,
                                       stdout=log, stderr=log, creationflags=0x08000000)
        return

    # 초기 데이터 생성 중에도 중복 실행이 파일을 덮어쓰지 않게 한다.
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    kernel.CreateMutexW.restype = ctypes.c_void_p
    mutex = kernel.CreateMutexW(None, True, f'Local\\AnchorShot-{port}')
    if not mutex:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:
        return
    STATE.write_text(json.dumps({'pid': os.getpid(), 'port': port, 'script': str(Path(__file__).resolve())}),
                     encoding='utf-8')
    os.chdir(ROOT)
    os.environ['ANCHORSHOT_DATA'] = str(DATA)
    os.environ['ANCHORSHOT_BASE_URL'] = f'http://127.0.0.1:{port}'
    os.environ['ANCHORSHOT_OTS'] = '0'
    sys.stdout = sys.stderr = (DATA / 'server.log').open('a', encoding='utf-8', buffering=1)
    # 시드 사진 원본(seed_assets/raw)이 있을 때만 시연 데이터를 만든다
    if not (DATA / 'anchorshot.db').exists() and (ROOT / 'seed_assets' / 'raw').exists():
        from scripts.seed import main as seed
        seed()
    import uvicorn
    uvicorn.run('app.main:app', host='127.0.0.1', port=port, use_colors=False)


if __name__ == '__main__':
    main()
