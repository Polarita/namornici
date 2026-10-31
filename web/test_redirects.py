"""Exercise the proposed 30 path redirects in a disposable local Caddy process."""
import os,json,socket,subprocess,tempfile,time,urllib.request,urllib.error
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):return None
with tempfile.TemporaryDirectory(prefix='pol31-caddy-') as tmp:
    with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
    config=Path(tmp)/'Caddyfile'
    config.write_text('{\n admin off\n auto_https off\n}\nhttp://127.0.0.1:'+str(port)+' {\n'+(ROOT/'deploy/namornici/legacy-redirects.caddy').read_text()+'\n respond "synthetic"\n}\n')
    with open(ROOT/'.task-results/redirect-server.log','w') as log:
        p=subprocess.Popen(['caddy','run','--config',str(config),'--adapter','caddyfile'],stdout=log,stderr=log,env={**os.environ,'XDG_DATA_HOME':tmp,'XDG_CONFIG_HOME':tmp})
        try:
            for _ in range(100):
                try:urllib.request.urlopen(f'http://127.0.0.1:{port}/',timeout=1);break
                except OSError:time.sleep(.1)
            else:raise AssertionError('Caddy candidate did not start')
            opener=urllib.request.build_opener(NoRedirect)
            for source,target in json.loads((ROOT/'deploy/namornici/legacy-redirects.json').read_text()).items():
                for query in ('', '?email=synthetic%40example.invalid&token=synthetic-token&q=private+synthetic+text', '?unknown=synthetic&source=legacy'):
                    try:opener.open(f'http://127.0.0.1:{port}'+source+query)
                    except urllib.error.HTTPError as e:
                        assert e.code==301,(source,e.code)
                        assert e.headers['Referrer-Policy']=='no-referrer'
                        assert e.headers['Location']=='https://namornici.online'+target,(source,e.headers['Location'])
                    else:raise AssertionError(source)
            print('PASS: all 30 legacy URL variants return per-page 301; empty/sensitive/unknown query discarded (90 requests)')
        finally:p.terminate();p.wait(timeout=10)
