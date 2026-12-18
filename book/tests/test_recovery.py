from datetime import datetime, timezone
import io
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, SimpleTestCase, TransactionTestCase, override_settings

from book import recovery
from book.models import Category, Installation, Notebook, Purchase
from book.recovery import RecoveryError
from book.service import notebook
from pricebook.portable import instance_lock


class OwnerRecovery(TransactionTestCase):
    def setUp(self):
        # Resolve once: on a CI runner the temp directory may come back as an 8.3
        # short name (RUNNER~1); recovery.run() resolves its root before printing it.
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.db = self.root / "ledger.sqlite3"
        self.enterContext(override_settings(DATA_DIR=self.root))
        self.addCleanup(connection.close)

    def store(self):
        # A file database is needed: the recovery path backs up the real ledger file.
        with closing(sqlite3.connect(self.db)) as target:
            connection.connection.backup(target)

    def run_reset(self, lines, output=None):
        return recovery.run(self.root, input=io.StringIO("\n".join(lines) + "\n"), output=output or io.StringIO())

    def backups(self):
        return sorted((self.root / "backups").glob("before-password-reset-*.sqlite3"))

    def test_reset_changes_only_owner_password_and_keeps_a_verified_backup(self):
        User = get_user_model()
        owner = User.objects.create_superuser("owner", None, "old-secret-A!")
        member = User.objects.create_user("member", None, "member-secret-B!")
        book = notebook(owner)
        category = book.categories.first()
        Purchase.objects.create(category=category, date="2026-01-02", channel="店", cents=2400, spec={}, unit="sheet", quantity="24")
        state = Installation.objects.create(pk=1, nonce="", completed_at="2026-01-01T00:00:00Z")
        owner_client = Client(); owner_client.force_login(owner)
        member_client = Client(); member_client.force_login(member)
        self.assertEqual(owner_client.get("/api/state/").status_code, 200)
        self.store()
        before = (Notebook.objects.count(), Category.objects.count(), Purchase.objects.count())
        out = io.StringIO()
        new = "N!" + "k7m2q9"
        self.assertEqual(self.run_reset([new, new], out), 0)
        owner.refresh_from_db(); member.refresh_from_db()
        self.assertTrue(owner.check_password(new))
        self.assertFalse(owner.check_password("old-secret-A!"))
        self.assertTrue(member.check_password("member-secret-B!"))
        self.assertEqual(before, (Notebook.objects.count(), Category.objects.count(), Purchase.objects.count()))
        self.assertEqual(Purchase.objects.get().cents, 2400)
        state.refresh_from_db(); self.assertEqual(state.completed_at, datetime(2026, 1, 1, tzinfo=timezone.utc)); self.assertEqual(state.nonce, "")
        self.assertEqual(owner_client.get("/api/state/").status_code, 401)
        self.assertEqual(member_client.get("/api/state/").status_code, 200)
        backups = self.backups()
        self.assertEqual(len(backups), 1)
        with closing(sqlite3.connect(backups[0])) as db:
            self.assertEqual(db.execute("pragma quick_check").fetchone(), ("ok",))
            self.assertEqual(db.execute("select count(*) from book_purchase").fetchone(), (1,))
            from django.contrib.auth.hashers import check_password
            old_hash = db.execute("select password from auth_user where username=?", ["owner"]).fetchone()[0]
            self.assertTrue(check_password("old-secret-A!", old_hash))
            self.assertFalse(check_password(new, old_hash))
        text = out.getvalue()
        self.assertIn("已重置管理员账号 owner 的密码", text)
        self.assertIn("所有设备需重新登录", text)
        self.assertIn(str(backups[0]), text)
        self.assertNotIn(new, text)

    def test_weak_empty_or_mismatched_passwords_are_rejected_until_a_valid_pair(self):
        owner = get_user_model().objects.create_superuser("owner", None, "old-secret-A!")
        self.store()
        out = io.StringIO()
        good = "R!" + "v8t3w1"
        lines = ["", "", "password", "password", "12345678", "12345678", "owner1234", "owner1234", "Ab!xyz", "Ab!xzz", good, good]
        self.assertEqual(self.run_reset(lines, out), 0)
        owner.refresh_from_db(); self.assertTrue(owner.check_password(good))
        text = out.getvalue()
        self.assertIn("密码不能为空", text)
        self.assertIn("两次输入不一致", text)
        self.assertIn("这个密码太常见了。", text)
        self.assertIn("密码只包含数字。", text)
        self.assertIn("太相似", text)
        self.assertEqual(len(self.backups()), 1)
        self.assertNotIn(good, text)

    def test_short_password_is_accepted_like_the_rest_of_the_product(self):
        owner = get_user_model().objects.create_superuser("owner", None, "old-secret-A!")
        self.store()
        short = "Q!" + "x1"
        self.assertEqual(len(short), 4)
        self.assertEqual(self.run_reset([short, short]), 0)
        owner.refresh_from_db(); self.assertTrue(owner.check_password(short))

    def test_truncated_input_aborts_without_changing_anything(self):
        owner = get_user_model().objects.create_superuser("owner", None, "old-secret-A!")
        self.store()
        for lines in ([], ["only-one"]):
            with self.assertRaises(RecoveryError) as error:
                recovery.run(self.root, input=io.StringIO("\n".join(lines) + ("\n" if lines else "")), output=io.StringIO())
            self.assertIn("密码未修改", str(error.exception))
        owner.refresh_from_db(); self.assertTrue(owner.check_password("old-secret-A!"))
        self.assertFalse((self.root / "backups").exists())

    def test_no_enabled_owner_is_refused(self):
        User = get_user_model()
        self.store()
        with self.assertRaises(RecoveryError) as error:
            self.run_reset([])
        self.assertIn("尚未创建管理员", str(error.exception))
        member = User.objects.create_user("member", None, "member-secret-B!")
        User.objects.create_user("disabled", None, "disabled-secret-C!", is_superuser=True, is_active=False)
        self.store()
        with self.assertRaises(RecoveryError) as error:
            self.run_reset([])
        self.assertIn("没有已启用的管理员", str(error.exception))
        member.refresh_from_db(); self.assertTrue(member.check_password("member-secret-B!"))
        self.assertFalse((self.root / "backups").exists())

    def test_multiple_owners_must_choose_one_by_name(self):
        User = get_user_model()
        first = User.objects.create_superuser("first", None, "first-secret-A!")
        second = User.objects.create_superuser("second", None, "second-secret-B!")
        self.store()
        out = io.StringIO()
        new = "S!" + "b6n4m2"
        self.assertEqual(self.run_reset(["nobody", "second", new, new], out), 0)
        first.refresh_from_db(); second.refresh_from_db()
        self.assertTrue(first.check_password("first-secret-A!"))
        self.assertTrue(second.check_password(new))
        text = out.getvalue()
        self.assertIn("first、second", text)
        self.assertIn("没有这个已启用的管理员账号", text)

    def test_blank_selection_cancels(self):
        User = get_user_model()
        User.objects.create_superuser("first", None, "first-secret-A!")
        User.objects.create_superuser("second", None, "second-secret-B!")
        self.store()
        with self.assertRaises(RecoveryError) as error:
            self.run_reset([""])
        self.assertIn("已取消", str(error.exception))
        self.assertFalse((self.root / "backups").exists())

    def test_running_instance_lock_refuses_without_touching_the_ledger(self):
        owner = get_user_model().objects.create_superuser("owner", None, "old-secret-A!")
        self.store()
        with instance_lock(self.root):
            with self.assertRaises(RecoveryError) as error:
                self.run_reset([])
        self.assertIn("请先退出", str(error.exception))
        owner.refresh_from_db(); self.assertTrue(owner.check_password("old-secret-A!"))
        self.assertFalse((self.root / "backups").exists())

    def test_missing_ledger_is_refused(self):
        get_user_model().objects.create_superuser("owner", None, "old-secret-A!")
        with self.assertRaises(RecoveryError) as error:
            self.run_reset([])
        self.assertIn("ledger.sqlite3", str(error.exception))
        with self.assertRaises(RecoveryError):
            recovery.run(self.root / "missing", input=io.StringIO(""), output=io.StringIO())

    def test_database_from_a_newer_program_is_refused(self):
        get_user_model().objects.create_superuser("owner", None, "old-secret-A!")
        self.store()
        for app, name in (("book", "0005_future"), ("auth", "0099_future"), ("sessions", "0099_future")):
            with self.subTest(app=app):
                with connection.cursor() as cursor:
                    cursor.execute("insert into django_migrations(app, name, applied) values (%s, %s, %s)", [app, name, "2026-01-01"])
                try:
                    with self.assertRaises(RecoveryError) as error:
                        self.run_reset([])
                finally:
                    with connection.cursor() as cursor:
                        cursor.execute("delete from django_migrations where app=%s and name=%s", [app, name])
                self.assertIn("来自更新的程序", str(error.exception))
                self.assertFalse((self.root / "backups").exists())


class HiddenConsoleInput(SimpleTestCase):
    class FakeKeys:
        def __init__(self, keys):
            self.keys = list(keys)
        def getwch(self):
            return self.keys.pop(0)

    def test_console_reader_handles_backspace_arrow_keys_and_enter_without_echo(self):
        import sys
        import types
        fake = types.ModuleType("msvcrt")
        fake.getwch = self.FakeKeys(["a", "b", "\x08", "c", "\xe0", "H", "d", "\r"]).getwch
        output = io.StringIO()
        with patch.dict(sys.modules, {"msvcrt": fake}):
            line = recovery._console_line()
        self.assertEqual(line, "acd")
        self.assertEqual(output.getvalue(), "")
        self.assertEqual(fake.getwch.__self__.keys, [])

    def test_console_reader_aborts_on_ctrl_c(self):
        import sys
        import types
        fake = types.ModuleType("msvcrt")
        fake.getwch = self.FakeKeys(["a", "\x03"]).getwch
        with patch.dict(sys.modules, {"msvcrt": fake}):
            with self.assertRaises(KeyboardInterrupt):
                recovery._console_line()

    def test_terminal_source_uses_hidden_reader_and_never_echoes_the_password(self):
        class Terminal(io.StringIO):
            def isatty(self):
                return True
        source = Terminal("unused")
        output = io.StringIO()
        import types
        fake = types.SimpleNamespace(getwch=self.FakeKeys(["s", "e", "c", "r", "e", "t", "\r"]).getwch)
        import sys
        with patch.dict(sys.modules, {"msvcrt": fake}):
            value = recovery._read_secret("请输入新密码（输入时不显示）：", source, output)
        self.assertEqual(value, "secret")
        self.assertEqual(output.getvalue(), "请输入新密码（输入时不显示）：\n")
        self.assertNotIn("secret", output.getvalue())

    def test_terminal_keyboard_failure_is_a_chinese_recovery_error(self):
        class Terminal(io.StringIO):
            def isatty(self):
                return True
        output = io.StringIO()
        with patch.object(recovery, "_console_line", side_effect=OSError("no console")):
            with self.assertRaises(RecoveryError) as error:
                recovery._read_secret("请输入新密码（输入时不显示）：", Terminal(""), output)
        self.assertIn("无法读取本机终端的键盘输入", str(error.exception))
        self.assertEqual(output.getvalue(), "请输入新密码（输入时不显示）：")

    def test_non_windows_terminal_without_msvcrt_is_a_chinese_recovery_error_not_a_traceback(self):
        # On Linux/macOS "import msvcrt" raises ModuleNotFoundError (an ImportError,
        # not an OSError). A real terminal there must get the friendly message.
        import sys
        class Terminal(io.StringIO):
            def isatty(self):
                return True
        output = io.StringIO()
        with patch.dict(sys.modules, {"msvcrt": None}):
            with self.assertRaises(RecoveryError) as error:
                recovery._read_secret("请输入新密码（输入时不显示）：", Terminal(""), output)
        self.assertIn("无法读取本机终端的键盘输入", str(error.exception))
        self.assertEqual(output.getvalue(), "请输入新密码（输入时不显示）：")
        self.assertNotIsInstance(error.exception, ImportError)


class ManagementCommand(SimpleTestCase):
    def test_command_is_registered_and_missing_data_dir_is_a_clear_error(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError
        with tempfile.TemporaryDirectory() as missing, override_settings(DATA_DIR=Path(missing) / "absent"):
            with self.assertRaises(CommandError) as error:
                call_command("reset_owner_password", stdout=io.StringIO())
            self.assertIn("未找到数据目录", str(error.exception))


class PortableResetEntry(SimpleTestCase):
    def entry(self):
        return Path(__file__).resolve().parents[2] / "portable_entry.py"

    def test_reset_flag_calls_recovery_without_starting_the_server(self):
        program = """
import runpy, sys
from unittest.mock import patch
entry = sys.argv[1]
sys.argv = [entry, *sys.argv[2:]]
calls = []
def reset(home):
    calls.append(home)
    print("已重置管理员账号 owner 的密码。")
    return 0
def main(_):
    raise AssertionError("server entry must not run")
with patch("pricebook.portable.reset_owner_password", reset), patch("pricebook.portable.main", main):
    try:
        runpy.run_path(entry, run_name="__main__")
    except SystemExit as stop:
        print("EXIT", stop.code)
    print("CALLS", len(calls), calls[0].name)
"""
        code, out, err = self.subprocess(program, "--reset-owner-password")
        self.assertEqual(code, 0, err)
        self.assertIn("已重置管理员账号 owner 的密码。", out)
        self.assertIn("EXIT 0", out)
        self.assertIn("CALLS 1", out)
        self.assertNotIn("server entry must not run", out + err)

    def test_reset_failure_is_reported_in_chinese_with_a_nonzero_exit(self):
        program = """
import runpy, sys
from unittest.mock import patch
entry = sys.argv[1]
sys.argv = [entry, *sys.argv[2:]]
def reset(home):
    raise ValueError("请先退出正在运行的买价簿程序或后台服务")
with patch("pricebook.portable.reset_owner_password", reset):
    runpy.run_path(entry, run_name="__main__")
"""
        code, out, err = self.subprocess(program, "--reset-owner-password")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertEqual(err.strip(), "买价簿未能重置管理员密码：请先退出正在运行的买价簿程序或后台服务")

    def test_keyboard_interrupt_cancels_without_changing_the_password(self):
        program = """
import runpy, sys
from unittest.mock import patch
entry = sys.argv[1]
sys.argv = [entry, *sys.argv[2:]]
def reset(home):
    raise KeyboardInterrupt
with patch("pricebook.portable.reset_owner_password", reset):
    runpy.run_path(entry, run_name="__main__")
"""
        code, out, err = self.subprocess(program, "--reset-owner-password")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertEqual(err.strip(), "已取消，密码未修改。")

    def test_no_arguments_starts_the_normal_entry(self):
        program = """
import runpy, sys
from unittest.mock import patch
entry = sys.argv[1]
sys.argv = [entry, *sys.argv[2:]]
def main(home):
    print("NORMAL ENTRY", sys.argv[1:])
with patch("pricebook.portable.main", main):
    runpy.run_path(entry, run_name="__main__")
"""
        code, out, err = self.subprocess(program)
        self.assertEqual(code, 0, err)
        self.assertIn("NORMAL ENTRY []", out)

    def test_unknown_or_extra_flags_fail_instead_of_starting_the_server(self):
        program = """
import runpy, sys
from unittest.mock import patch
entry = sys.argv[1]
sys.argv = [entry, *sys.argv[2:]]
def main(home):
    raise AssertionError("server must not start for a bad command line")
def reset(home):
    raise AssertionError("recovery must not run for a bad command line")
with patch("pricebook.portable.main", main), patch("pricebook.portable.reset_owner_password", reset):
    runpy.run_path(entry, run_name="__main__")
"""
        for args in (["--reset-owner-passwrod"], ["--reset-owner-password", "extra"], ["--version", "extra"], ["help"], ["--reset-owner-password=1"]):
            with self.subTest(args=args):
                code, out, err = self.subprocess(program, *args)
                self.assertEqual(code, 1, err)
                self.assertEqual(out, "")
                self.assertIn("未知或多余的命令行参数。", err)
                self.assertIn("只支持单独使用 --version 或 --reset-owner-password", err)
                self.assertIn("PriceBook.exe --reset-owner-password", err)
                self.assertNotIn("Traceback", err)

    def subprocess(self, program, *args):
        import subprocess, sys
        result = subprocess.run([sys.executable, "-B", "-c", program, str(self.entry()), *args],
                                cwd=self.entry().parent, capture_output=True, timeout=30,
                                env={**os.environ, "PYTHONUTF8": "0", "PYTHONIOENCODING": "cp1252:strict"})
        # The entry switches redirected output to UTF-8; decode explicitly.
        return result.returncode, result.stdout.decode("utf-8"), result.stderr.decode("utf-8")
