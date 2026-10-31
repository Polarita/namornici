"""Local HTTP smoke test; starts and stops only this candidate's Node process."""
import os
import json
import socket
import subprocess
import time
import urllib.request
import urllib.error
from pathlib import Path
from test_astro_dovolena import EXPECTED_PATHS
ROOT=Path(__file__).resolve().parents[1]
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args): return None

def main():
    with socket.socket() as s:
        s.bind(('127.0.0.1',0));port=s.getsockname()[1]
    base=f'http://127.0.0.1:{port}'
    env={**os.environ,'HOST':'127.0.0.1','PORT':str(port),'PUBLIC_SITE_URL':'https://namornici.online'}
    with open(ROOT/'.task-results/web-server.log','w') as log:
        proc=subprocess.Popen(['node','dist/server/entry.mjs'],cwd=ROOT/'web/astro-dovolena',env=env,stdout=log,stderr=log)
        try:
            for _ in range(100):
                try:
                    urllib.request.urlopen(base+'/healthz/',timeout=1);break
                except (OSError,urllib.error.URLError):time.sleep(.1)
            else: raise AssertionError('Candidate did not start')
            for path in EXPECTED_PATHS+['/healthz/','/sitemap.xml','/robots.txt','/assets/holiday-map.js','/assets/polarita-logo.svg']:
                with urllib.request.urlopen(base+path,timeout=5) as res:
                    assert res.status==200,(path,res.status)
            opener=urllib.request.build_opener(NoRedirect)
            for path in ['/dovolena','/dovolena/']:
                try:opener.open(urllib.request.Request(base+path+'?email=synthetic%40example.invalid&token=synthetic-token&q=private+synthetic+text',headers={'Host':'namornici.online','X-Forwarded-Proto':'https'}))
                except urllib.error.HTTPError as e:
                    assert e.code==301,(path,e.code)
                    assert e.headers['Referrer-Policy']=='no-referrer'
                    assert e.headers['Location']=='https://namornici.online/', (path,e.headers['Location'])
                else:raise AssertionError('Missing redirect')
            print('PASS: 15 pages + 5 support URLs; both legacy homepage variants 301 with all query discarded')
        finally:
            proc.terminate();proc.wait(timeout=10)
if __name__=='__main__':main()
