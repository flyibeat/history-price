"""Local, create-only SQLite snapshots. Never expose these operations over HTTP."""
import os
import sqlite3
from contextlib import closing
from pathlib import Path

REQUIRED = {'auth_user','django_migrations','book_notebook','book_category','book_purchase'}

def validate(db):
    if db.execute('PRAGMA quick_check').fetchall()!=[('ok',)]:raise ValueError('数据库完整性检查未通过。')
    if db.execute('PRAGMA foreign_key_check').fetchone():raise ValueError('数据库外键检查未通过。')
    tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not REQUIRED<=tables:raise ValueError('不是可识别的买价簿完整数据库。')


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
