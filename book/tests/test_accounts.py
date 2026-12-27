import secrets
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, RequestFactory, TestCase

from book.accounts import login_keys
from book.service import notebook


class AccountSafety(TestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.phrase = secrets.token_urlsafe(20)
        cls.admin = users.create_superuser("owner", None, cls.phrase)
        cls.member = users.create_user("reader", None, cls.phrase)
        cls.other = users.create_user("other")
        cls.url = f"/accounts/{cls.member.pk}/"

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.force_login(self.admin)
        self.peer = Client()
        self.peer.force_login(self.member)

    def act(self, action, **extra):
        return self.client.post(self.url, dict(action=action, current_password=self.phrase, **extra))

    def test_disable_and_reactivate_keeps_ledger_but_not_old_sessions(self):
        book = notebook(self.member)
        self.assertContains(self.client.get("/accounts/"), "最近登录")
        self.assertContains(self.client.get(self.url), "管理员本人密码")
        self.assertEqual(self.act("disable").status_code, 302)
        self.member.refresh_from_db()
        self.assertFalse(self.member.is_active)
        self.assertEqual(self.act("disable").status_code, 409)
        self.assertEqual(self.act("enable").status_code, 302)
        self.assertEqual(self.peer.get("/api/state/").status_code, 401)
        self.member.refresh_from_db()
        self.assertTrue(self.member.is_active)
        self.assertEqual(notebook(self.member).pk, book.pk)
        self.assertEqual(self.client.get("/api/state/").status_code, 200)

    def test_management_requires_correct_role_reauthentication_and_csrf(self):
        self.assertEqual(self.peer.get(self.url).status_code, 403)
        self.assertEqual(self.peer.post(self.url, {"action":"disable"}).status_code, 403)
        self.assertEqual(self.client.get(f"/accounts/{self.admin.pk}/").status_code, 404)
        self.assertEqual(self.peer.post("/account/", {"action":"disable"}).status_code, 409)
        self.assertEqual(self.client.post(self.url,{"action":"disable"}).status_code, 400)
        guarded = Client(enforce_csrf_checks=True)
        guarded.force_login(self.admin)
        self.assertEqual(guarded.post(self.url, {"action":"disable", "current_password":self.phrase}).status_code, 403)
        self.member.refresh_from_db()
        self.assertTrue(self.member.is_active)

    def test_backup_requires_owner_reauthentication_and_csrf(self):
        url = "/accounts/backups/"
        payload = {"action": "create", "current_password": self.phrase}
        self.assertEqual(Client().get(url).status_code, 302)
        self.assertEqual(self.peer.get(url).status_code, 403)
        self.assertEqual(self.peer.post(url, payload).status_code, 403)
        guarded = Client(enforce_csrf_checks=True)
        guarded.force_login(self.admin)
        self.assertEqual(guarded.post(url, payload).status_code, 403)
        self.assertEqual(self.client.post(url, {"action": "restore"}).status_code, 400)
        with patch("book.accounts.backup.manual_snapshot") as make:
            self.assertEqual(self.client.post(url, {"action": "create"}).status_code, 400)
            cache.set(f"account:verify:{self.admin.pk}", 8, 300)
            self.assertEqual(self.client.post(url, payload).status_code, 429)
            make.assert_not_called()

    def test_backup_failure_does_not_expose_paths_or_enable_overwrite(self):
        url = "/accounts/backups/"
        payload = {"action": "create", "current_password": self.phrase, "target": "user-path"}
        with patch("book.accounts.backup.manual_snapshot", side_effect=OSError("private-path")) as make:
            response = self.client.post(url, payload)
            self.assertNotContains(response, "private-path", status_code=503)
            self.assertNotContains(response, self.phrase, status_code=503)
            self.assertNotIn("user-path", make.call_args.args)
        with patch("book.accounts.backup.manual_snapshot") as make:
            self.assertEqual(self.client.post(url, payload).status_code, 302)
            self.assertEqual(self.client.post(url, payload).status_code, 429)
            make.assert_called_once()

    def test_child_reset_preserves_password_policy_and_revokes_sessions(self):
        for one, two in (("", ""), ("password", "password"), ("123", "123"), ("Az!", "Bz!")):
            self.assertEqual(self.act("password", new_password1=one, new_password2=two).status_code, 400)
        new = "Y!"+secrets.token_hex(1)
        self.assertEqual(self.act("password", new_password1=new, new_password2=new).status_code, 302)
        self.member.refresh_from_db()
        self.assertTrue(self.member.check_password(new))
        self.assertEqual(self.peer.get("/api/state/").status_code, 401)

    def test_change_own_password_or_sign_out_preserves_only_current_device(self):
        other = Client(); other.force_login(self.other)
        for action in ("signout", "password"):
            sibling = Client(); sibling.force_login(self.member)
            new = secrets.token_urlsafe(15)
            result = self.peer.post("/account/", dict(action=action, current_password=self.phrase,
                                                    new_password1=new, new_password2=new))
            self.assertEqual(result.status_code, 302)
            self.assertContains(self.peer.get("/account/"), "我的账户")
            self.assertEqual(sibling.get("/api/state/").status_code, 401)
            self.assertEqual(other.get("/api/state/").status_code, 200)
        self.member.refresh_from_db()
        self.assertTrue(self.member.check_password(new))

    def test_login_preferences_require_success_and_use_the_normal_session(self):
        browser = Client(HTTP_ACCEPT="application/json")
        form = {"username": " reader ", "password": self.phrase, "next": "/account/"}
        denied = browser.post("/login/", dict(form, password=""))
        self.assertEqual(denied.status_code, 400)
        self.assertEqual(denied.json(), {"ok": False})
        self.assertEqual(browser.get("/api/state/").status_code, 401)
        success = browser.post("/login/", form)
        self.assertEqual(success.json(), {"username": "reader", "next": "/account/"})
        self.assertIn("no-store", success["Cache-Control"])
        self.assertContains(browser.get("/"), "1 次登录失败")
        browser.post("/logout/")
        self.assertEqual(browser.get("/api/state/").status_code, 401)
        redirected = browser.post("/login/", dict(form, next="https://example.invalid/"))
        self.assertEqual(redirected.json()["next"], "/")

    def test_login_preferences_keep_csrf_and_throttling(self):
        form = {"username": "reader", "password": self.phrase}
        guarded = Client(enforce_csrf_checks=True, HTTP_ACCEPT="application/json")
        self.assertEqual(guarded.post("/login/", form).status_code, 403)
        account = login_keys(RequestFactory().post("/login/", form))[1]
        cache.set(account, 20, 300)
        limited = Client(HTTP_ACCEPT="application/json").post("/login/", form)
        self.assertEqual(limited.status_code, 429)
        self.assertEqual(limited["Retry-After"], "300")

    def test_normalized_login_failure_notice_and_limits(self):
        req = RequestFactory().post("/login/", {"username":"reader"})
        source, account, notice = login_keys(req)
        form = {"username":"reader", "password":self.phrase}
        ui = Client()
        for key, limit in ((source, 8), (account, 20)):
            cache.set(key, limit, 300)
            self.assertEqual(ui.post("/login/", dict(form, username=" reader ")).status_code, 429)
            cache.delete(key)
        ui.post("/login/", dict(form, password=""))
        self.assertEqual(cache.get(notice), 1)
        self.assertEqual(ui.post("/login/", form).status_code, 302)
        self.assertContains(ui.get("/"), "1 次登录失败")
        self.assertIsNone(cache.get(notice))
