"""Local standalone HTTP checks; uses built output, no production API or credentials."""
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT.parent / '.task-results'


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def prepare():
    standalone = ROOT / '.next/standalone'
    shutil.copytree(ROOT / '.next/static', standalone / '.next/static', dirs_exist_ok=True)
    shutil.copytree(ROOT / 'public', standalone / 'public', dirs_exist_ok=True)
    return standalone


def main():
    RESULTS.mkdir(exist_ok=True)
    standalone = prepare()
    manifest = json.loads((ROOT / '.next/routes-manifest.json').read_text())
    assert manifest['basePath'] == '/denik'
    rewrites = manifest['rewrites']['afterFiles']
    assert any(r['source'] == '/denik/api/:path*' and r['destination'] == 'http://api:8000/api/:path*' for r in rewrites)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    base = f'http://127.0.0.1:{port}'
    env = {**os.environ, 'PORT': str(port), 'HOSTNAME':'127.0.0.1', 'NEXT_TELEMETRY_DISABLED':'1'}
    with (RESULTS / 'next-server.log').open('w') as log:
        proc = subprocess.Popen(['node', 'server.js'], cwd=standalone, env=env, stdout=log, stderr=log)
        try:
            for _ in range(100):
                try:
                    urllib.request.urlopen(base+'/denik',timeout=1)
                    break
                except OSError:
                    time.sleep(.1)
            else:
                raise AssertionError('Standalone did not start')
            pages = ['/denik', '/denik/login', '/denik/register', '/denik/logbook',
                     '/denik/logbook?showForm=true', '/denik/map', '/denik/public/logbook/synthetic']
            for path in pages:
                with urllib.request.urlopen(base+path,timeout=10) as response:
                    assert response.status == 200
                    html = response.read().decode()
                assets = re.findall(r'(?:src|href)="(/denik/_next/[^"?]+)',html)
                assert assets, path
                for asset in set(assets):
                    with urllib.request.urlopen(base+asset,timeout=5) as response:
                        assert response.status == 200, asset
            with urllib.request.urlopen(base+'/denik/manifest.json') as response:
                assert json.load(response)['start_url'] == './'
            opener = urllib.request.build_opener(NoRedirect)
            try:
                opener.open(base+'/denik/')
            except urllib.error.HTTPError as response:
                assert response.code == 308 and response.headers['Location'] == '/denik'
            else:
                raise AssertionError('Trailing slash normalization missing')
            print('PASS: standalone /denik, login/register/logbook/query/map/public shell, JS/CSS, manifest, 308 and API rewrite manifest')
        finally:
            proc.terminate()
            proc.wait(timeout=10)


if __name__ == '__main__':
    main()
