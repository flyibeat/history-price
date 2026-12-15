"""Exercise the actual EXE via two loopback TLS frontends and opt-in HTTP/IP.

Needs Python Playwright, Chromium/Edge and an openssl executable for a one-day,
throwaway test certificate. Does not modify DNS, system certificates or firewall.
"""
import argparse
import base64
from contextlib import closing, contextmanager, ExitStack
import hashlib
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import ssl
import subprocess
import tempfile
import threading
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, expect
from portable_smoke import CODE, ROOT, limited_env, local_port, running


NAMES = ('price-one.test', 'price-two.test')


def certificate(folder, openssl):
    key, cert, config = (folder/n for n in ('fixture.key','fixture.pem','fixture.cnf'))
    config.write_text('[req]\ndistinguished_name=dn\nprompt=no\nx509_extensions=ext\n[dn]\nCN=price-one.test\n[ext]\nsubjectAltName=DNS:price-one.test,DNS:price-two.test\nextendedKeyUsage=serverAuth\n', encoding='ascii')
    def cmd(args, data=None):
        return subprocess.run([openssl, *args], input=data, capture_output=True, check=True, timeout=20).stdout
    cmd(['req','-x509','-newkey','rsa:2048','-nodes','-days','1','-sha256','-config',str(config),'-keyout',str(key),'-out',str(cert)])
    public = cmd(['x509','-in',str(cert),'-pubkey','-noout'])
    der = cmd(['pkey','-pubin','-outform','DER'], public)
    pin = base64.b64encode(hashlib.sha256(der).digest()).decode('ascii')
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert, key)
    return ctx, pin


@contextmanager
def tls_frontend(name, backend_port, tls):
    class Fixture(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def forward(self):
            expected = f'{name}:{self.server.server_port}'
            if self.headers.get('Host') != expected or not self.path.startswith('/') or self.path.startswith('//'):
                self.send_error(400); return
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 <= size <= 128*1024: self.send_error(413); return
            headers = {k:self.headers[k] for k in ('Content-Type','Origin','Referer','Cookie','X-CSRFToken','Accept') if k in self.headers}
            headers.update({'Host':expected, 'X-Forwarded-Proto':'https'})
            with closing(HTTPConnection('127.0.0.1',backend_port,source_address=('127.0.0.1',0),timeout=12)) as upstream:
                upstream.request(self.command,self.path,self.rfile.read(size) if size else None,headers)
                response=upstream.getresponse();body=response.read(2*1024*1024+1);assert len(body)<=2*1024*1024
                self.send_response(response.status)
                for k,v in response.getheaders():
                    if k.lower() not in ('content-length','connection','transfer-encoding','date','server'): self.send_header(k,v)
                self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        do_GET = do_POST = forward
    with ThreadingHTTPServer(('127.0.0.1',0),Fixture) as server:
        server.socket=tls.wrap_socket(server.socket,server_side=True)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try: yield f'https://{name}:{server.server_port}'
        finally: server.shutdown();thread.join(timeout=5)


def login(page,base,admin,password):
    page.goto(base+'/');page.locator('[name=username]').fill(admin);page.locator('[name=password]').fill(password)
    page.get_by_role('button',name='登录',exact=True).click();page.wait_for_url(base+'/')
    expect(page.locator('#h-cat option')).to_have_count(4)


def purchase(page,amount,minimum,count):
    # On wide screens the entry form is already visible; mobile uses bottom navigation.
    if not page.locator('#amount').is_visible():
        page.get_by_role('navigation').get_by_role('button',name='记一笔／试算').click()
    page.locator('#h-unit').select_option('hundred')
    page.locator('#e-unit').select_option('hundred')
    for field,value in (('amount',amount),('e-quantity','24'),('packs','24'),('sheets','100')):page.locator('#'+field).fill(value)
    expect(page.locator('#q-price')).to_have_text(minimum);page.locator('#paid-mode').click()
    page.locator('#b-channel').fill('临时入口验收');page.locator('#go').click()
    page.locator('#h-unit').select_option('hundred')
    expect(page.locator('#min')).to_have_text(minimum);expect(page.locator('#coverage')).to_contain_text(f'{count} / {count}')


def run(exe,browser,openssl):
    if os.name!='nt': raise SystemExit('Requires Windows')
    space=ROOT/'.local'/'network-tests';space.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=space,prefix='run-') as name, ExitStack() as stack:
        tmp=Path(name);home=tmp/'程序';data=home/'data';data.mkdir(parents=True);copy=home/'PriceBook.exe';shutil.copyfile(exe,copy)
        proc_tmp=tmp/'process-temp';proc_tmp.mkdir();cwd=tmp/'cwd';cwd.mkdir();trap=tmp/'ignored';port=local_port()
        env=limited_env(proc_tmp,trap); conf=data/'config.toml';direct=f'http://127.0.0.2:{port}'
        conf.write_text(f'port={port}\nlisten_host="127.0.0.2"\ntrusted_proxies=["127.0.0.1/32"]\npublic_origin=""\n',encoding='utf-8')
        tls,pin=certificate(tmp,openssl);fronts=[stack.enter_context(tls_frontend(n,port,tls)) for n in NAMES]
        stack.enter_context(patch.dict(os.environ,{'TMP':str(proc_tmp),'TEMP':str(proc_tmp),'TMPDIR':str(proc_tmp)}))
        pw=stack.enter_context(sync_playwright());br=pw.chromium.launch(headless=True,args=[
            '--no-proxy-server','--disable-background-networking','--ignore-certificate-errors-spki-list='+pin,
            '--host-resolver-rules='+', '.join('MAP '+x+' 127.0.0.1' for x in NAMES)],**({'executable_path':browser} if browser else {}));stack.callback(br.close)
        ctx=br.new_context(viewport={'width':900,'height':800});stack.callback(ctx.close)
        allowed={urlsplit(u).netloc for u in [direct,*fronts]}
        ctx.route('**/*',lambda route: route.continue_() if urlsplit(route.request.url).netloc in allowed else route.abort())
        errors=[]
        def new_page():
            p=ctx.new_page();p.set_default_timeout(10000);p.on('pageerror',lambda e: errors.append(type(e).__name__));return p
        admin='net-owner';password='A!'+secrets.token_hex(8)
        with running(copy,cwd,env):
            p=new_page();p.goto(direct+'/');p.wait_for_url(direct+'/setup/')
            for field,value in [('username',admin),('password1',password),('password2',password),('setup_code',(data/CODE).read_text(encoding='utf-8').strip())]:p.locator('[name='+field+']').fill(value)
            p.get_by_role('button',name='创建管理员').click();expect(p.get_by_role('button',name='登录',exact=True)).to_be_visible();login(p,direct,admin,password)
            plain={c['name']:c for c in ctx.cookies(direct+'/')};assert not plain['sessionid']['secure'] and not plain['csrftoken']['secure']
            purchase(p,'24','1.00',1)
            with closing(HTTPConnection('127.0.0.2',port,source_address=('127.0.0.2',0),timeout=8)) as unlisted:
                unlisted.request('GET','/login/');assert unlisted.getresponse().status==200
            print('PASS HTTP direct sign-in and purchase; a peer outside trusted_proxies can connect',flush=True)
            for number,(base,previous,amount,minimum) in enumerate(zip(fronts,['1.00','0.50'],['12','6'],['0.50','0.25']),2):
                second=new_page();login(second,base,admin,password);second.locator('#h-unit').select_option('hundred');expect(second.locator('#min')).to_have_text(previous)
                purchase(second,amount,minimum,number);cookies={c['name']:c for c in ctx.cookies(base+'/')}
                for key in ('__Host-pricebook-sessionid','__Host-pricebook-csrftoken'):
                    c=cookies[key];assert c['secure'] and c['httpOnly'] and c['path']=='/' and c['domain']==urlsplit(base).hostname
                print(f'PASS HTTPS domain {number-1}: independent login, Secure cookies, shared ledger and purchase',flush=True)
            p.reload();p.locator('#h-unit').select_option('hundred');expect(p.locator('#coverage')).to_contain_text('3 / 3');expect(p.locator('#min')).to_have_text('0.25')
            with closing(sqlite3.connect((data/'ledger.sqlite3').as_uri()+'?mode=ro',uri=True)) as db:
                assert db.execute('select count(*) from book_purchase').fetchone()==(3,)
            assert not errors and not trap.exists() and not (cwd/'data').exists()
        # Switch this disposable instance back to the original single-origin file.
        conf.write_text(f'port={port}\npublic_origin="{fronts[0]}"\n',encoding='utf-8')
        with running(copy,cwd,env):
            with closing(HTTPConnection('127.0.0.1',port,timeout=8)) as http:
                http.request('GET','/login/');resp=http.getresponse();assert resp.status in (301,302) and resp.getheader('Location','').startswith('https://')
            p=new_page();login(p,fronts[0],admin,password);p.locator('#h-unit').select_option('hundred');expect(p.locator('#coverage')).to_contain_text('3 / 3')
            legacy={c['name']:c for c in ctx.cookies(fronts[0]+'/')};assert legacy['sessionid']['secure'];assert not errors
            print('PASS legacy public_origin still redirects HTTP, logs in over HTTPS, and retains all three purchases',flush=True)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__);cli.add_argument('--exe',required=True,type=Path);cli.add_argument('--browser');cli.add_argument('--openssl',default=shutil.which('openssl'));args=cli.parse_args()
    if not args.openssl: cli.error('Pass --openssl or make the OpenSSL CLI available on PATH (test only).')
    run(args.exe.resolve(strict=True),args.browser,args.openssl)
