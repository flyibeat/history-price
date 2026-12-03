"""Optional real-browser acceptance. All accounts, databases and profiles are temporary.
Run with Python containing Playwright; point --app-python at the app virtualenv.
"""
import argparse
import csv
import io
import os
import secrets
import socket
import sqlite3
import subprocess
import shutil
import uuid
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, closing
from http.client import HTTPConnection
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

ROOT=Path(__file__).resolve().parents[1]

def command(py,env,*args,stdin=None):
    p=subprocess.run([py,'-B',*map(str,args)],cwd=ROOT,env=env,input=stdin,capture_output=True,encoding='utf-8',errors='replace',timeout=45)
    if p.returncode:raise RuntimeError('Application command failed: '+p.stderr[-1800:])

@contextmanager
def server(py,env):
    p=subprocess.Popen([py,'-u','-B','serve.py'],cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,encoding='utf-8',errors='replace')
    pool=ThreadPoolExecutor(max_workers=1)
    try:
        line=pool.submit(p.stdout.readline).result(timeout=20)
        if not line.startswith('Listening on '):raise RuntimeError('Service did not start: '+line)
        yield
    finally:
        if p.poll() is None:p.terminate()
        try:p.wait(timeout=10)
        except subprocess.TimeoutExpired:p.kill();p.wait(timeout=5)
        p.stdout.close();pool.shutdown(wait=True)


@contextmanager
def scratch():
    # Use a fresh, project-ignored folder: child processes need the same access.
    parent=ROOT/'.local'/'smoke-runs';parent.mkdir(parents=True,exist_ok=True)
    tmp=parent/('run-'+uuid.uuid4().hex);tmp.mkdir(mode=0o777 if os.name=='nt' else 0o700)
    try:
        with patch.dict(os.environ,{'TMP':str(tmp),'TEMP':str(tmp),'TMPDIR':str(tmp)}):yield tmp
    finally:
        if tmp.resolve().parent==parent.resolve():shutil.rmtree(tmp)


def exercise(app_python,browser_path):
    with scratch() as tmp, closing(socket.socket()) as probe:
        probe.bind(('127.0.0.1',0));port=probe.getsockname()[1];probe.close();origin=f'http://127.0.0.1:{port}'
        env=dict(os.environ,PRICEBOOK_DATA_DIR=str(tmp/'instance'),PRICEBOOK_PUBLIC_ORIGIN='',PRICEBOOK_PORT=str(port),PYTHONUTF8='1',PYTHONIOENCODING='utf-8');env.pop('PRICEBOOK_SECRET_KEY',None)
        command(app_python,env,'init_instance.py');command(app_python,env,'manage.py','migrate','--noinput')
        user='qa-reader'
        login_input=secrets.token_urlsafe(32)
        # Only the temporary account-creation process receives the random input,
        # through its private stdin; no credential is inherited via environment or argv.
        command(app_python,env,'manage.py','shell','-c',
                "import sys;from django.contrib.auth import get_user_model;u=get_user_model().objects.create_user('qa-reader');u.set_password(sys.stdin.read());u.save(update_fields=['password'])",
                stdin=login_input)
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True,**({'executable_path':browser_path} if browser_path else {}));ctx=browser.new_context(viewport={'width':375,'height':812});page=ctx.new_page();page.set_default_timeout(7000);errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            def loc(id):return page.locator('#'+id)
            def text(id,want):expect(loc(id)).to_have_text(want)
            def part(id,want):expect(loc(id)).to_contain_text(want)
            def tab(n):page.get_by_role('navigation').get_by_role('button',name=n,exact=True).click()
            def login(pg):
                pg.goto(origin+'/');expect(pg.get_by_role('button',name='登录',exact=True)).to_be_visible();pg.locator('[name=username]').fill(user);pg.locator('[name=password]').fill(login_input);pg.get_by_role('button',name='登录',exact=True).click();pg.wait_for_url(origin+'/');expect(pg.locator('#h-cat option')).to_have_count(4)
            def paid(ch):
                loc('paid-mode').click();loc('b-channel').fill(ch);loc('b-promo').fill('试验活动');loc('go').click();expect(loc('history')).to_be_visible()
            try:
                with server(app_python,env):
                    login(page);part('coverage','0 / 0');assert loc('h-cat').locator('option').all_text_contents()==['抽纸','卷纸','洗衣液','柔顺剂'];print('PASS login and four empty categories',flush=True)
                    tab('记一笔／试算');loc('amount').fill('24');loc('packs').fill('24');loc('sheets').fill('100');text('q-price','1.00');paid('纸品示例');expect(page.locator('#chart .point')).to_have_count(1);text('min','1.00')
                    tab('记一笔／试算');loc('amount').fill('21.60');loc('sheets').fill('75');text('q-price','1.20');part('breakeven','18.00 元');loc('e-unit').select_option('pack');text('q-price','0.90');part('verdict','便宜');loc('e-unit').select_option('hundred');loc('amount').fill('17.10');text('q-price','0.95');text('min','1.00');expect(page.locator('#chart .point')).to_have_count(1);paid('纸品示例');text('min','0.95');expect(page.locator('#chart .point')).to_have_count(2)
                    page.get_by_role('button',name='编辑此笔').click();expect(loc('amount')).to_have_value('17.10');loc('amount').fill('19.80');text('q-price','1.10');loc('go').click();text('min','1.00');part('selected-record','19.80 元');expect(page.locator('#chart .point')).to_have_count(2)
                    page.get_by_role('button',name='删除此笔',exact=True).click();page.get_by_role('button',name='确认删除此笔').click();expect(page.locator('#chart .point')).to_have_count(1);part('selected-record','24.00 元');print('PASS quote isolation, unit reversal, create/edit/delete',flush=True)
                    loc('h-cat').select_option(label='洗衣液');part('min-unit','元/千克');tab('记一笔／试算');loc('amount').fill('33');loc('bottles').fill('2');loc('per-bottle').fill('1.5');loc('measure').select_option('kg');text('q-price','11.00');paid('标重店');text('min','11.00');tab('记一笔／试算');loc('amount').fill('5');loc('bottles').fill('1');loc('per-bottle').fill('500');loc('measure').select_option('mL');text('q-price','10.00');part('quote-label','估算');part('breakeven','5.50 元');paid('标容店');text('min','10.00');part('min-label','估算');part('selected-record','500 毫升');loc('h-unit').select_option('liter');text('min-label','历史最低单价');expect(page.locator('#chart .point')).to_have_count(2)
                    loc('range').locator('summary').click();loc('f-channel').select_option('标重店');text('min','11.00');part('min-label','筛选内最低单价（估算）');expect(page.locator('#chart .point')).to_have_count(1);loc('clear-filters').click();expect(page.locator('#chart .point')).to_have_count(2)
                    with page.expect_download() as pending:page.get_by_role('link',name='导出',exact=True).click()
                    rows=list(csv.reader(io.StringIO(Path(pending.value.path()).read_text(encoding='utf-8-sig'))));assert len(rows)==4 and any('500 毫升' in r[7] for r in rows[1:]);print('PASS mixed packaging, same-scope filtering and CSV',flush=True)
                    backup=tmp/'backup.sqlite3';restored=tmp/'restored.sqlite3';command(app_python,env,'manage.py','backup_book',backup);command(app_python,env,'manage.py','restore_book',backup,restored)
                    with closing(sqlite3.connect(restored)) as db:assert db.execute('select count(*) from book_purchase').fetchone()[0]==3
                    print('PASS management-command backup/restore',flush=True)
                with server(app_python,env):
                    page.reload();part('coverage','1 / 1');text('min','1.00');loc('h-cat').select_option(label='洗衣液');expect(page.locator('#chart .point')).to_have_count(2);text('min','10.00')
                    tablet=browser.new_context(viewport={'width':768,'height':900});second=tablet.new_page();login(second);second.locator('#h-cat').select_option(label='洗衣液');expect(second.locator('#chart .point')).to_have_count(2);expect(second.locator('#min')).to_have_text('10.00');tablet.close();print('PASS service restart and second signed-in device',flush=True)
                    page.set_viewport_size({'width':1280,'height':850});expect(loc('entry')).to_be_visible();expect(loc('history')).to_be_visible();loc('manage-cats').click();loc('cat-name').fill('厨房湿巾');loc('cat-template').select_option('paper');page.get_by_role('button',name='添加品类',exact=True).click();expect(page.get_by_role('button',name='改名：厨房湿巾')).to_be_visible();page.get_by_role('button',name='改名：厨房湿巾').click();loc('rename-name').fill('厨房用湿巾');page.get_by_role('button',name='保存名称').click();expect(page.get_by_role('button',name='移除：厨房用湿巾')).to_be_visible()
                    page.get_by_role('button',name='移除：洗衣液',exact=True).click();page.get_by_role('button',name='确认移除：洗衣液').click();part('mgr-status','已移除');loc('list-archived').click();page.get_by_role('button',name='查看历史：洗衣液').click();expect(loc('archive-note')).to_be_visible();expect(loc('e-panel')).to_be_hidden();expect(page.locator('#chart .point')).to_have_count(2)
                    loc('manage-cats').click();page.get_by_role('button',name='彻底删除：洗衣液',exact=True).click();expect(page.locator('.purge-box')).to_contain_text('2 笔实购');loc('purge-name').fill('洗衣');expect(page.get_by_role('button',name='确认彻底删除：洗衣液')).to_be_disabled();loc('purge-name').fill('洗衣液');page.get_by_role('button',name='确认彻底删除：洗衣液').click();part('mgr-status','已彻底删除');loc('mgr-close').click();loc('h-cat').select_option(label='抽纸');text('min','1.00');expect(page.locator('#chart .point')).to_have_count(1)
                    for width in (375,768,1280):
                        page.set_viewport_size({'width':width,'height':850});assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                    page.get_by_role('button',name='退出',exact=True).click();expect(page.get_by_role('button',name='登录',exact=True)).to_be_visible();assert not errors,errors
                    print('PASS category management, protected purge, layouts and logout',flush=True)
            finally:ctx.close();browser.close()
        with server(app_python,dict(env,PRICEBOOK_PUBLIC_ORIGIN='https://price.example.invalid')):
            http=HTTPConnection('127.0.0.1',port,timeout=5)
            try:
                http.request('GET','/login/',headers={'Host':'price.example.invalid','X-Forwarded-Proto':'https'});r=http.getresponse();assert r.status==200,r.status;assert 'Secure' in (r.getheader('Set-Cookie') or '');r.read()
                http.request('GET','/login/',headers={'Host':'price.example.invalid'});r=http.getresponse();assert r.status in (301,302) and r.getheader('Location','').startswith('https://price.example.invalid/');r.read()
            finally:http.close()
            print('PASS loopback reverse-proxy header and secure-cookie configuration (simulated proxy)',flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--app-python',required=True,help='Python with application dependencies');parser.add_argument('--browser',help='Optional installed Chromium/Edge executable; otherwise Playwright Chromium')
    args=parser.parse_args();exercise(str(Path(args.app_python).resolve()),args.browser)
