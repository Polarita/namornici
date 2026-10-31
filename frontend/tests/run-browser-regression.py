"""Run POL-45 against a fresh synthetic API and built Next; no live services.

Build with NEXT_PUBLIC_BASE_PATH=/denik LOGBOOK_API_ORIGIN=http://127.0.0.1:13346.
Use a task-local Playwright installation via NODE_PATH; see README.md.
"""
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import urllib.request
import zlib

FRONTEND = Path(__file__).resolve().parents[1]
ROOT = FRONTEND.parent
API_PORT, NEXT_PORT = 13346, 13347


def main():
    for port in (API_PORT, NEXT_PORT):
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(('127.0.0.1', port))  # Refuse to reuse any existing service.
    manifest = json.loads((FRONTEND / '.next/routes-manifest.json').read_text())
    assert manifest['basePath'] == '/denik'
    assert any(r['destination'] == f'http://127.0.0.1:{API_PORT}/api/:path*'
               for r in manifest['rewrites']['afterFiles'])
    output = Path(os.environ['EVIDENCE_DIR']).resolve()
    output.mkdir(parents=True, exist_ok=True)
    python = os.environ['TEST_PYTHON']
    node = shutil.which('node')
    assert node
    standalone = FRONTEND / '.next/standalone'
    shutil.copytree(FRONTEND / '.next/static', standalone / '.next/static', dirs_exist_ok=True)
    shutil.copytree(FRONTEND / 'public', standalone / 'public', dirs_exist_ok=True)
    # Deliberately exclude inherited production credentials and .env files.
    safe_env = {k: os.environ[k] for k in
                ('PATH', 'HOME', 'LD_LIBRARY_PATH', 'NODE_PATH', 'PLAYWRIGHT_BROWSERS_PATH')
                if k in os.environ}
    processes = []
    with tempfile.TemporaryDirectory(prefix='pol45-', dir=os.environ.get('XDG_RUNTIME_DIR')) as tmp:
        runtime = Path(tmp)
        jwt = runtime / 'jwt'
        jwt.write_text(secrets.token_urlsafe(48)); jwt.chmod(0o400)
        env = {**safe_env, 'PYTHONPATH': str(ROOT / 'backend'),
               'DATABASE_URL': 'sqlite:///' + str(runtime / 'synthetic.sqlite'),
               'STORAGE_PATH': str(runtime / 'storage'), 'DEBUG': 'false',
               'SECRET_KEY_FILE': str(jwt), 'REQUIRE_FILE_SECRETS': 'true',
               'AI_ENABLED': 'false', 'ENABLE_TELEGRAM': 'false', 'ENABLE_SPARROW': 'false'}
        api_code = '''import httpx, uvicorn
async def blocked(*args, **kwargs):
    raise RuntimeError('External integration forbidden in synthetic POL45 runtime')
httpx.AsyncClient.send = blocked
from app.main import app
uvicorn.run(app, host='127.0.0.1', port=13346, access_log=False)
'''
        def chunk(kind, data):
            return (struct.pack('!I', len(data)) + kind + data +
                    struct.pack('!I', zlib.crc32(kind + data) & 0xffffffff))
        raster = b''.join(b'\0' + b''.join(bytes((70, 110, 160) if x % 32 and y % 32
                                                   else (210, 220, 230)) for x in range(256))
                          for y in range(256))
        tile = runtime / 'tile.png'
        tile.write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('!2I5B', 256, 256, 8, 2, 0, 0, 0)) +
                         chunk(b'IDAT', zlib.compress(raster)) + chunk(b'IEND', b''))
        with (output / 'runtime.log').open('w') as log:
            try:
                processes.append(subprocess.Popen([python, '-c', api_code], cwd=runtime,
                                                  env=env, stdout=log, stderr=log))
                processes.append(subprocess.Popen([node, 'server.js'], cwd=standalone,
                                                  env={**safe_env, 'PORT': str(NEXT_PORT),
                                                       'HOSTNAME': '127.0.0.1'}, stdout=log, stderr=log))
                for url in (f'http://127.0.0.1:{API_PORT}/healthz', f'http://127.0.0.1:{NEXT_PORT}/denik'):
                    for _ in range(150):
                        try:
                            with urllib.request.urlopen(url, timeout=1) as r:
                                assert r.status == 200
                            break
                        except OSError:
                            time.sleep(.1)
                    else:
                        raise AssertionError('Task runtime did not become ready')
                subprocess.run([node, str(FRONTEND / 'tests/browser-regression.cjs')], check=True,
                               env={**safe_env, 'BASE_URL': f'http://127.0.0.1:{NEXT_PORT}',
                                    'EVIDENCE_DIR': str(output), 'TILE_PNG': str(tile)})
                import sqlite3
                with sqlite3.connect(runtime / 'synthetic.sqlite') as db:
                    rows = db.execute('select notes, count(*) from log_entries group by notes').fetchall()
                    assert dict(rows) == {'POL45 online form': 1, 'POL45 offline form': 1}, rows
                    assert db.execute('pragma integrity_check').fetchone()[0] == 'ok'
                (output / 'db-readback.json').write_text(json.dumps({'notes_and_counts': rows, 'integrity_check': 'ok'}, indent=2))
            finally:
                for proc in reversed(processes):
                    proc.terminate()
                for proc in processes:
                    try:
                        proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        proc.kill(); proc.wait()
    print('PASS: fresh synthetic DB, HTTP + SQL readback, runtime and secrets cleaned')


if __name__ == '__main__':
    main()
