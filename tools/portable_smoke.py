"""Test the actual portable PE, with a separate Edge profile and only disposable data."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tomllib
import uuid
from unittest.mock import patch
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
CODE = '首次设置码.txt'


def local_port():
    with closing(socket.socket()) as s:
        s.bind(('127.0.0.1', 0)); return s.getsockname()[1]


def limited_env(tmp, trap):
    # Only the test driver uses Python. No Python installation on the EXE child's PATH.
    env={k:v for k,v in os.environ.items() if k.upper() in {'SYSTEMROOT','WINDIR','COMSPEC','USERPROFILE','LOCALAPPDATA','APPDATA','PATHEXT','NUMBER_OF_PROCESSORS','PROCESSOR_ARCHITECTURE','SYSTEMDRIVE'}}
    windows=Path(os.environ['SystemRoot']);env.update(PATH=str(windows/'System32')+os.pathsep+str(windows),TEMP=str(tmp),TMP=str(tmp),TMPDIR=str(tmp),PRICEBOOK_DATA_DIR=str(trap),PRICEBOOK_PUBLIC_ORIGIN='https://unused.example.invalid',PRICEBOOK_PORT='1')
    return env


def decode(raw):
    for enc in ('utf-8','gb18030'):
        try:return raw.decode(enc)
        except UnicodeDecodeError:pass
    return raw.decode('utf-8','replace')


def end_process(proc):
    if proc.poll() is not None:return
    # A one-file program has a bootloader AND a child. Do not kill by process name.
    if os.name=='nt':
        try:
            proc.send_signal(signal.CTRL_BREAK_EVENT);proc.wait(timeout=3);return
        except (OSError, subprocess.TimeoutExpired):pass
        if proc.poll() is None:
            tool=Path(os.environ['SystemRoot'])/'System32'/'taskkill.exe'
            subprocess.run([str(tool),'/PID',str(proc.pid),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=12)
    else:proc.terminate()
    proc.wait(timeout=12)


@contextmanager
def running(exe, cwd, env, allow_default_conflict=False):
    proc=subprocess.Popen([str(exe)],cwd=cwd,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                          creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name=='nt' else 0)
    def read_startup():
        tail=[]
        for raw in proc.stdout:
            tail.append(decode(raw).strip());tail=tail[-12:]
            if b'Listening on http://127.0.0.1:' in raw:return True,tail
        return False,tail
    pool=ThreadPoolExecutor(max_workers=1)
    try:
        ready,tail=pool.submit(read_startup).result(timeout=60)
        if not ready:
            log=exe.parent/'data'/'logs'/'backend.log'
            msg=log.read_text(encoding='utf-8')[-1000:] if log.is_file() else ''
            if not (allow_default_conflict and '无法监听 127.0.0.1:8765' in msg):
                raise RuntimeError('EXE startup failed: '+' | '.join(tail)+' / '+msg)
        yield ready
    finally:
        end_process(proc);pool.shutdown(wait=True);proc.stdout.close()


def check_legacy_upgrade(app_python, exe, cwd, env, url):
    data=exe.parent/'data'; dbfile=data/'ledger.sqlite3'
    source_env=dict(os.environ, PRICEBOOK_DATA_DIR=str(data), PRICEBOOK_PUBLIC_ORIGIN='', PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
    for name in ('PRICEBOOK_SECRET_KEY','PRICEBOOK_PORTABLE_BOOT'): source_env.pop(name,None)
    # Revert only the disposable fixture to the first release's actual migration.
    result=subprocess.run([str(app_python),'-B','manage.py','migrate','book','0001','--noinput'],cwd=ROOT,env=source_env,capture_output=True,timeout=30)
    if result.returncode: raise RuntimeError('Could not prepare legacy fixture: '+decode(result.stderr)[-500:])
    with closing(sqlite3.connect(dbfile.as_uri()+'?mode=ro',uri=True)) as before:
        assert before.execute("select count(*) from django_migrations where app='book' and name='0002_installation'").fetchone()==(0,)
        assert before.execute("select count(*) from django_migrations where app='book' and name='0003_purchase_units'").fetchone()==(0,)
        assert before.execute("select count(*) from django_migrations where app='book' and name='0004_purchase_trash'").fetchone()==(0,)
        assert before.execute('select count(*) from book_purchase').fetchone()==(1,)
    with running(exe,cwd,env):
        with closing(sqlite3.connect(dbfile.as_uri()+'?mode=ro',uri=True)) as upgraded:
            assert upgraded.execute("select count(*) from django_migrations where app='book' and name='0002_installation'").fetchone()==(1,)
            assert upgraded.execute("select count(*) from django_migrations where app='book' and name='0003_purchase_units'").fetchone()==(1,)
            assert upgraded.execute("select count(*) from django_migrations where app='book' and name='0004_purchase_trash'").fetchone()==(1,)
            assert upgraded.execute('select deleted_at from book_purchase').fetchall()==[(None,)]
            assert upgraded.execute('select count(*) from book_installation where completed_at is not null').fetchone()==(1,)
            assert upgraded.execute('select count(*),sum(is_superuser) from auth_user').fetchone()==(2,1)
            assert upgraded.execute('select cents from book_purchase').fetchone()==(2400,)
            unit,quantity,raw=upgraded.execute('select unit,quantity,legacy_quantities from book_purchase').fetchone()
            assert (unit,quantity)==('hundred','24')
            assert json.loads(raw)=={'packs':'24','sheets':'2400'}
        copies=list((data/'backups').glob('before-upgrade-*.sqlite3'));assert len(copies)==1
        with closing(sqlite3.connect(copies[0].as_uri()+'?mode=ro',uri=True)) as backup:
            assert backup.execute('pragma quick_check').fetchone()==('ok',)
            assert backup.execute('select cents from book_purchase').fetchone()==(2400,)
            assert backup.execute("select count(*) from django_migrations where app='book' and name='0002_installation'").fetchone()==(0,)
            assert 'unit' not in {row[1] for row in backup.execute('pragma table_info(book_purchase)')}
        assert not (data/CODE).exists()
    print('PASS old schema upgrades through 0003 with backup, original amount, unit quantity and legacy evidence; setup stays closed',flush=True)


def run(exe, browser, app_python=None):
    if os.name!='nt':raise SystemExit('Requires Windows')
    base=ROOT/'.local'/'portable-tests';base.mkdir(parents=True,exist_ok=True)
    scratch=base/('run-'+uuid.uuid4().hex);scratch.mkdir()
    home=scratch/'便携 程序';home.mkdir();copy=home/'PriceBook.exe';shutil.copyfile(exe,copy)
    cwd=scratch/'unrelated-cwd';cwd.mkdir();tmp=scratch/'temp';tmp.mkdir();trap=scratch/'ignored-data-dir';env=limited_env(tmp,trap);port=local_port();url=f'http://127.0.0.1:{port}';data=home/'data'
    admin='portable-owner';member='portable-member';a_phrase='A!'+secrets.token_hex(2);m_phrase='M?'+secrets.token_hex(1)
    try:
        with running(copy,cwd,env,allow_default_conflict=True):
            assert tomllib.loads((data/'config.toml').read_text(encoding='utf-8'))['port']==8765
            assert (data/'ledger.sqlite3').is_file() and (data/'secret.key').is_file() and (data/CODE).is_file()
            assert not (cwd/'data').exists() and not trap.exists()
        print('PASS bare exe creates sibling config, key, database and local setup proof',flush=True)
        config=data/'config.toml';config.write_text(config.read_text(encoding='utf-8').replace('port = 8765',f'port = {port}'),encoding='utf-8')
        key_hash=hashlib.sha256((data/'secret.key').read_bytes()).hexdigest();pin=(data/CODE).read_text(encoding='utf-8').strip()
        with patch.dict(os.environ,{'TMP':str(tmp),'TEMP':str(tmp),'TMPDIR':str(tmp)}),sync_playwright() as pw:
            br=pw.chromium.launch(headless=True,**({'executable_path':browser} if browser else {}));ctx=br.new_context(viewport={'width':375,'height':812});page=ctx.new_page();page.set_default_timeout(7500);errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            def login(u,phrase):
                page.goto(url+'/');page.locator('[name=username]').fill(u);page.locator('[name=password]').fill(phrase);page.get_by_role('button',name='登录',exact=True).click();page.wait_for_url(url+'/');expect(page.locator('#h-cat option')).to_have_count(4)
            def fields(pg,u,phrase):
                pg.locator('[name=username]').fill(u);pg.locator('[name=password1]').fill(phrase);pg.locator('[name=password2]').fill(phrase)
            try:
                with running(copy,cwd,env):
                    assert (data/CODE).read_text(encoding='utf-8').strip()==pin
                    duplicate=subprocess.run([str(copy)],cwd=cwd,env=env,capture_output=True,timeout=30)
                    assert duplicate.returncode!=0 and '同一数据目录' in decode(duplicate.stderr+duplicate.stdout)
                    page.goto(url+'/');page.wait_for_url(url+'/setup/');expect(page.get_by_role('heading',name='创建首个管理员')).to_be_visible();assert pin not in page.content()
                    stale=br.new_context();stale_page=stale.new_page();stale_page.goto(url+'/setup/');fields(stale_page,'second-owner',a_phrase);stale_page.locator('[name=setup_code]').fill(pin)
                    fields(page,admin,a_phrase);page.locator('[name=setup_code]').fill('not-the-local-code');page.get_by_role('button',name='创建管理员').click();expect(page.get_by_text('设置码不正确。请从本实例的数据目录复制。')).to_be_visible()
                    fields(page,admin,a_phrase);page.locator('[name=setup_code]').fill(pin);page.get_by_role('button',name='创建管理员').click();expect(page.get_by_role('button',name='登录',exact=True)).to_be_visible();assert not (data/CODE).exists()
                    with stale_page.expect_response(lambda r:r.url==url+'/setup/' and r.request.method=='POST') as repeat:stale_page.get_by_role('button',name='创建管理员').click()
                    assert repeat.value.status==404;stale.close();print('PASS wrong/stale code rejected; only one first admin; duplicate launch refused',flush=True)
                    login(admin,a_phrase);page.get_by_role('link',name='账户管理').click();fields(page,member,m_phrase);page.get_by_role('button',name='创建子账户').click();expect(page.get_by_text('子账户已创建。')).to_be_visible();page.get_by_role('link',name='返回账本').click()
                    page.locator('#h-unit').select_option('hundred');page.get_by_role('navigation').get_by_role('button',name='记一笔／试算').click();page.locator('#amount').fill('24');page.locator('#e-unit').select_option('hundred');page.locator('#e-quantity').fill('24');page.locator('#packs').fill('24');page.locator('#sheets').fill('100');expect(page.locator('#q-price')).to_have_text('1.00');page.locator('#paid-mode').click();page.locator('#b-channel').fill('便携验收');page.locator('#go').click();expect(page.locator('#chart .point')).to_have_count(1);expect(page.locator('#min')).to_have_text('1.00')
                    page.locator('#list-label').click();page.locator('#more-orders').click()
                    expect(page.locator('#order-total')).to_contain_text('1 笔');page.locator('.order-toggle').click()
                    expect(page.locator('.order-detail')).to_contain_text('24 包 × 100 抽')
                    page.locator('#o-category').select_option(label='全部品类');expect(page.locator('#order-table')).to_contain_text('便携验收')
                    page.locator('#orders-back').click();expect(page.locator('#more-orders')).to_be_visible()
                    print('PASS portable order page, details, all categories and home return',flush=True)
                    expect(page.locator('#stat-average')).to_have_text('1.00')
                    page.get_by_role('button',name='再买一笔').click();expect(page.locator('#b-channel')).to_have_value('便携验收')
                    page.goto(url+'/accounts/backups/');page.locator('[name=current_password]').fill(a_phrase)
                    page.get_by_role('button',name='验证密码并创建备份').click()
                    expect(page.get_by_role('status')).to_contain_text('已创建并校验')
                    copies=list((data/'backups').glob('manual-*.sqlite3'));assert len(copies)==1
                    with closing(sqlite3.connect(copies[0])) as snap:
                        assert snap.execute('SELECT cents FROM book_purchase').fetchall()==[(2400,)]
                    page.get_by_role('link',name='返回账本').click();expect(page.locator('#min')).to_have_text('1.00')
                    print('PASS portable repeat purchase, average and validated manual snapshot',flush=True)
                    page.get_by_role('button',name='退出',exact=True).click();login(member,m_phrase);expect(page.get_by_role('link',name='账户管理')).to_have_count(0);expect(page.locator('#coverage')).to_contain_text('0 / 0');resp=page.goto(url+'/accounts/');assert resp.status==403
                    assert page.request.get(url+'/register/').status==404
                    print('PASS owner (6 characters) and child (4 characters) can sign in; child cannot manage accounts',flush=True)
                moved=scratch/'搬迁 新位置';assert home.parent==moved.parent==scratch and not moved.exists();home.rename(moved);data=moved/'data';copy=moved/'PriceBook.exe'
                with running(copy,cwd,env):
                    assert hashlib.sha256((data/'secret.key').read_bytes()).hexdigest()==key_hash and not (data/CODE).exists()
                    ctx.close();ctx=br.new_context(viewport={'width':1280,'height':850});page=ctx.new_page();page.on('pageerror',lambda e:errors.append(str(e)));page.set_default_timeout(7500)
                    login(admin,a_phrase);page.locator('#h-unit').select_option('hundred');expect(page.locator('#coverage')).to_contain_text('1 / 1');expect(page.locator('#min')).to_have_text('1.00');expect(page.locator('#chart .point')).to_have_count(1)
                    page.get_by_role("button",name="删除此笔",exact=True).click()
                    page.get_by_role("button",name="确认移入回收站").click()
                    expect(page.locator("#coverage")).to_contain_text("0 / 0")
                    page.locator("#open-trash").click()
                    expect(page.locator("#trash-list")).to_contain_text("便携验收")
                    page.get_by_role("button",name="恢复原单",exact=True).click()
                    expect(page.locator("#min")).to_have_text("1.00")
                    expect(page.locator("#coverage")).to_contain_text("1 / 1")
                    with closing(sqlite3.connect((data/'ledger.sqlite3').as_uri()+'?mode=ro',uri=True)) as db:
                        assert db.execute('select count(*),sum(is_superuser) from auth_user').fetchone()==(2,1)
                        assert db.execute('select count(*) from book_purchase').fetchone()==(1,)
                    assert not errors and not trap.exists() and not (cwd/'data').exists();log=(data/'logs'/'backend.log').read_text(encoding='utf-8');assert pin not in log and a_phrase not in log and m_phrase not in log
                    print('PASS move whole directory and restart: accounts, key, original purchase and minimum retained',flush=True)
                # Console-only owner password recovery on the real executable, with the
                # program stopped and a pipe standing in for the hidden keyboard input.
                new_phrase='N!'+secrets.token_hex(3)
                backups_before=set((data/'backups').glob('before-password-reset-*.sqlite3'))
                with closing(sqlite3.connect((data/'ledger.sqlite3').as_uri()+'?mode=ro',uri=True)) as db:
                    old_hash=db.execute('select password from auth_user where username=?',(admin,)).fetchone()[0]
                with running(copy,cwd,env):
                    busy=subprocess.run([str(copy),'--reset-owner-password'],cwd=cwd,env=env,input=(new_phrase+'\n'+new_phrase+'\n').encode('utf-8'),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=60)
                    assert busy.returncode!=0 and '请先退出' in decode(busy.stdout),decode(busy.stdout)
                reset=subprocess.run([str(copy),'--reset-owner-password'],cwd=cwd,env=env,input=(new_phrase+'\n'+new_phrase+'\n').encode('utf-8'),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=60)
                output=decode(reset.stdout)
                assert reset.returncode==0,(reset.returncode,output)
                assert f'已重置管理员账号 {admin} 的密码。' in output and new_phrase not in output,output
                added=set((data/'backups').glob('before-password-reset-*.sqlite3'))-backups_before
                assert len(added)==1,added
                with closing(sqlite3.connect(next(iter(added)).as_uri()+'?mode=ro',uri=True)) as backup:
                    assert backup.execute('pragma quick_check').fetchone()==('ok',)
                    assert backup.execute('select count(*) from book_purchase').fetchone()==(1,)
                    assert backup.execute('select password from auth_user where username=?',(admin,)).fetchone()[0]==old_hash
                with closing(sqlite3.connect((data/'ledger.sqlite3').as_uri()+'?mode=ro',uri=True)) as db:
                    assert db.execute('select password from auth_user where username=?',(admin,)).fetchone()[0]!=old_hash
                ctx.close();ctx=br.new_context(viewport={'width':1280,'height':850});page=ctx.new_page();page.on('pageerror',lambda e:errors.append(str(e)));page.set_default_timeout(7500)
                with running(copy,cwd,env):
                    page.goto(url+'/login/');page.locator('[name=username]').fill(admin);page.locator('[name=password]').fill(a_phrase);page.get_by_role('button',name='登录',exact=True).click();expect(page.get_by_text('账号或密码不正确，或此账号不可用。')).to_be_visible()
                    login(admin,new_phrase);page.locator('#h-unit').select_option('hundred');expect(page.locator('#coverage')).to_contain_text('1 / 1');expect(page.locator('#min')).to_have_text('1.00')
                    with closing(sqlite3.connect((data/'ledger.sqlite3').as_uri()+'?mode=ro',uri=True)) as db:
                        assert db.execute('select count(*),sum(is_superuser) from auth_user').fetchone()==(2,1)
                        assert db.execute('select count(*) from book_purchase').fetchone()==(1,)
                assert not trap.exists() and not (cwd/'data').exists()
                print('PASS console reset needs the instance idle, backs up first, rejects the old password and keeps the ledger',flush=True)
            finally:ctx.close();br.close()
        # A mistyped flag must fail loudly instead of silently starting the server.
        try:
            typo=subprocess.run([str(copy),'--reset-owner-passwrod'],cwd=cwd,env=env,capture_output=True,timeout=30)
        except subprocess.TimeoutExpired:
            raise AssertionError('A mistyped flag started the server instead of failing')
        assert typo.returncode!=0 and '未知或多余的命令行参数' in decode(typo.stderr+typo.stdout),decode(typo.stderr+typo.stdout)
        assert not trap.exists() and not (cwd/'data').exists()
        print('PASS unknown command-line flag fails instead of starting the server',flush=True)
        if app_python:check_legacy_upgrade(app_python,copy,cwd,env,url)
        # Invalid configuration must remain untouched, not silently replaced or reset.
        bad=data/'config.toml';bad.write_text('port = "invalid"\n',encoding='utf-8');r=subprocess.run([str(copy)],cwd=cwd,env=env,capture_output=True,timeout=30);assert r.returncode!=0 and bad.read_text(encoding='utf-8')=='port = "invalid"\n';assert not trap.exists();print('PASS damaged config fails closed; no alternate data directory',flush=True)
    finally:
        if scratch.resolve().parent==base.resolve():shutil.rmtree(scratch)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--exe',required=True,type=Path);parser.add_argument('--browser');parser.add_argument('--app-python',type=Path,help='Optional source interpreter to create a disposable historical schema fixture');a=parser.parse_args();run(a.exe.resolve(strict=True),a.browser,a.app_python.resolve(strict=True) if a.app_python else None)
