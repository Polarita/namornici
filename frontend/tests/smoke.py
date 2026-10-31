"""Native standalone /denik smoke; no user accounts, external media or tiles."""
import json,os,re,shutil,socket,subprocess,time,urllib.request,urllib.error
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
STANDALONE=ROOT/'.next/standalone'
assert STANDALONE.is_dir()
manifest=json.loads((ROOT/'.next/routes-manifest.json').read_text())
assert manifest['basePath']=='/denik'
assert any(r['source']=='/denik/api/:path*' and r['destination']=='http://api:8000/api/:path*' for r in (manifest['rewrites'] if isinstance(manifest['rewrites'],list) else manifest['rewrites']['afterFiles']))
# Same static/public copy layout as Dockerfile.denik.
shutil.copytree(ROOT/'.next/static',STANDALONE/'.next/static',dirs_exist_ok=True)
shutil.copytree(ROOT/'public',STANDALONE/'public',dirs_exist_ok=True)
with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
base=f'http://127.0.0.1:{port}'
with open(ROOT.parent/'.task-results/denik-server.log','w') as log:
 p=subprocess.Popen(['node','server.js'],cwd=STANDALONE,env={**os.environ,'HOSTNAME':'127.0.0.1','PORT':str(port),'NEXT_TELEMETRY_DISABLED':'1'},stdout=log,stderr=log)
 try:
  for _ in range(100):
   try:urllib.request.urlopen(base+'/denik',timeout=1);break
   except OSError:time.sleep(.1)
  else:raise AssertionError('Next did not start')
  for path in ['/denik','/denik/login','/denik/register','/denik/logbook','/denik/public/logbook/00000000-0000-0000-0000-000000000001']:
   with urllib.request.urlopen(base+path,timeout=5) as res:
    html=res.read().decode();assert res.status==200
    assert '/denik/manifest.json' in html,path
    assets=set(re.findall(r'(?:src|href)="(/denik/_next/[^"?]+)',html))
    assert assets,path
    for asset in assets:
     assert urllib.request.urlopen(base+asset,timeout=5).status==200,asset
  m=json.load(urllib.request.urlopen(base+'/denik/manifest.json'))
  assert m['start_url']=='./' and m['scope']=='./'
  print('PASS: standalone /denik, login, register, logbook, shared logbook shell; JS/CSS 200, scoped manifest, built API rewrite contract')
 finally:p.terminate();p.wait(timeout=10)
