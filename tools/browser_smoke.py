"""Optional real-browser acceptance. All accounts, databases and profiles are temporary.
Run with Python containing Playwright; point --app-python at the app virtualenv.
"""
import argparse
import csv
import io
import os
import re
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
        user='qa-reader';phrase=secrets.token_urlsafe(32)
        command(app_python,env,'manage.py','shell','-c',
                "import sys;from django.contrib.auth import get_user_model;u=get_user_model().objects.create_user('qa-reader');u.set_password(sys.stdin.read());u.save(update_fields=['password'])",stdin=phrase)
        with sync_playwright() as pw:
            browser=pw.chromium.launch(headless=True,**({'executable_path':browser_path} if browser_path else {}))
            ctx=browser.new_context(viewport={'width':375,'height':812});page=ctx.new_page();page.set_default_timeout(7000)
            errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            def loc(id):return page.locator('#'+id)
            def text(id,want):expect(loc(id)).to_have_text(want)
            def part(id,want):expect(loc(id)).to_contain_text(want)
            def tab(name):page.get_by_role('navigation').get_by_role('button',name=name,exact=True).click()
            def login(pg):
                pg.goto(origin+'/');expect(pg.get_by_role('button',name='登录',exact=True)).to_be_visible()
                pg.locator('[name=username]').fill(user);pg.locator('[name=password]').fill(phrase)
                pg.get_by_role('button',name='登录',exact=True).click();pg.wait_for_url(origin+'/')
                expect(pg.locator('#h-cat option')).to_have_count(4)
            def paid(channel):
                loc('paid-mode').click();loc('b-channel').fill(channel);loc('b-promo').fill('试验活动')
                expect(loc('go')).to_be_enabled()
                with page.expect_response(lambda r:'/api/buy/' in r.url and r.request.method=='POST') as done:loc('go').click()
                assert done.value.status in (200,201),done.value.status
                expect(loc('history')).to_be_visible()
            def login_memory():
                # Stub only the password manager in an isolated profile; never persist test credentials.
                profile=browser.new_context(viewport={"width":320,"height":720})
                try:
                    pg=profile.new_page();pg.set_default_timeout(7000)
                    pg.on("pageerror",lambda e:errors.append(str(e)))
                    requests=[]
                    pg.expose_function("saveRequested",lambda ok:requests.append(ok))
                    pg.add_init_script("""
                        if (window.PasswordCredential && navigator.credentials) {
                            navigator.credentials.store=async c=>{
                                await window.saveRequested(c instanceof PasswordCredential && c.id === "qa-reader");
                                throw new DOMException("Declined by test profile", "NotAllowedError");
                            };
                        }
                    """)
                    pg.goto(origin+"/login/?next=/account/")
                    name=pg.locator("[name=username]");password_field=pg.locator("[name=password]")
                    remember=pg.locator("#remember-account");save=pg.locator("#remember-password")
                    submit=pg.get_by_role("button",name="登录",exact=True)
                    expect(remember).to_be_visible();expect(remember).not_to_be_checked();expect(save).not_to_be_checked()
                    assert pg.evaluate("document.documentElement.scrollWidth<=innerWidth")
                    supported=save.is_enabled()
                    if supported:
                        save.check();expect(remember).to_be_checked()
                    else:remember.check()
                    name.fill(user);password_field.fill(secrets.token_urlsafe(24));submit.click()
                    expect(pg.get_by_role("alert")).to_be_visible();expect(password_field).to_have_value("")
                    assert not requests and pg.evaluate("localStorage.getItem('pricebook:login-name')") is None
                    password_field.fill(phrase);submit.click();pg.wait_for_url(origin+"/account/")
                    assert requests==([True] if supported else [])
                    assert pg.evaluate("Object.entries(localStorage)")==[["pricebook:login-name",user]]
                    assert pg.evaluate("sessionStorage.length")==0
                    pg.goto(origin+"/");pg.get_by_role("button",name="退出",exact=True).click()
                    pg.wait_for_url(origin+"/login/");pg.reload()
                    expect(name).to_have_value(user);expect(remember).to_be_checked();expect(save).not_to_be_checked()
                    expect(password_field).to_have_value("")
                    if supported:save.check()
                    remember.uncheck();expect(save).not_to_be_checked();pg.reload();expect(name).to_have_value("")
                    pg.add_init_script("Object.defineProperty(window,'PasswordCredential',{value:undefined})")
                    pg.reload();expect(save).to_be_disabled();remember.check()
                    name.fill(user);password_field.fill(phrase);submit.click();pg.wait_for_url(origin+"/")
                    assert requests==([True] if supported else [])
                    pg.get_by_role("button",name="退出",exact=True).click();expect(name).to_have_value(user)
                    print("PASS account opt-in, clear, failed login, logout, next, manager fallback; store request tested:",supported,flush=True)
                finally:profile.close()
            def entry_shortcuts():
                # The separate preferences account has no orders in this disposable instance.
                p=browser.new_page(viewport={'width':1280,'height':850})
                try:
                    p.set_default_timeout(6500);p.on('pageerror',lambda e:errors.append(str(e)))
                    p.goto(origin+'/login/');p.locator('[name=username]').fill('qa-prefs')
                    secret_field=p.locator('[name=password]');secret_field.fill(phrase)
                    p.get_by_role('button',name='显示密码',exact=True).click();expect(secret_field).to_have_attribute('type','text')
                    p.get_by_role('button',name='隐藏密码',exact=True).click();expect(secret_field).to_have_attribute('type','password')
                    p.get_by_role('button',name='登录',exact=True).click();p.wait_for_url(origin+'/')
                    def field(id):return p.locator('#'+id)
                    expect(field('coverage')).to_contain_text('0 / 0')
                    for picker,query,name in [('h-cat','XYY','洗衣液'),('e-cat','抽纸','抽纸')]:
                        field(picker+'-find').click();box=field(picker+'-query');box.fill(query)
                        expect(field(picker+'-list').locator('button')).to_have_text([name]);box.press('Enter')
                        for other in ('h-cat','e-cat'):expect(field(other).locator('option:checked')).to_have_text(name)
                    field('paid-mode').click();field('e-unit').select_option('hundred')
                    for key,value in [('amount','24'),('e-quantity','24'),('b-name','家用抽纸'),('b-channel','商场'),('b-promo','618'),('packs','24'),('sheets','100'),('b-date','2025-06-18')]:field(key).fill(value)
                    field('go').click();expect(field('coverage')).to_contain_text('1 / 1')
                    expect(field('products').locator('option')).to_have_attribute('value','家用抽纸')
                    field('scope-label').click();field('f-promo').select_option(label='618')
                    p.clock.set_fixed_time('2026-03-31T12:00:00+08:00')
                    field('quick-dates').get_by_text('近一个月').click();expect(field('f-from')).to_have_value('2026-02-28')
                    expect(field('f-to')).to_have_value('2026-03-31');expect(field('coverage')).to_contain_text('0 / 0')
                    check_date_range(p,'f')
                    field('quick-dates').get_by_text('全部日期').click();expect(field('f-promo')).to_have_value('618')
                    expect(field('coverage')).to_contain_text('1 / 1');field('clear-filters').click()
                    p.get_by_role('button',name='再买一笔').click()
                    for key,value in [('amount','24.00'),('e-unit','hundred'),('e-quantity','24'),('b-name','家用抽纸'),('b-channel','商场'),('b-promo',''),('packs','24'),('sheets','100'),('b-date','2026-03-31')]:expect(field(key)).to_have_value(value)
                    expect(field('editing')).to_be_hidden();expect(field('coverage')).to_contain_text('1 / 1')
                    field('amount').fill('18');p.once('dialog',lambda d:d.dismiss());p.get_by_role('button',name='再买一笔').click()
                    expect(field('amount')).to_have_value('18');field('go').click();expect(field('coverage')).to_contain_text('2 / 2')
                    expect(field('orders')).to_contain_text('实付 24.00 元');expect(field('orders')).to_contain_text('实付 18.00 元')
                    expect(field('stat-count')).to_have_text('2 笔');expect(field('stat-latest')).to_have_text('0.0075')
                    expect(field('stat-highest')).to_have_text('0.0100');expect(field('stat-average')).to_have_text('0.0088')
                    p.locator('#chart .point').first.hover()
                    expect(p.locator('.chart-tip')).to_contain_text('家用抽纸');expect(p.locator('.chart-tip')).to_contain_text('2025-06-18')
                    expect(p.locator('.chart-tip')).to_contain_text('商场 · 618');expect(p.locator('.chart-tip')).to_contain_text('实付 24.00 元')
                    field('amount').fill('21');field('e-quantity').fill('24');field('q-unit').select_option('hundred')
                    expect(field('vs-average')).to_contain_text('持平');expect(field('vs-latest')).to_contain_text('贵 0.13 元/百抽')
                    expect(field('h-unit')).to_have_value('sheet');expect(field('coverage')).to_contain_text('2 / 2')
                    field('q-unit').select_option('liter');expect(field('verdict')).to_contain_text('不能换算')
                    expect(field('vs-average')).to_be_empty();expect(field('vs-latest')).to_be_empty()
                    field('h-cat').select_option(label='卷纸');expect(field('coverage')).to_contain_text('0 / 0')
                    expect(field('products').locator('option')).to_have_count(0)
                    p.set_viewport_size({'width':375,'height':812})
                    field('list-label').click();field('more-orders').click();expect(field('order-state')).to_contain_text('没有符合条件')
                    assert not field('order-advanced').evaluate('d=>d.open')
                    field('order-filter-label').click();field('order-dates').get_by_text('近一个月').click()
                    expect(field('order-filter-label')).to_contain_text('已选 2 项')
                    check_date_range(p,'o')
                    field('order-clear').click();assert not field('order-advanced').evaluate('d=>d.open')
                    field('o-category').select_option(label='全部品类');lines=field('order-table').locator('tbody');expect(lines).to_have_count(2)
                    lines.first.locator('.order-toggle').click();expect(lines.first).to_contain_text('24 包 × 100 抽')
                    for width in (320,375,768,900,1280,375):
                        p.set_viewport_size({'width':width,'height':812})
                        assert p.evaluate('document.documentElement.scrollWidth<=innerWidth'),width
                    lines.first.get_by_role('button',name='再买一笔').click()
                    expect(field('b-channel')).to_have_value('商场');expect(field('amount')).to_have_value('18.00')
                    expect(field('b-name')).to_have_value('家用抽纸');expect(field('coverage')).to_contain_text('2 / 2')
                    field('amount').fill('17');field('go').click();expect(field('coverage')).to_contain_text('3 / 3')
                    field('more-orders').click();expect(lines).to_have_count(3);lines.first.locator('.order-toggle').click()
                    lines.first.get_by_role('button',name='编辑此笔').click();expect(field('editing')).to_be_visible()
                    field('amount').fill('16');field('go').click();expect(field('selected-record')).to_contain_text('实付 16.00 元')
                    field('more-orders').click();expect(lines).to_have_count(3);lines.first.locator('.order-toggle').click()
                    lines.first.get_by_role('button',name='删除此笔').click();lines.first.get_by_role('button',name='取消').click()
                    expect(lines).to_have_count(3);lines.first.get_by_role('button',name='删除此笔').click()
                    lines.first.get_by_role('button',name='确认移入回收站').click();expect(lines).to_have_count(2)
                    field('orders-back').click();expect(field('coverage')).to_contain_text('2 / 2')
                    expect(field('open-trash')).to_contain_text('1');expect(field('orders')).not_to_contain_text('16.00 元')
                    print('PASS order cards, cross-category repeat, edit in place, cancel and soft delete',flush=True)
                    print('PASS category search, repeat purchase, product suggestions, date shortcuts and password toggle',flush=True)
                    field('h-unit').select_option('jin')
                    p.get_by_role('navigation').get_by_role('button',name='记一笔／试算').click()
                    field('paid-mode').click()
                    for key, title in [('b-channel','渠道'),('b-promo','活动'),('b-name','商品名')]:
                        expect(field(key).locator('..')).to_have_text(title+'（选填）')
                        expect(field(key)).to_have_value('')
                        assert not field(key).evaluate('n=>n.required')
                    assert not field('b-channel').get_attribute('list')
                    expect(p.locator('#channels')).to_have_count(0)
                    p.set_viewport_size({'width':320, 'height':640})
                    unit_choices=field('e-unit').locator('option').all_text_contents()
                    assert len(unit_choices)==11 and '元/公斤' in unit_choices and '元/斤' in unit_choices
                    for label in unit_choices:
                        field('e-unit').select_option(label=label)
                        expect(field('quantity-unit')).to_have_text(label.removeprefix('元/'))
                        field('e-quantity').fill('3')
                        assert field('e-quantity').evaluate('''n=>{
                            const input=n.getBoundingClientRect(), tag=n.nextElementSibling.getBoundingClientRect();
                            const box=n.parentElement.getBoundingClientRect();
                            return getComputedStyle(n).textAlign==='left' && input.width>30 && Math.abs(input.left-box.left)<=2 &&
                                   input.right<=tag.left+0.5 && Math.abs(tag.right-box.right)<=2;
                        }'''),label
                    field('e-unit').select_option(label='元/斤');expect(field('quantity-unit')).to_have_text('斤')
                    field('amount').fill('18');field('e-quantity').fill('3');field('q-unit').select_option('jin')
                    expect(field('q-price')).to_have_text('6.00')
                    expect(field('form-status')).not_to_contain_text('重新填写本次总量')
                    field('go').click();expect(field('selected-record')).to_contain_text('3 斤')
                    expect(field('min-source')).not_to_contain_text('· ·')
                    expect(field('f-channel').locator('option')).to_have_text(['全部渠道','商场'])
                    field('more-orders').click();expect(lines).to_have_count(3)
                    expect(lines.first.locator('.ord-shop')).to_have_text('未填写')
                    lines.first.locator('.order-toggle').click();lines.first.get_by_role('button',name='编辑此笔').click()
                    expect(field('quantity-unit')).to_have_text('斤');expect(field('e-quantity')).to_have_value('3')
                    expect(field('b-channel')).to_have_value('')
                    field('b-channel').fill('X'*50);field('go').click()
                    expect(field('f-channel').locator('option')).to_have_count(3)
                    if not field('range').evaluate('n=>n.open'):field('scope-label').click()
                    field('f-channel').select_option('X'*50);expect(field('scope-label')).to_contain_text('X'*50)
                    assert field('range').evaluate('n=>n.scrollWidth<=n.clientWidth+1')
                    print('PASS optional metadata, free channel, blank edit and all 11 quantity suffixes at 320px',flush=True)
                finally:p.close()
            def check_desktop_panels():
                heights=page.evaluate("""() => [...document.querySelectorAll('.workbench > .screen')].map(s => {
                    const panel = s.getBoundingClientRect(), footer = s.querySelector('.notefoot').getBoundingClientRect();
                    return [panel.top, panel.bottom, footer.top, footer.bottom];
                })""")
                left,right=heights
                assert left[1]>left[0] and all(abs(a-b)<1 for a,b in zip(left,right)),heights
            def check_category_menus():
                page.set_viewport_size({'width':1280,'height':850})
                loc('manage-cats').click()
                for name in ('牙膏','洗衣液','保鲜膜','洗洁精'):
                    loc('cat-name').fill(name)
                    loc('cat-add').get_by_role('button',name='添加品类').click()
                    part('mgr-status',f'已添加“{name}”')
                loc('mgr-close').click()
                names=['保鲜膜','抽纸','厨房用湿巾','卷纸','柔顺剂','洗洁精','洗衣液','牙膏']
                def check_menus():
                    for picker,key in [('h-cat','End'),('e-cat','Home')]:
                        select=loc(picker)
                        expect(select.locator('option')).to_have_text(names)
                        if select.is_visible():
                            select.click()
                            sizes=select.evaluate("""s=>{const p=getComputedStyle(s,'::picker(select)');
                                return [parseFloat(p.height)-parseFloat(p.borderTopWidth)-parseFloat(p.borderBottomWidth),
                                        s.options[0].getBoundingClientRect().height,p.overflowY]}""")
                        else:
                            loc(picker+'-trigger').click()
                            assert loc(picker+'-list').evaluate('''s=>{
                                const r=s.getBoundingClientRect(), x=r.left+r.width/2;
                                return [r.top+3,r.bottom-3].every(y=>s.contains(document.elementFromPoint(x,y)));
                            }'''),picker
                            sizes=loc(picker+'-list').evaluate("s=>[s.clientHeight,s.firstChild.offsetHeight,getComputedStyle(s).overflowY]")
                        height,row,overflow=sizes
                        assert row>0 and abs(height-6*row)<1 and overflow=='auto',sizes
                        page.keyboard.press(key);page.keyboard.press('Enter')
                        for other in ('h-cat','e-cat'):
                            expect(loc(other).locator('option:checked')).to_have_text(names[-1 if key=='End' else 0])
                check_menus()
                loc('manage-cats').click();page.get_by_role('button',name='置顶：牙膏',exact=True).click()
                part('mgr-status','已置顶');loc('mgr-close').click();page.reload()
                for picker in ('h-cat','e-cat'):
                    expect(loc(picker).locator('option').first).to_have_text('牙膏')
                    expect(loc(picker).locator('option:checked')).to_have_text('保鲜膜')
                loc('manage-cats').click();page.get_by_role('button',name='取消置顶：牙膏',exact=True).click()
                part('mgr-status','取消置顶');loc('mgr-close').click()
                expect(loc('h-cat').locator('option')).to_have_text(names)
                # Exercise the fallback path even on Chromium builds with customizable select.
                page.add_init_script("const supports=CSS.supports.bind(CSS); CSS.supports=(...a)=>!a[0].includes('base-select')&&supports(...a)")
                page.reload();expect(loc('h-cat-trigger')).to_have_text('保鲜膜')
                page.set_viewport_size({'width':900,'height':570})
                check_menus()
                print('PASS pinyin-sorted category menus, six visible rows, keyboard, sync and reload',flush=True)
            def check_date_range(p, prefix):
                previous = p.viewport_size
                try:
                    for width in (320, 375, 390, 430, 480, 481, 768, 899, 900, 1280):
                        p.set_viewport_size({'width':width, 'height':780})
                        a, b = p.evaluate('''prefix => ['from','to'].map(k => {
                            const el=document.getElementById(prefix+'-'+k);
                            const r=el.getBoundingClientRect(), parent=el.closest('label').getBoundingClientRect();
                            return {left:r.left,top:r.top,right:r.right,bottom:r.bottom,width:r.width,
                                    inside:r.left>=parent.left-1 && r.right<=parent.right+1};
                        })''',prefix)
                        assert a['inside'] and b['inside'] and min(a['width'],b['width'])>120, (prefix,width,a,b)
                        if width<900:
                            assert a['bottom']<b['top'] and abs(a['left']-b['left'])<1, (prefix,width,a,b)
                        else:
                            assert a['right']<b['left'] and abs(a['top']-b['top'])<1, (prefix,width,a,b)
                        assert p.evaluate('document.documentElement.scrollWidth<=innerWidth'), (prefix,width)
                finally:
                    p.set_viewport_size(previous)
                print('PASS date range alignment and containment at phone and desktop widths:',prefix,flush=True)

            def check_pricing_layout():
                for mode in ('trial-mode','paid-mode'):
                    loc(mode).click()
                    loc('amount').press('Tab');expect(loc('e-unit')).to_be_focused()
                    loc('e-unit').press('Tab');expect(loc('e-quantity')).to_be_focused()
                    loc('e-quantity').press('Tab');expect(loc('packs')).to_be_focused()
                    for width in (320,375,768,900,1280):
                        page.set_viewport_size({'width':width,'height':850})
                        if width>=900:check_desktop_panels()
                        pos=page.evaluate("""() => {
                            const box = id => document.getElementById(id).getBoundingClientRect();
                            const unit = box('e-unit'), qty = box('e-quantity');
                            const pack = document.getElementById('specs').closest('fieldset').getBoundingClientRect();
                            return {first: Math.max(box('e-cat').bottom, box('amount').bottom),
                                    unit, qty, pack, paid: box('paid-fields')};
                        }""")
                        unit,qty=pos['unit'],pos['qty']
                        assert pos['first']<=min(unit['top'],qty['top']), (mode,width,pos)
                        assert unit['right']<=qty['left'] and abs(unit['bottom']-qty['bottom'])<2, (mode,width,pos)
                        assert max(unit['bottom'],qty['bottom'])<=pos['pack']['top'], (mode,width,pos)
                        if mode=='paid-mode':assert pos['pack']['bottom']<=pos['paid']['top'], (width,pos)
                    page.set_viewport_size({'width':375,'height':812})
                print('PASS pricing before optional packaging in trial and paid modes, including keyboard order',flush=True)
            def check_date_layout():
                loc('paid-mode').click();loc('b-date').fill('2025-01-01')
                for width in (320,375,390,480,481,560,768,900,1024,1280):
                    page.set_viewport_size({'width':width,'height':850})
                    pos=page.evaluate("""() => {const a=document.querySelector('#b-date').getBoundingClientRect(),b=document.querySelector('#b-channel').getBoundingClientRect();return {topA:a.top,topB:b.top,rightA:a.right,leftB:b.left,widthA:a.width}}""")
                    same=abs(pos['topA']-pos['topB'])<5
                    assert not same or (pos['rightA']+2<=pos['leftB'] and pos['widthA']>=220), (width,pos)
                page.set_viewport_size({'width':375,'height':812})
                print('PASS date/channel fields do not crowd or overlap on mobile and desktop',flush=True)
            def trash_only_category():
                page.set_viewport_size({"width":320,"height":760})
                loc("h-cat").select_option(label="卷纸");part("coverage","0 / 0")
                tab("记一笔／试算");loc("amount").fill("8");loc("e-quantity").fill("1");paid("回收测试")
                part("selected-record","回收测试")
                page.get_by_role("button",name="删除此笔",exact=True).click()
                page.get_by_role("button",name="确认移入回收站").click();part("coverage","0 / 0")
                loc("manage-cats").click()
                page.get_by_role("button",name="移除：卷纸",exact=True).click()
                page.get_by_role("button",name="确认移除：卷纸",exact=True).click();part("mgr-status","已移除")
                loc("mgr-close").click();loc("open-trash").click();part("trash-list","原品类已移除")
                expect(loc("trash-list").get_by_role("button",name="恢复原单")).to_have_count(0)
                assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
                page.get_by_role("button",name="去管理品类").click()
                page.get_by_role("button",name="彻底删除：卷纸",exact=True).click()
                expect(page.locator(".purge-box")).to_contain_text("0 笔实购，回收站 1 笔，共 1 笔")
                expect(loc("purge-name")).to_be_visible()
                expect(page.get_by_role("button",name="确认彻底删除：卷纸")).to_be_disabled()
                loc("mgr-close").click();loc("manage-cats").click();loc("list-archived").click()
                page.get_by_role("button",name="恢复：卷纸",exact=True).click();part("mgr-status","已恢复")
                loc("mgr-close").click();loc("open-trash").click();part("trash-list","回收测试")
                page.route("**/api/state/",lambda r:r.fulfill(status=503,json={"error":"模拟读取失败"}),times=1)
                page.get_by_role("button",name="恢复原单").click();part("app-status","已恢复至")
                expect(loc("retry-history")).to_be_visible();loc("retry-history").click()
                text("open-trash","回收站");loc("open-trash").click();part("trash-status","回收站为空")
                loc("trash-close").click();loc("h-cat").select_option(label="卷纸");part("coverage","1 / 1")
                part("selected-record","回收测试");text("min","8.00")
                print("PASS trash-only category protection, unarchive, recovery after read failure, empty bin at 320px",flush=True)
            def view_preferences():
                # A new browser profile starts with no view choices. Each account has its own choices.
                command(app_python,env,'manage.py','shell','-c',
                        "import sys;from django.contrib.auth import get_user_model;u=get_user_model().objects.create_user('qa-prefs');u.set_password(sys.stdin.read());u.save(update_fields=['password'])",stdin=phrase)
                memctx=browser.new_context(viewport={'width':375,'height':812})
                try:
                    mp=memctx.new_page();mp.set_default_timeout(7000);mp.on('pageerror',lambda e:errors.append(str(e)))
                    def mloc(id):return mp.locator('#'+id)
                    def signin(name,password):
                        mp.locator('[name=username]').fill(name);mp.locator('[name=password]').fill(password)
                        mp.get_by_role('button',name='登录',exact=True).click();mp.wait_for_url(origin+'/')
                        expect(mloc('h-cat').locator('option')).to_have_count(4)
                    def remembered(label,unit,quote,entry=''):
                        expect(mloc('h-unit')).to_have_value(unit);expect(mloc('q-unit')).to_have_value(quote)
                        if entry:expect(mloc('e-unit')).to_have_value(entry)
                        assert mloc('h-cat').evaluate("e=>e.selectedOptions[0].textContent")==label
                    def entry_tab():
                        mp.get_by_role('navigation').get_by_role('button',name='记一笔／试算',exact=True).click()
                    mp.goto(origin+'/');signin('qa-owner',phrase)
                    remembered('抽纸','sheet','sheet')  # no saved choice yet: packaging default
                    mloc('h-cat').select_option(label='洗衣液');expect(mloc('h-unit')).to_have_value('kilo')
                    mloc('h-unit').select_option('liter');expect(mloc('min-unit')).to_have_text('元/升')
                    entry_tab();mloc('q-unit').select_option('ml');expect(mloc('e-unit')).to_have_value('kilo')
                    mloc('e-unit').select_option('jin');mloc('e-quantity').fill('2')
                    mp.reload();remembered('洗衣液','liter','ml','jin');expect(mloc('e-quantity')).to_have_value('')
                    mloc('h-cat').select_option(label='柔顺剂');expect(mloc('h-unit')).to_have_value('liter')
                    mloc('h-unit').select_option('ml');entry_tab();mloc('q-unit').select_option('liter')
                    expect(mloc('e-unit')).to_have_value('liter')  # this category has no saved entry unit yet
                    mloc('e-unit').select_option('gram');expect(mloc('measure')).to_have_value('mL')
                    mp.reload();remembered('柔顺剂','ml','liter','gram')
                    mloc('h-cat').select_option(label='洗衣液');remembered('洗衣液','liter','ml','jin')
                    mloc('h-cat').select_option(label='抽纸');remembered('抽纸','sheet','sheet','sheet')
                    mp.get_by_role('button',name='退出',exact=True).click();expect(mp.get_by_role('button',name='登录',exact=True)).to_be_visible()
                    signin('qa-prefs',phrase);remembered('抽纸','sheet','sheet','sheet')
                    entry_tab();mloc('e-unit').select_option('hundred')
                    mp.get_by_role('button',name='退出',exact=True).click();signin('qa-owner',phrase)
                    remembered('抽纸','sheet','sheet','sheet');mloc('h-cat').select_option(label='洗衣液');remembered('洗衣液','liter','ml','jin')
                    mp.get_by_role('button',name='退出',exact=True).click();signin('qa-prefs',phrase)
                    remembered('抽纸','sheet','sheet','hundred');mloc('h-cat').select_option(label='洗衣液');remembered('洗衣液','kilo','kilo','kilo')
                    entry_tab();mloc('e-unit').select_option('hundred')  # a manual override is remembered, even for a liquid
                    mloc('measure').select_option('g');entry_tab();expect(mloc('e-unit')).to_have_value('gram')
                    mloc('e-unit').select_option('jin');mloc('measure').select_option('kg');expect(mloc('e-unit')).to_have_value('kilo')  # packaging sync replaces the manual choice
                    print('PASS browser remembers category, comparison, trial display and entry units per account',flush=True)
                finally:memctx.close()
            def trash_flow():
                def bin_order():
                    return loc("trash-list").locator("li").filter(has_text="临时编辑单")
                loc("open-trash").click();part("trash-status","共 2 笔")
                expect(bin_order()).to_contain_text("1 升");expect(bin_order()).to_contain_text("1 千克")
                expect(bin_order()).to_contain_text("6.00");part("trash-list","纸品示例")
                assert loc("trash").evaluate("d=>d.scrollWidth<=d.clientWidth")
                bin_order().get_by_role("button",name="恢复原单").click()
                expect(loc("trash")).to_be_hidden();part("selected-record","临时编辑单")
                part("coverage","3 / 3");text("min","6.00")
                page.get_by_role("button",name="删除此笔",exact=True).click()
                page.get_by_role("button",name="确认移入回收站").click();part("coverage","2 / 2")
                loc("open-trash").click();part("trash-status","共 2 笔")
                paper=loc("trash-list").locator("li").filter(has_text="纸品示例")
                paper.get_by_role("button",name="彻底删除",exact=True).click()
                expect(paper).to_contain_text("无法从回收站恢复");paper.get_by_role("button",name="取消").click()
                expect(paper).to_be_visible();paper.get_by_role("button",name="彻底删除",exact=True).click()
                with page.expect_response(lambda r:"/api/trash/" in r.url and r.request.method=="POST") as purge:
                    paper.get_by_role("button",name="确认彻底删除").click()
                assert purge.value.status==200
                expect(loc("trash")).to_be_hidden();part("open-trash","1");loc("open-trash").click()
                part("trash-status","共 1 笔");expect(paper).to_have_count(0);loc("trash-close").click()
                print("PASS mobile recycle bin, original order recovery, cancel and explicit permanent deletion",flush=True)
            def check_purchase_switch():
                notices=[]
                def cancel(dialog):
                    notices.append(dialog.message);dialog.dismiss()
                tab('记一笔／试算');loc('paid-mode').click()
                draft={'amount':'24','e-quantity':'2400','packs':'24','b-channel':'临时渠道','b-name':'未保存的商品'}
                for field,value in draft.items():loc(field).fill(value)
                expect(loc('go')).to_be_enabled()
                for picker,view in [('e-cat','记一笔／试算'),('h-cat','品类历史')]:
                    tab(view);page.once('dialog',cancel)
                    loc(picker).select_option(label='洗衣液')
                    for side in ('e-cat','h-cat'):expect(loc(side).locator('option:checked')).to_have_text('抽纸')
                    for field,value in draft.items():expect(loc(field)).to_have_value(value)
                    expect(loc('paid-mode')).to_have_attribute('aria-pressed','true')
                assert len(notices)==2 and all('尚未保存' in message for message in notices),notices
                page.once('dialog',lambda d:d.accept());loc('h-cat').select_option(label='洗衣液')
                expect(loc('h-unit')).to_have_value('kilo');expect(loc('amount')).to_have_value('')
                tab('记一笔／试算');loc('paid-mode').click()
                loc('e-cat').select_option(label='抽纸')  # A clean form has no confirmation.
                expect(loc('e-unit')).to_have_value('sheet');tab('品类历史');part('coverage','0 / 0')
                print('PASS unsaved purchase survives cancelled switches from both menus; discard and clean switches',flush=True)
            def check_dense_points():
                loc('scope-label').click();loc('f-channel').select_option(label='样例')
                part('coverage','51 / 51')
                points=page.locator('#chart .point')
                for width in (1280,375):
                    page.set_viewport_size({'width':width,'height':850})
                    loc('chart').evaluate("el=>el.scrollIntoView({block:'center'})")
                    # Overlapping hit areas: exact center and a nearby tap outside the visible dot.
                    for index,dy in ((15,0),(29,10)):
                        point=points.nth(index)
                        x,y=point.evaluate("""(el,dy)=>{
                            const p=new DOMPoint(0,dy).matrixTransform(el.getScreenCTM());
                            return [p.x,p.y];
                        }""",dy)
                        page.mouse.click(x,y)
                        expect(point).to_have_attribute('aria-pressed','true')
                    chosen=loc('selected-record').inner_text();minimum=loc('min').inner_text()
                    loc('chart-in').click();expect(points).to_have_count(26)
                    loc('chart-range').press('Home');expect(loc('chart-range')).to_have_value('0')
                    loc('chart').evaluate("el=>el.scrollIntoView({block:'center'})")
                    box=loc('chart').bounding_box();x,y=box['x']+.7*box['width'],box['y']+.5*box['height']
                    page.mouse.move(x,y);page.mouse.down();page.mouse.move(x-.35*box['width'],y,steps=6);page.mouse.up()
                    assert int(loc('chart-range').input_value())>0
                    assert loc('selected-record').inner_text()==chosen and loc('min').inner_text()==minimum
                    if width==375:
                        # A browser can suppress click immediately after a finger pan. The first tap still selects.
                        loc('chart-range').press('Home')
                        session=page.context.new_cdp_session(page)
                        try:
                            def touch(event,offset):
                                coords=[] if event=='touchEnd' else [{'x':round(x-offset),'y':round(y)}]
                                session.send('Input.dispatchTouchEvent',{'type':event,'touchPoints':coords})
                            touch('touchStart',0)
                            for delta in range(20,141,20):touch('touchMove',delta)
                            touch('touchEnd',0)
                            assert int(loc('chart-range').input_value())>0
                            assert loc('selected-record').inner_text()==chosen
                            target=points.nth(4);box_tap=target.bounding_box()
                            x=box_tap['x']+box_tap['width']/2;y=box_tap['y']+box_tap['height']/2
                            touch('touchStart',0);touch('touchEnd',0)
                            expect(target).to_have_attribute('aria-pressed','true');expect(page.locator('.chart-tip')).to_be_visible()
                        finally:session.detach()
                    part('coverage','51 / 51');loc('chart-reset').click();expect(points).to_have_count(51)
                    expect(loc('chart-range')).to_be_hidden()
                page.set_viewport_size({'width':1280,'height':850})
                loc('clear-filters').click();part('coverage','55 / 55');loc('scope-label').click()
                print('PASS nearest point under overlapping chart targets on desktop and phone widths',flush=True)
            def paged_history_and_security():
                # All fixtures below live only in the disposable instance created in scratch().
                command(app_python,env,"manage.py","shell","-c",
                        "import sys; from datetime import date,timedelta; from django.contrib.auth import get_user_model; from book.models import Category,Purchase; "
                        "get_user_model().objects.create_superuser('qa-owner',None,sys.stdin.read()); "
                        "c=Category.objects.get(name='厨房用湿巾'); "
                        "Purchase.objects.bulk_create([Purchase(category=c,unit='sheet',quantity='100',channel='样例',"
                        "date=date(2025,1,1)+timedelta(weeks=i),spec={},cents=400+i) for i in range(51)]); "
                        "Purchase.objects.create(category=c,unit='hundred',quantity='24',channel='迁移旧单',date='2024-01-01',"
                        "spec={'packs':24,'sheets':100},legacy_quantities={'packs':'24','sheets':'2400'},cents=2400); "
                        "c.version+=1; c.save(update_fields=['version'])",stdin=phrase)
                page.reload();loc("h-cat").select_option(label="厨房用湿巾");part("coverage","55 / 55")
                check_dense_points()
                loc("list-label").click();expect(loc("orders").locator("li")).to_have_count(3)
                check_desktop_panels()
                assert loc('orders').evaluate('el=>el.scrollHeight<=el.clientHeight')
                with page.expect_response(lambda r:"record=" in r.url) as read:
                    page.locator("#chart .point").first.focus();page.keyboard.press("Enter")
                assert read.value.status==200
                part('selected-record','迁移旧单')
                loc('amount').fill('18');loc('e-quantity').fill('24');expect(loc('go')).to_be_enabled()
                loc('more-orders').scroll_into_view_if_needed();offset=page.evaluate('window.scrollY')
                loc('more-orders').click();lines=loc('order-table').locator('tbody')
                expect(lines).to_have_count(20);part('order-total','55 笔')
                expect(loc('o-category').locator('option:checked')).to_have_text('厨房用湿巾')
                loc('order-next').click();expect(loc('o-page')).to_have_value('2');expect(lines).to_have_count(20)
                loc('o-size').select_option('50');expect(lines).to_have_count(50)
                loc('o-size').select_option('100');expect(lines).to_have_count(55)
                loc('o-sort').select_option('date');expect(lines.first).to_contain_text('迁移旧单')
                lines.first.locator('.order-toggle').click();expect(lines.first).to_contain_text('24 包 × 100 抽')
                loc('o-channel').select_option(label='样例');expect(lines).to_have_count(51)
                loc('o-product').fill('找不到');expect(loc('order-state')).to_contain_text('没有符合条件')
                loc('order-clear').click();expect(lines).to_have_count(55)
                loc('o-unit').select_option('pack');loc('o-sort').select_option('price')
                expect(lines.first.locator('.ord-rate')).to_contain_text('1.00');expect(lines.last).to_contain_text('不可比')
                loc('o-category').select_option(label='全部品类');expect(lines).not_to_have_count(55)
                expect(loc('order-total')).not_to_be_empty();assert lines.count()>55
                page.go_back();expect(loc('more-orders')).to_be_visible();expect(loc('amount')).to_have_value('18')
                expect(loc('e-quantity')).to_have_value('24');part('selected-record','迁移旧单')
                assert abs(page.evaluate('window.scrollY')-offset)<2
                expect(loc('orders').locator('li')).to_have_count(3)
                print('PASS newest-three preview, account-wide orders, exact price sort, paging and native Back',flush=True)
                loc("h-unit").select_option("pack");text("min","1.00");part("coverage","1 / 55")
                page.get_by_role("button",name="编辑此笔").click();loc("amount").fill("21.60");text("q-price","0.90")
                loc("e-quantity").fill("21");text("q-price","—");part("verdict","不能换算");loc("cancel-edit").click()
                owner=browser.new_context(viewport={"width":375,"height":820})
                try:
                    admin=owner.new_page();admin.goto(origin+"/")
                    admin.locator("[name=username]").fill("qa-owner");admin.locator("[name=password]").fill(phrase)
                    admin.get_by_role("button",name="登录",exact=True).click();admin.wait_for_url(origin+"/")
                    assert admin.evaluate("document.documentElement.scrollWidth<=innerWidth")
                    admin.get_by_role('link',name='账户管理').click();admin.get_by_role('link',name='备份管理').click()
                    assert admin.evaluate('document.documentElement.scrollWidth<=innerWidth')
                    admin.locator('[name=current_password]').fill(phrase)
                    admin.get_by_role('button',name='验证密码并创建备份').click()
                    expect(admin.get_by_role('status')).to_contain_text('已创建并校验')
                    admin.reload();expect(admin.locator('#backup-list li')).to_have_count(1)
                    expect(admin.locator('#backup-list')).to_contain_text('手动备份')
                    assert page.request.get(origin+'/accounts/backups/').status==403
                    admin.get_by_role('link',name='账户管理').click();admin.get_by_role('link',name='管理子账户').click()
                    admin.locator("[name=current_password]").fill(phrase);admin.locator("summary").click()
                    admin.get_by_role("button",name="确认停用").click();expect(admin.get_by_role("status")).to_contain_text("已停用")
                    admin.locator("[name=current_password]").fill(phrase);admin.get_by_role("button",name="恢复子账户").click()
                    expect(admin.get_by_role("status")).to_contain_text("已恢复");page.reload();page.wait_for_url("**/login/**")
                finally:owner.close()
                login(page);page.get_by_role("link",name="我的账户").click()
                page.locator("[name=current_password]").fill(phrase);replacement=secrets.token_urlsafe(15)
                for name in ("new_password1","new_password2"):page.locator(f"[name={name}]").fill(replacement)
                page.get_by_role("button",name="保存新密码").click();expect(page.get_by_role("status")).to_contain_text("密码已更新")
                page.get_by_role("link",name="返回账本").click();expect(loc("h-cat").locator("option")).to_have_count(4)
                print("PASS paged history, on-demand chart details, legacy preview, disable/reactivate, password change",flush=True)
            def stability():
                # Isolate the new cases in the empty category created by the management check.
                loc('h-cat').select_option(label='厨房用湿巾');part('coverage','0 / 0')
                loc('amount').fill('24');loc('e-unit').select_option('hundred');loc('e-quantity').fill('24')
                text('q-price','0.0100');loc('e-unit').select_option('sheet')
                expect(loc('e-quantity')).to_have_value('');part('form-status','重新填写本次总量')
                text('q-price','—');expect(loc('go')).to_be_disabled()
                loc('e-unit').select_option('hundred');loc('e-quantity').fill('24');text('q-price','0.0100')
                writes=[];page.on('request',lambda r:writes.append(r.url) if '/api/buy/' in r.url else None)
                def interrupt_read(pattern='**/api/state/'):
                    page.route(pattern,lambda r:r.fulfill(status=503,json={'error':'测试：刷新失败'}),times=1)
                def recover(n):
                    part('app-status','历史刷新失败');expect(loc('go')).to_be_disabled()
                    assert loc('draft').evaluate('f=>Boolean(f.closest("[inert]"))')
                    loc('retry-history').click();expect(loc('retry-history')).to_be_hidden()
                    part('coverage',f'{n} / {n}');expect(loc('amount')).to_have_value('')
                    expect(loc('go')).to_be_disabled();assert len(writes)==n,writes
                interrupt_read();paid('新店');recover(1);text('min','0.0100')
                page.get_by_role('button',name='编辑此笔').click();loc('amount').fill('12');text('q-price','0.0050')
                interrupt_read('**/api/history/**');loc('go').click();part('app-status','历史刷新失败')
                loc('retry-history').click();text('min','0.0050');part('coverage','1 / 1')
                expect(loc('go')).to_be_disabled();assert len(writes)==2 and writes[1].startswith(writes[0]) and writes[1]!=writes[0]
                loc('amount').fill('18');loc('e-quantity').fill('24');text('q-price','0.0075')
                if not loc('range').evaluate('d=>d.open'):loc('scope-label').click()
                loc('f-from').fill('2026-01-02');loc('f-to').fill('2026-01-01')
                part('min-source','起始日期不能晚于截止日期');text('q-price','—');text('breakeven','')
                expect(loc('go')).to_be_disabled();loc('clear-filters').click();text('q-price','0.0075')
                expect(loc('form-status')).not_to_contain_text('起始日期不能晚于截止日期')
                expect(loc('app-status')).not_to_contain_text('起始日期不能晚于截止日期')
                other=browser.new_context(viewport={'width':1280,'height':850})
                try:
                    peer=other.new_page();peer.goto(origin+'/');peer.locator('[name=username]').fill(user);peer.locator('[name=password]').fill(phrase)
                    peer.get_by_role('button',name='登录',exact=True).click();peer.wait_for_url(origin+'/')
                    peer.locator('#h-cat').select_option(label='厨房用湿巾');expect(peer.locator('#min')).to_have_text('0.0050')
                    for name,shop in (('薄款','乙'),('加厚款','丙')):
                        peer.locator('#amount').fill('6');peer.locator('#e-unit').select_option('hundred')
                        peer.locator('#e-quantity').fill('24');peer.locator('#paid-mode').click();peer.locator('#b-channel').fill(shop)
                        peer.locator('#b-name').fill(name)
                        peer.locator('#go').click();expect(peer.locator('#selected-record')).to_contain_text(shop)
                    loc('amount').fill('9');text('min','0.0025');part('verdict','50%');part('breakeven','6.00 元')
                    expect(page.locator('#chart .point')).to_have_count(2);page.locator('#chart .point-count').click()
                    expect(loc('same-orders').locator('option')).to_have_count(2)
                    expect(loc('same-orders').locator('option').nth(1)).to_contain_text('加厚款')
                    row=loc('orders').locator('button').filter(has_text='加厚款')
                    expect(row).to_contain_text('实付 6.00 元 · 24 百抽');expect(row).to_contain_text('0.0025 元/抽')
                    expect(row).to_contain_text('丙');expect(loc('orders')).to_contain_text('薄款')
                    loc('same-orders').select_option(index=1);part('selected-record','丙')
                    loc('same-orders').select_option(index=0);part('selected-record','乙')
                    assert len(writes)==2,writes
                finally:other.close()
                print('PASS committed writes retry reads only, invalid filters, quantity reset, second device and overlapping points',flush=True)
            try:
                with server(app_python,env):
                    login_memory()
                    login(page);part('coverage','0 / 0')
                    for picker in ('h-cat','e-cat'):
                        assert loc(picker).locator('option').all_text_contents()==['抽纸','卷纸','柔顺剂','洗衣液']
                    expect(loc('h-unit')).to_have_value('sheet');text('min-unit','元/抽')
                    check_purchase_switch()
                    loc('h-unit').select_option('hundred')
                    tab('记一笔／试算');expect(loc('e-unit').locator('option')).to_have_count(11)
                    expect(loc('e-unit')).to_have_value('sheet')
                    loc('amount').fill('24');loc('e-unit').select_option('hundred');loc('e-quantity').fill('24')
                    loc('packs').fill('24');loc('sheets').fill('100');text('q-price','1.00')
                    check_pricing_layout()
                    check_date_layout();paid('纸品示例');text('min','1.00');expect(page.locator('#chart .point')).to_have_count(1)
                    loc('h-unit').select_option('liter');text('min','—');part('coverage','0 / 1')
                    expect(page.locator('#chart .point')).to_have_count(0);part('orders','不参与本单位比价')
                    part('orders','实付 24.00 元 · 24 百抽')
                    part('selected-record','24 百抽');part('selected-record','24 包 × 100 抽')
                    tab('记一笔／试算');expect(loc('e-unit')).to_have_value('hundred')
                    loc('amount').fill('5');loc('e-unit').select_option('liter');loc('e-quantity').fill('0.5')
                    loc('packs').fill('');loc('sheets').fill('');text('q-price','10.00');paid('标容店')
                    text('min','10.00');part('coverage','1 / 2');expect(page.locator('#chart .point')).to_have_count(1)
                    part('selected-record','0.5 升');loc('h-unit').select_option('kilo');text('min','10.00');part('min-label','估算')
                    tab('记一笔／试算');expect(loc('e-unit')).to_have_value('liter')
                    loc('amount').fill('4');loc('e-unit').select_option('kilo');loc('e-quantity').fill('0.5')
                    page.get_by_text('补充总净重（选填）',exact=True).click();loc('paper-g').fill('500');text('q-price','8.00');paid('标重店')
                    text('min','8.00');expect(page.locator('#chart .point')).to_have_count(2);part('coverage','2 / 3')
                    loc('h-unit').select_option('pack');text('min','—');expect(page.locator('#chart .point')).to_have_count(0)
                    part('coverage','0 / 3');part('chart-caption','原订单仍在购买明细中')
                    tab('记一笔／试算');loc('amount').fill('24');loc('e-unit').select_option('pack');loc('e-quantity').fill('24')
                    text('q-price','1.00');paid('包装店');text('min','1.00');part('coverage','1 / 4')
                    loc('h-unit').select_option('hundred');text('min','1.00');part('coverage','1 / 4')
                    tab('记一笔／试算');loc('trial-mode').click();loc('amount').fill('17.10')
                    loc('e-unit').select_option('hundred');loc('e-quantity').fill('18');text('q-price','0.95')
                    part('breakeven','18.00 元');text('min','1.00')
                    loc('q-unit').select_option('sheet');text('q-price','0.0095');part('verdict','元/抽');part('breakeven','18.00 元')
                    expect(loc('e-unit')).to_have_value('hundred');expect(loc('e-quantity')).to_have_value('18');text('min','1.00')
                    for width in (320,375,768,1280):
                        page.set_viewport_size({'width':width,'height':850})
                        box=page.evaluate("""() => {const a=document.getElementById('q-price').getBoundingClientRect(),b=document.getElementById('q-unit').getBoundingClientRect(),q=document.getElementById('quote').getBoundingClientRect();return {ar:a.right,ab:a.bottom,bl:b.left,bt:b.top,br:b.right,ql:q.left,qr:q.right}}""")
                        assert box['ql']-1<=box['bl'] and box['br']<=box['qr']+1, (width,box)
                        assert box['ar']<=box['bl']+1 or box['bt']>=box['ab'], (width,box)
                    page.set_viewport_size({'width':375,'height':812})
                    loc('q-unit').select_option('hundred');text('q-price','0.95')
                    paid('纸品示例')
                    text('min','0.95');expect(page.locator('#chart .point')).to_have_count(2)
                    page.get_by_role('button',name='编辑此笔').click();expect(loc('e-quantity')).to_have_value('18')
                    loc('amount').fill('19.80');text('q-price','1.10');loc('amount').press('Tab')
                    expect(loc('go')).to_be_enabled();loc('go').click();text('min','1.00')
                    page.get_by_role('button',name='删除此笔',exact=True).click()
                    page.get_by_role('button',name='确认移入回收站').click();expect(page.locator('#chart .point')).to_have_count(1)
                    print('PASS arbitrary unit records, incompatible history, chart, quote isolation and edit/delete',flush=True)
                    tab('记一笔／试算');loc('e-unit').select_option('hundred');loc('e-quantity').fill('24')
                    tab('品类历史');loc('h-cat').select_option(label='洗衣液');text('min-unit','元/千克')
                    tab('记一笔／试算')
                    expect(loc('e-unit')).to_have_value('kilo');expect(loc('e-quantity')).to_have_value('')
                    text('quantity-label','本次总量');text('quantity-unit','公斤')
                    expect(loc('e-quantity')).to_have_attribute('aria-describedby','quantity-unit')
                    if loc('measure').input_value()!='kg':loc('measure').select_option('kg')
                    loc('e-unit').select_option('liter');loc('e-quantity').fill('3')
                    loc('measure').select_option('g');expect(loc('e-unit')).to_have_value('gram')
                    expect(loc('e-quantity')).to_have_value('');part('form-status','重新填写本次总量')
                    loc('e-unit').select_option('liter');expect(loc('measure')).to_have_value('g')
                    loc('e-quantity').fill('5');loc('measure').select_option('kg')
                    expect(loc('e-unit')).to_have_value('kilo');expect(loc('e-quantity')).to_have_value('')
                    for packaging,pricing in [('L','liter'),('mL','ml'),('g','gram'),('kg','kilo')]:
                        loc('measure').select_option(packaging);expect(loc('e-unit')).to_have_value(pricing)
                        text('quantity-unit',{'kg':'公斤','g':'克','L':'升','mL':'毫升'}[packaging])
                    loc('e-unit').select_option('liter');expect(loc('measure')).to_have_value('kg')
                    loc('e-quantity').fill('3')
                    loc('e-cat').select_option(label='抽纸');expect(loc('measure')).to_have_count(0)
                    expect(loc('e-unit')).to_have_value('hundred');expect(loc('e-quantity')).to_have_value('')
                    loc('e-cat').select_option(label='柔顺剂');expect(loc('e-unit')).to_have_value('liter')
                    loc('e-cat').select_option(label='洗衣液')
                    expect(loc('e-unit')).to_have_value('liter');expect(loc('h-unit')).to_have_value('kilo')
                    print('PASS packaging unit sync, manual pricing override, quantity clearing and remembered category units',flush=True)
                    tab('记一笔／试算');loc('amount').fill('33');loc('e-unit').select_option('kilo');loc('e-quantity').fill('3')
                    loc('bottles').fill('2');loc('per-bottle').fill('1.5');loc('measure').select_option('kg')
                    text('q-price','11.00');paid('标重店');text('min','11.00')
                    tab('记一笔／试算');loc('amount').fill('5');loc('e-unit').select_option('ml');loc('e-quantity').fill('500')
                    loc('bottles').fill('1');loc('per-bottle').fill('500');loc('measure').select_option('mL')
                    text('q-price','10.00');part('quote-label','估算');part('breakeven','5.50 元')
                    paid('标容店');text('min','10.00');part('selected-record','500 毫升')
                    loc('h-unit').select_option('liter');text('min','10.00');text('min-label','历史最低单价')
                    loc('h-unit').select_option('jin');text('min','5.00');text('min-label','历史最低单价（估算）')
                    expect(page.locator('#chart .point')).to_have_count(2)
                    loc('range').locator('summary').click();loc('f-channel').select_option('标重店')
                    text('min','5.50');text('min-label','筛选内最低单价')
                    loc('clear-filters').click();text('min','5.00')
                    with page.expect_download() as pending:page.get_by_role('link',name='导出',exact=True).click()
                    rows=list(csv.reader(io.StringIO(Path(pending.value.path()).read_text(encoding='utf-8-sig'))))
                    assert len(rows)==7 and any('500 毫升' in r[7] and r[8]=='元/毫升' and r[9]=='500' for r in rows[1:]),rows
                    backup=tmp/'backup.sqlite3';restored=tmp/'restored.sqlite3'
                    command(app_python,env,'manage.py','backup_book',backup)
                    command(app_python,env,'manage.py','restore_book',backup,restored)
                    with closing(sqlite3.connect(restored)) as db:
                        assert db.execute('select count(*) from book_purchase where deleted_at IS NULL').fetchone()[0]==6
                        assert db.execute('select cents from book_purchase where deleted_at IS NOT NULL').fetchall()==[(1980,)]
                        assert db.execute('select count(*) from book_purchase where unit=?',('liter',)).fetchone()[0]==1
                    print('PASS mixed-unit estimate, same-scope filters, CSV and complete backup/restore',flush=True)
                with server(app_python,env):
                    page.reload()
                    assert loc('h-cat').evaluate("e=>e.selectedOptions[0].textContent")=='洗衣液'
                    expect(loc('h-unit')).to_have_value('jin');part('coverage','2 / 2');part('min-label','估算');text('min','5.00')
                    loc('h-cat').select_option(label='抽纸');expect(loc('h-unit')).to_have_value('hundred');part('coverage','1 / 4');text('min','1.00')
                    loc('h-cat').select_option(label='洗衣液');expect(loc('h-unit')).to_have_value('jin');text('min','5.00')
                    loc('h-unit').select_option('liter');expect(page.locator('#chart .point')).to_have_count(2);text('min','10.00')
                    tablet=browser.new_context(viewport={'width':768,'height':900});second=tablet.new_page();login(second)
                    second.locator('#h-cat').select_option(label='洗衣液');expect(second.locator('#min')).to_have_text('10.00')
                    tablet.close();print('PASS service restart and second signed-in device',flush=True)
                    tab('记一笔／试算')
                    loc('amount').fill('6');loc('bottles').fill('1');loc('per-bottle').fill('1')
                    loc('measure').select_option('kg');loc('e-unit').select_option('liter');loc('e-quantity').fill('1')
                    expect(loc('measure')).to_have_value('kg');expect(loc('e-unit')).to_have_value('liter')
                    paid('临时编辑单');part('selected-record','临时编辑单')
                    page.get_by_role('button',name='编辑此笔').click()
                    expect(loc('measure')).to_have_value('kg');expect(loc('e-unit')).to_have_value('liter')
                    expect(loc('e-quantity')).to_have_value('1')
                    loc('cancel-edit').click();expect(loc('editing')).to_be_hidden()
                    expect(loc('e-unit')).to_have_value('liter');tab('品类历史')
                    part('selected-record','临时编辑单')
                    page.get_by_role('button',name='删除此笔',exact=True).click()
                    page.get_by_role('button',name='确认移入回收站').click()
                    expect(page.locator('#chart .point')).to_have_count(2)
                    print('PASS edited purchase retains manually decoupled pricing and packaging units',flush=True)
                    trash_flow()
                    page.set_viewport_size({'width':1280,'height':850});expect(loc('entry')).to_be_visible();expect(loc('history')).to_be_visible()
                    loc('manage-cats').click();loc('cat-name').fill('厨房湿巾');loc('cat-template').select_option('paper')
                    page.get_by_role('button',name='添加品类',exact=True).click()
                    expect(page.get_by_role('button',name='改名：厨房湿巾')).to_be_visible()
                    page.get_by_role('button',name='改名：厨房湿巾').click();loc('rename-name').fill('厨房用湿巾')
                    page.get_by_role('button',name='保存名称').click()
                    expect(page.get_by_role('button',name='移除：厨房用湿巾')).to_be_visible()
                    page.get_by_role('button',name='移除：洗衣液',exact=True).click()
                    page.get_by_role('button',name='确认移除：洗衣液').click();part('mgr-status','已移除')
                    loc('list-archived').click();page.get_by_role('button',name='查看历史：洗衣液').click()
                    expect(loc('archive-note')).to_be_visible();expect(loc('e-panel')).to_be_hidden()
                    expect(page.locator('#chart .point')).to_have_count(2)
                    loc('manage-cats').click();page.get_by_role('button',name='彻底删除：洗衣液',exact=True).click()
                    expect(page.locator('.purge-box')).to_contain_text('2 笔实购')
                    expect(page.locator('.purge-box')).to_contain_text('回收站 1 笔，共 3 笔')
                    loc('purge-name').fill('洗衣');expect(page.get_by_role('button',name='确认彻底删除：洗衣液')).to_be_disabled()
                    loc('purge-name').fill('洗衣液');page.get_by_role('button',name='确认彻底删除：洗衣液').click()
                    part('mgr-status','已彻底删除');loc('mgr-close').click();loc('h-cat').select_option(label='抽纸')
                    loc('h-unit').select_option('hundred');text('min','1.00');expect(page.locator('#chart .point')).to_have_count(1)
                    for width in (375,768,1280):
                        page.set_viewport_size({'width':width,'height':850})
                        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),width
                    stability()
                    paged_history_and_security()
                    trash_only_category()
                    view_preferences()
                    entry_shortcuts()
                    check_category_menus()
                    page.get_by_role('button',name='退出',exact=True).click()
                    expect(page.get_by_role('button',name='登录',exact=True)).to_be_visible()
                    assert not errors,errors
                    print('PASS category management, protected purge, responsive layout and logout',flush=True)
            finally:ctx.close();browser.close()
        with server(app_python,dict(env,PRICEBOOK_PUBLIC_ORIGIN='https://price.example.invalid')):
            http=HTTPConnection('127.0.0.1',port,timeout=5)
            try:
                http.request('GET','/login/',headers={'Host':'price.example.invalid','X-Forwarded-Proto':'https'})
                r=http.getresponse();assert r.status==200,r.status;assert 'Secure' in (r.getheader('Set-Cookie') or '');r.read()
                http.request('GET','/login/',headers={'Host':'price.example.invalid'})
                r=http.getresponse();assert r.status in (301,302) and r.getheader('Location','').startswith('https://price.example.invalid/');r.read()
            finally:http.close()
            print('PASS simulated reverse-proxy HTTPS and secure cookies',flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--app-python',required=True,help='Python with application dependencies');parser.add_argument('--browser',help='Optional installed Chromium/Edge executable; otherwise Playwright Chromium')
    args=parser.parse_args();exercise(str(Path(args.app_python).resolve()),args.browser)
