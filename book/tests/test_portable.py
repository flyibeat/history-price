import os
import secrets
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, SimpleTestCase, TestCase, override_settings

from book import onboarding
from book.models import Installation
from pricebook.paths import data_dir
from pricebook.portable import PortableConfig, config_for


class PortableFiles(SimpleTestCase):
    def test_redirected_entry_outputs_utf8_even_with_a_western_code_page(self):
        # Exercise both pipes without touching an instance or claiming a port.
        entry = Path(__file__).resolve().parents[2] / 'portable_entry.py'
        program = """
import runpy, sys
from unittest.mock import patch
entry = sys.argv[1]
sys.argv = [entry]
def start(_):
    print('数据目录')
    raise ValueError('模拟错误')
with patch('pricebook.portable.main', start):
    runpy.run_path(entry, run_name='__main__')
"""
        result = subprocess.run([sys.executable, '-B', '-c', program, str(entry)],
                                cwd=entry.parent, capture_output=True, timeout=20,
                                env={**os.environ, 'PYTHONUTF8': '0', 'PYTHONIOENCODING': 'cp1252:strict'})
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.decode('utf-8').strip(), '数据目录')
        self.assertEqual(result.stderr.decode('utf-8').strip(), '买价簿未能继续运行：模拟错误')

    def test_frozen_data_belongs_to_exe_not_cwd_or_env(self):
        with TemporaryDirectory() as d:
            exe=Path(d)/'中文 目录'/'PriceBook.exe';exe.parent.mkdir()
            with patch.object(sys,'frozen',True,create=True), patch.object(sys,'executable',str(exe)), patch.dict(os.environ,{'PRICEBOOK_DATA_DIR':d}):
                self.assertEqual(data_dir(),exe.parent.resolve()/'data')

    def test_config_is_created_once_and_invalid_input_never_replaced(self):
        with TemporaryDirectory() as d:
            folder=Path(d);self.assertEqual(config_for(folder),PortableConfig(8765, ''))
            f=folder/'config.toml';f.write_text('port = 9000\npublic_origin = ""\n',encoding='utf-8-sig');self.assertEqual(config_for(folder),PortableConfig(9000, ''))
            for bad in ('port = true','port = 0','port = 70000','port = "x"','public_origin = "http://wrong.example"','unsupported = 1','[not toml'):
                with self.subTest(bad=bad):
                    f.write_text(bad,encoding='utf-8')
                    with self.assertRaises(ValueError):config_for(folder)
                    self.assertEqual(f.read_text(encoding='utf-8'),bad)


    def test_generated_proxy_examples_are_disabled_and_individually_usable(self):
        samples = {'127.0.0.1': '127.0.0.1/32', '192.0.2.20': '192.0.2.20/32',
                   '192.0.2.21': '192.0.2.21/32', '198.51.100.0/24': '198.51.100.0/24',
                   '2001:db8:10::/64': '2001:db8:10::/64'}
        with TemporaryDirectory() as d:
            root = Path(d); file = root / 'config.toml'
            self.assertEqual(config_for(root), PortableConfig(8765, ''))
            template = file.read_bytes().decode('utf-8')
            selections = [(), *((item,) for item in samples), tuple(samples)]
            for addresses in selections:
                with self.subTest(addresses=addresses):
                    chosen = template
                    for address in addresses:
                        marker = f'# "{address}",'
                        self.assertEqual(sum(line.lstrip().startswith(marker) for line in chosen.splitlines()), 1)
                        chosen = chosen.replace(marker, f'"{address}",', 1)
                    file.write_bytes(chosen.encode('utf-8'))
                    parsed = config_for(root)
                    self.assertEqual(tuple(map(str, parsed.trusted_proxies)), tuple(samples[a] for a in addresses))
                    self.assertEqual(file.read_bytes(), chosen.encode('utf-8'))

    def test_mixed_access_config_supports_peers_and_keeps_old_files(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            file = root / 'config.toml'
            for text in ('port = 9010\n', 'port = 9010\npublic_origin = "https://prices.example.invalid:8443"\n'):
                file.write_text(text, encoding='utf-8')
                previous = file.read_bytes()
                config = config_for(root)
                self.assertEqual((config.port, config.listen_host, config.trusted_proxies), (9010, '127.0.0.1', ()))
                self.assertEqual(config.public_origin, 'https://prices.example.invalid:8443' if 'https://' in text else '')
                self.assertEqual(file.read_bytes(), previous)
            text = 'listen_host="192.0.2.10"\ntrusted_proxies=["192.0.2.9", "192.0.2.9/32", "2001:db8:10::/64"]'
            file.write_text(text, encoding='utf-8')
            config = config_for(root)
            self.assertEqual(config.listen_host, '192.0.2.10')
            self.assertEqual(tuple(map(str, config.trusted_proxies)), ('192.0.2.9/32', '2001:db8:10::/64'))

    def test_invalid_network_config_fails_without_rewriting(self):
        with TemporaryDirectory() as d:
            root = Path(d); file = root / 'config.toml'
            for text in ('listen_host="not-an-ip"', 'listen_host="::"', 'listen_host="0.0.0.0"', 'listen_host=false',
                         'trusted_proxies="127.0.0.1"', 'trusted_proxies=[42]', 'trusted_proxies=["*"]',
                         'trusted_proxies=["192.0.2.9/24"]', 'trusted_proxies=["::/0"]',
                         'public_origin="https://old.example.invalid"\ntrusted_proxies=["127.0.0.1"]',
                         'public_origin="https://old.example.invalid"\nlisten_host="192.0.2.20"'):
                with self.subTest(text=text):
                    file.write_bytes(text.encode('utf-8'))
                    with self.assertRaises(ValueError): config_for(root)
                    self.assertEqual(file.read_bytes(), text.encode('utf-8'))

    def test_listener_preserves_loopback_and_formats_ipv6(self):
        from serve import listener_endpoints
        self.assertEqual(listener_endpoints('127.0.0.1', 8765), ['127.0.0.1:8765'])
        self.assertEqual(listener_endpoints('192.0.2.7', 8765), ['127.0.0.1:8765', '192.0.2.7:8765'])
        self.assertEqual(listener_endpoints('2001:db8::7', 8765), ['127.0.0.1:8765', '[2001:db8::7]:8765'])


class InstallationAccounts(TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(override_settings(WEB_SETUP=True,DATA_DIR=self.root))
        self.code=self.root/onboarding.CODE_FILE
        self.phrase=secrets.token_urlsafe(24)

    def body(self,name,code=None):
        return {'username':name,'password1':self.phrase,'password2':self.phrase,'setup_code':code or ''}

    def test_setup_requires_explicit_local_provision_and_local_proof(self):
        self.assertRedirects(self.client.get('/setup/'),'/login/',fetch_redirect_response=False)
        self.assertTrue(onboarding.provision());pin=self.code.read_text().strip()
        self.assertRedirects(self.client.get('/login/'),'/setup/',fetch_redirect_response=False)
        page=self.client.get('/setup/');self.assertContains(page,'创建首个管理员');self.assertNotIn(pin,page.content.decode())
        failure=self.client.post('/setup/',self.body('owner', '不正确的设置码'))
        self.assertContains(failure,'设置码不正确');self.assertEqual(get_user_model().objects.count(),0)
        self.assertEqual(self.client.get('/register/').status_code,404)

    def test_claim_is_single_use_and_survives_deleting_all_users(self):
        onboarding.provision();pin=self.code.read_text().strip()
        with self.captureOnCommitCallbacks(execute=True):
            got=self.client.post('/setup/',self.body('owner',pin))
        self.assertRedirects(got,'/login/?initialized=1',fetch_redirect_response=False)
        u=get_user_model().objects.get();self.assertTrue(u.is_superuser and u.is_staff and u.check_password(self.phrase));self.assertFalse(self.code.exists())
        self.assertEqual(self.client.post('/setup/',self.body('second',pin)).status_code,404)
        u.delete();self.assertFalse(onboarding.provision());self.assertFalse(onboarding.pending());self.assertFalse(self.code.exists());self.assertIsNotNone(Installation.objects.get(pk=1).completed_at)

    def test_restart_preserves_pending_code_and_existing_accounts_close_setup(self):
        onboarding.provision();pin=self.code.read_bytes();onboarding.provision();self.assertEqual(self.code.read_bytes(),pin)
        self.code.unlink();onboarding.provision();self.assertEqual(self.code.read_bytes(),pin)
        get_user_model().objects.create_user('pre-existing')
        with self.captureOnCommitCallbacks(execute=True):self.assertFalse(onboarding.provision())
        self.assertFalse(self.code.exists());self.assertFalse(onboarding.pending())

    def test_first_form_respects_password_validation_and_csrf(self):
        onboarding.provision();pin=self.code.read_text().strip();protected=Client(enforce_csrf_checks=True);protected.get('/setup/')
        self.assertEqual(protected.post('/setup/',self.body('owner',pin)).status_code,403)
        data=self.body('owner',pin);data['password2']=secrets.token_urlsafe(18)
        self.assertEqual(protected.post('/setup/',data,HTTP_X_CSRFTOKEN=protected.cookies['csrftoken'].value).status_code,200)
        self.assertEqual(get_user_model().objects.count(),0)

    def test_only_admin_creates_ordinary_accounts(self):
        U=get_user_model();admin=U.objects.create_user('owner',is_superuser=True,is_staff=True);self.assertEqual(self.client.get('/accounts/').status_code,302)
        self.client.force_login(admin);self.assertContains(self.client.get('/'),'账户管理')
        data=self.body('member');data.update(is_superuser='1',is_staff='1');r=self.client.post('/accounts/',data);self.assertEqual(r.status_code,302)
        member=U.objects.get(username='member');self.assertTrue(member.check_password(self.phrase));self.assertFalse(member.is_superuser or member.is_staff)
        self.client.force_login(member);self.assertNotContains(self.client.get('/'),'账户管理');self.assertEqual(self.client.get('/accounts/').status_code,403);self.assertEqual(self.client.post('/accounts/',self.body('other')).status_code,403);self.assertFalse(U.objects.filter(username='other').exists())

    def test_short_passwords_are_accepted_for_owner_and_child(self):
        from django.contrib.auth.password_validation import get_default_password_validators
        actual={type(v).__name__ for v in get_default_password_validators()}
        self.assertNotIn('MinimumLengthValidator',actual)
        self.assertTrue({'CommonPasswordValidator','UserAttributeSimilarityValidator','NumericPasswordValidator'}<=actual)
        onboarding.provision();pin=self.code.read_text().strip()
        self.assertNotContains(self.client.get('/setup/'),'至少 12 个字符')
        first='A!'+secrets.token_hex(2);child='M?'+secrets.token_hex(1)
        self.assertEqual((len(first),len(child)),(6,4))
        with self.captureOnCommitCallbacks(execute=True):
            r=self.client.post('/setup/',{'username':'owner','setup_code':pin,'password1':first,'password2':first})
        self.assertEqual(r.status_code,302);owner=get_user_model().objects.get(username='owner');self.assertTrue(owner.check_password(first))
        self.client.force_login(owner);self.assertNotContains(self.client.get('/accounts/'),'至少 12 个字符')
        r=self.client.post('/accounts/',{'username':'member','password1':child,'password2':child})
        self.assertEqual(r.status_code,302);member=get_user_model().objects.get(username='member');self.assertTrue(member.check_password(child));self.assertFalse(member.is_superuser)

    def test_empty_common_numeric_and_mismatched_inputs_still_fail(self):
        admin=get_user_model().objects.create_user('owner',is_superuser=True,is_staff=True);self.client.force_login(admin)
        for left,right in [('', ''), ('7'*6,'7'*6), ('password','password'), ('A!xy','B!xz')]:
            with self.subTest(case=(bool(left),left==right)):
                res=self.client.post('/accounts/',{'username':'unused-member','password1':left,'password2':right})
                self.assertEqual(res.status_code,200);self.assertTrue(res.context['form'].errors)
        self.assertFalse(get_user_model().objects.filter(username='unused-member').exists())
