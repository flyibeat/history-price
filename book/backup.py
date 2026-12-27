"""Local SQLite snapshots. Never accept a web-supplied path or serve database files."""
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4
from tempfile import TemporaryDirectory

from . import pricing as pr


MIGRATIONS = ("0001_initial", "0002_installation", "0003_purchase_units", "0004_purchase_trash")
BASE_COLUMNS = {
    "django_migrations": "id app name applied",
    "auth_user": "id password last_login is_superuser username first_name last_name email is_staff is_active date_joined",
    "book_notebook": "id owner_id",
    "book_category": "id book_id name name_key template roll measure archived version",
    "book_purchase": "id category_id date channel promo product entry_key cents spec version",
}


def check_table(db, table, required):
    # Table names are constants below, never supplied by a backup or user.
    columns = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
    if not set(required.split()) <= columns:
        raise ValueError(f"数据库缺少必要表或字段：{table}。")
    return columns


def check_schema(db):
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not BASE_COLUMNS.keys() <= tables:
        raise ValueError("不是可识别的买价簿完整数据库。")
    for table, fields in BASE_COLUMNS.items():
        check_table(db, table, fields)
    applied = list(db.execute("SELECT app, name FROM django_migrations"))
    migrations = sorted(name for app, name in applied if app == "book")
    if not migrations or tuple(migrations) != MIGRATIONS[:len(migrations)]:
        raise ValueError("买价簿迁移记录缺失、不连续或版本过新。")
    version = len(migrations)
    if ("sessions", "0001_initial") in applied:
        check_table(db, "django_session", "session_key session_data expire_date")
    if version >= 2:
        check_table(db, "book_installation", "id nonce completed_at")
    elif "book_installation" in tables:
        raise ValueError("首次设置表与迁移记录不符。")
    extra = "unit quantity legacy_quantities"
    columns = check_table(db, "book_purchase", extra if version >= 3 else "")
    if version < 3 and set(extra.split()) & columns:
        raise ValueError("订单字段与迁移记录不符。")
    if ("deleted_at" in columns) != (version >= 4):
        raise ValueError("回收站字段与迁移记录不符。")
    for table, field, parent in (("book_notebook", "owner_id", "auth_user"),
                                 ("book_category", "book_id", "book_notebook"),
                                 ("book_purchase", "category_id", "book_category")):
        if not any(row[2:5] == (parent, field, "id") for row in db.execute(f"PRAGMA foreign_key_list({table})")):
            raise ValueError(f"数据库缺少必要关联：{table}。")
    return version


def check_orders(db, version):
    markers = ",".join("?" for _ in pr.TEMPLATES)
    if db.execute(f"SELECT 1 FROM book_category WHERE template NOT IN ({markers}) OR template IS NULL LIMIT 1",
                  tuple(pr.TEMPLATES)).fetchone():
        raise ValueError("数据库包含未知包装样式。")
    columns = "p.unit,p.quantity,p.legacy_quantities" if version >= 3 else "NULL,NULL,NULL"
    columns += ",p.deleted_at" if version >= 4 else ",NULL"
    rows = db.execute(f"""SELECT p.id,p.date,p.entry_key,p.cents,p.spec,c.template,c.roll,{columns}
                          FROM book_purchase p JOIN book_category c ON p.category_id=c.id""")
    for pk, date, entry, cents, raw, kind, roll, unit, qty, measurements, deleted_at in rows:
        try:
            pr.iso_date(date)
            if deleted_at is not None:
                if not isinstance(deleted_at, str) or len(deleted_at) < 19:
                    raise ValueError
                datetime.fromisoformat(deleted_at)
            UUID(str(entry))
            if type(cents) is not int or cents < 0:
                raise ValueError
            cat = SimpleNamespace(template=kind, roll=bool(roll))
            spec = json.loads(raw)
            if not isinstance(spec, dict):
                raise ValueError
            if version < 3:
                pr.validate_spec(cat, spec)
                continue
            pr.entry_spec(cat, spec)
            pr.selected_quantity(unit, qty)
            legacy = json.loads(measurements)
            if not isinstance(legacy, dict):
                raise ValueError
            if legacy:
                expected = pr.legacy_amounts(cat, pr.validate_spec(cat, spec))
                dim, scale = pr.UNITS[unit][:2]
                if legacy != expected or Decimal(qty)*scale != Decimal(expected[dim]):
                    raise ValueError
            # Exercise the same denominator calculation used to read a restored order.
            pr.rate_for(unit, qty, cents, unit, legacy)
        except (TypeError, KeyError, ValueError, InvalidOperation, RecursionError) as error:
            raise ValueError(f"实购记录 {pk} 的日期、金额、包装或计价数据无效。") from error


def validate(db):
    if db.execute('PRAGMA quick_check').fetchall()!=[('ok',)]:raise ValueError('数据库完整性检查未通过。')
    if db.execute('PRAGMA foreign_key_check').fetchone():raise ValueError('数据库外键检查未通过。')
    check_orders(db, check_schema(db))


def snapshot(source,target):
    source=Path(source).expanduser().resolve(strict=True)
    target=Path(target).expanduser().resolve()
    if source==target or target.exists():raise ValueError('目标必须是一个不存在的新文件，绝不覆盖。')
    if not target.parent.is_dir():raise ValueError('目标父目录不存在。')
    made=False
    try:
        with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as original:
            original.execute('PRAGMA trusted_schema=OFF');validate(original)
            fd=os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600);os.close(fd);made=True
            with closing(sqlite3.connect(target)) as destination:
                original.backup(destination);destination.execute('PRAGMA trusted_schema=OFF');validate(destination)
        return target
    except BaseException:
        if made:target.unlink(missing_ok=True)
        raise


SNAPSHOT_KINDS = {"manual": "手动备份", "before-upgrade": "升级前", "before-password-reset": "重置密码前"}
SNAPSHOT_NAME = re.compile(r"(manual|before-upgrade|before-password-reset)-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}\.sqlite3")


def backup_folder(database):
    # Neither the database nor the destination is provided by the HTTP client.
    source = Path(database)
    if source.name != "ledger.sqlite3" or not source.is_absolute() or source.is_symlink():
        raise ValueError("不是本实例的本地数据库。")
    folder = source.parent / "backups"
    if folder.is_symlink() or folder.resolve() != source.parent.resolve() / "backups":
        raise ValueError("备份目录不能重定向。")
    return folder


def snapshot_list(database):
    folder = backup_folder(database)
    if not folder.exists():
        return []
    rows = []
    for path in folder.iterdir():
        match = SNAPSHOT_NAME.fullmatch(path.name)
        if not match or path.is_symlink() or not path.is_file():
            continue
        st = path.stat()
        rows.append(dict(kind=SNAPSHOT_KINDS[match[1]], size=st.st_size,
                         time=datetime.fromtimestamp(st.st_mtime, timezone.utc)))
    return sorted(rows, key=lambda row: row["time"], reverse=True)


def manual_snapshot(database):
    folder = backup_folder(database)
    folder.mkdir(mode=0o700, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    name = f"manual-{stamp}-{uuid4().hex[:8]}.sqlite3"
    final = folder / name
    # Only list complete validated snapshots. Publish without ever replacing a previous file.
    with TemporaryDirectory(dir=folder) as work:
        staged = snapshot(database, Path(work) / name)
        if os.name == "nt":
            staged.rename(final)  # Windows refuses an existing destination.
        else:
            os.link(staged, final)
    return final
