"""Local administrator password recovery. Console only; never exposed over HTTP.

Django is imported lazily: the portable entry calls this module after configuring
the instance data directory and running django.setup().
"""
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
import logging
import sqlite3
import sys
import uuid
from pathlib import Path

logger = logging.getLogger("pricebook")


class RecoveryError(Exception):
    """A failure whose text is safe to show to the person at this computer."""


def _say(output, text):
    output.write(text + "\n")
    output.flush()


def _console_line():
    """Read one line from a real Windows console without echoing it."""
    import msvcrt
    chars = []
    while True:
        ch = msvcrt.getwch()
        if ch in ("\r", "\n"):
            break
        if ch == "\x03":
            raise KeyboardInterrupt
        if ch == "\x08":
            if chars:
                chars.pop()
            continue
        if ch in ("\x00", "\xe0"):
            msvcrt.getwch()  # second code unit of an arrow or function key
            continue
        chars.append(ch)
    return "".join(chars)


def _read_secret(prompt, source, output):
    output.write(prompt)
    output.flush()
    if getattr(source, "isatty", lambda: False)():
        try:
            line = _console_line()
        except (OSError, ImportError):
            # msvcrt is Windows-only: a POSIX terminal raises ModuleNotFoundError here.
            raise RecoveryError("无法读取本机终端的键盘输入，密码未修改。请在 Windows 终端、命令提示符或 PowerShell 中直接运行。") from None
        output.write("\n")
        output.flush()
        return line
    line = source.readline()
    if line == "":
        raise EOFError
    return line.rstrip("\r\n")


@contextmanager
def _locked(root):
    from pricebook.portable import instance_lock
    with ExitStack() as stack:
        try:
            stack.enter_context(instance_lock(root))
        except RuntimeError as error:
            raise RecoveryError("无法独占数据目录：请先退出正在运行的买价簿程序或后台服务，并确认数据目录可写。") from error
        yield


def _choose_owner(owners, source, output):
    if len(owners) == 1:
        return owners[0]
    _say(output, "此实例有多个已启用的管理员：" + "、".join(u.username for u in owners))
    while True:
        try:
            name = _read_secret("请输入要重置密码的管理员账号（直接回车取消）：", source, output).strip()
        except EOFError:
            raise RecoveryError("没有读到管理员账号，密码未修改。") from None
        if not name:
            raise RecoveryError("已取消，密码未修改。")
        for owner in owners:
            if owner.username == name:
                return owner
        _say(output, "没有这个已启用的管理员账号，请重新输入；直接回车取消。")


def _new_password(owner, source, output):
    from django.contrib.auth.password_validation import validate_password
    from django.core.exceptions import ValidationError
    while True:
        try:
            first = _read_secret("请输入新密码（输入时不显示）：", source, output)
            second = _read_secret("请再次输入新密码：", source, output)
        except EOFError:
            raise RecoveryError("没有读到完整的新密码，密码未修改。") from None
        except UnicodeError:
            raise RecoveryError("无法按文本读取新密码；请直接在本机终端中输入。") from None
        if not first:
            _say(output, "密码不能为空，请重新输入。")
            continue
        if first != second:
            _say(output, "两次输入不一致，请重新输入。")
            continue
        try:
            validate_password(first, owner)
        except ValidationError as error:
            for message in error.messages:
                _say(output, "密码不符合要求：" + message)
            _say(output, "请重新输入。")
            continue
        return first


def _reset(root, source, output):
    from django.contrib.auth import get_user_model
    from django.db import connection, transaction
    from django.db.migrations.executor import MigrationExecutor

    from .accounts import revoke_sessions
    from .backup import snapshot

    db = root / "ledger.sqlite3"
    if not db.is_file() or db.stat().st_size == 0:
        raise RecoveryError("未找到已初始化的账本 ledger.sqlite3。请先正常启动买价簿并创建管理员。")
    if not connection.is_in_memory_db() and Path(connection.settings_dict["NAME"]).resolve() != db.resolve():
        raise RecoveryError("当前连接的数据库不是此数据目录中的 ledger.sqlite3，已停止。")
    executor = MigrationExecutor(connection)
    # Any applied migration this program does not know means a newer program wrote
    # here (book, auth, sessions or contenttypes alike); refuse instead of downgrading.
    unknown = [m for m in executor.loader.applied_migrations
               if m not in executor.loader.disk_migrations]
    if unknown:
        raise RecoveryError("此数据库来自更新的程序，拒绝使用旧版本写入。")
    if executor.migration_plan(executor.loader.graph.leaf_nodes()):
        raise RecoveryError("数据库有待应用的升级。请先正常启动一次新版买价簿完成升级（会自动备份），退出后再重置密码。")

    User = get_user_model()
    owners = list(User.objects.filter(is_superuser=True, is_active=True).order_by("username"))
    if not owners:
        if User.objects.exists():
            raise RecoveryError("此实例没有已启用的管理员账号，无法通过此入口重置。")
        raise RecoveryError("此实例尚未创建管理员。请先正常启动买价簿，在网页完成首次设置。")
    _say(output, "买价簿管理员密码重置")
    _say(output, "数据目录：" + str(root))
    owner = _choose_owner(owners, source, output)
    _say(output, "管理员账号：" + owner.username)
    chosen = _new_password(owner, source, output)

    copies = root / "backups"
    try:
        copies.mkdir(exist_ok=True)
    except OSError as error:
        raise RecoveryError("无法创建备份目录：" + str(error) + " 密码未修改。") from error
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = copies / ("before-password-reset-" + stamp + "-" + uuid.uuid4().hex[:8] + ".sqlite3")
    try:
        backup = snapshot(db, target)
    except (ValueError, OSError, sqlite3.Error) as error:
        raise RecoveryError("修改前的数据库备份未能完成：" + str(error) + " 密码未修改。") from error

    try:
        with transaction.atomic():
            # SQLite has no row locks: select_for_update() emits nothing here. Exclusivity
            # comes from _locked()'s instance lock, and atomic() begins an IMMEDIATE transaction.
            locked = User.objects.select_for_update().get(pk=owner.pk, is_superuser=True, is_active=True)
            locked.set_password(chosen)
            locked.save(update_fields=["password"])
    except Exception as error:
        raise RecoveryError("写入新密码失败：" + str(error) + " 原密码仍可用。备份位于：" + str(backup)) from error
    try:
        revoke_sessions(locked)
    except Exception as error:
        logger.warning("管理员密码已重置，但旧登录会话记录未能全部清除：%s", error)
        _say(output, "提示：旧登录会话记录未能全部清除；密码已变更，旧登录仍会失效。")

    _say(output, "")
    _say(output, "已重置管理员账号 " + owner.username + " 的密码。")
    _say(output, "旧密码已失效，所有设备需重新登录；其他账号、品类、实购记录和回收站均未改动。")
    _say(output, "修改前的完整备份：" + str(backup))
    _say(output, "请重新启动买价簿，用新密码登录。")
    return 0


def run(root, *, input=None, output=None):
    """Reset one enabled administrator password using the configured instance."""
    from django.conf import settings
    root = Path(root).resolve()
    source = sys.stdin if input is None else input
    out = sys.stdout if output is None else output
    if not root.is_dir():
        raise RecoveryError("未找到数据目录：" + str(root) + "。请先正常启动买价簿并创建管理员。")
    if Path(settings.DATA_DIR).resolve() != root:
        raise RecoveryError("实际数据路径与指定目录不一致，已停止。")
    from pricebook.portable import check_data_paths
    check_data_paths(root)
    with _locked(root):
        return _reset(root, source, out)
