"""Portable bootstrap. Never infer writable storage from cwd or the one-file bundle."""
from contextlib import contextmanager
from datetime import datetime, timezone
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import secrets
import sys
import tomllib
from urllib.parse import urlsplit
import uuid

DEFAULT_CONFIG = '''# 买价簿便携版：修改配置前先退出程序；下次启动生效。
# 只监听本机，不会把 data 目录作为网站文件提供。
port = 8765
# 可选：已有 HTTPS 反向代理的外部来源。不含路径，默认仅本地使用。
public_origin = ""
'''


def create_only(path, text, encoding='utf-8'):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, 'w', encoding=encoding, newline='\n') as out:
        out.write(text)


def config_for(root):
    file = root / 'config.toml'
    try:
        create_only(file, DEFAULT_CONFIG)
    except FileExistsError:
        pass
    if not file.is_file() or file.stat().st_size > 65536:
        raise ValueError('config.toml 不是有效配置文件。')
    try:
        values = tomllib.loads(file.read_text(encoding='utf-8-sig'))
    except (UnicodeError, tomllib.TOMLDecodeError) as error:
        raise ValueError('config.toml 不是有效的 UTF-8 TOML，未覆盖。') from error
    if set(values) - {'port','public_origin'}:
        raise ValueError('config.toml 只支持 port 和 public_origin，未改动原配置。')
    port = values.get('port', 8765)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError('config.toml 的 port 须为 1–65535 的整数。')
    origin = values.get('public_origin', '')
    if not isinstance(origin, str): raise ValueError('public_origin 须为文本。')
    origin = origin.strip().rstrip('/')
    if origin:
        u = urlsplit(origin)
        if (u.scheme != 'https' or not u.hostname or u.username is not None or u.password is not None
                or u.query or u.fragment or u.path or '*' in u.netloc or any(ch.isspace() for ch in origin)):
            raise ValueError('public_origin 须为合法的 HTTPS 来源，不含路径或账号。')
        _ = u.port  # validates range and format
    return port, origin


@contextmanager
def instance_lock(root):
    """OS lock, not existence of a marker. A terminated process releases ownership."""
    with (root / '.instance.lock').open('a+b') as f:
        if f.tell() == 0:
            f.write(b'\0'); f.flush()
        f.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise RuntimeError('同一数据目录已有运行实例，或实例锁不可写。未启动第二份。') from error
        try:
            yield
        finally:
            f.seek(0)
            if os.name == 'nt': msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else: fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def logger_for(root):
    logdir = root / 'logs'
    logdir.mkdir(exist_ok=True)
    logger = logging.getLogger('pricebook')
    logger.setLevel(logging.INFO)
    handler = RotatingFileHandler(logdir / 'backend.log', maxBytes=1024*1024, backupCount=1, encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    logger.addHandler(handler)
    return logger, handler


def startup(root, logger):
    key, db, ready = root/'secret.key', root/'ledger.sqlite3', root/'.instance-ready'
    if ready.exists() and (not db.is_file() or db.stat().st_size==0 or not key.is_file() or not (root/'config.toml').is_file()):
        raise ValueError('已建实例缺少原配置、数据库或签名文件；请恢复 data 备份，未创建空账本。')
    existed = db.is_file() and db.stat().st_size>0
    port, origin = config_for(root)
    if existed and not key.is_file(): raise ValueError('现有数据库缺少 secret.key，请核对实例目录；未生成替代密钥。')
    if not key.exists():create_only(key, secrets.token_urlsafe(64)+'\n', 'ascii')
    os.environ['DJANGO_SETTINGS_MODULE']='pricebook.settings'
    os.environ['PRICEBOOK_PORTABLE_BOOT']='1'
    os.environ['PRICEBOOK_DATA_DIR']=str(root)
    os.environ['PRICEBOOK_PUBLIC_ORIGIN']=origin
    os.environ.pop('PRICEBOOK_SECRET_KEY',None)
    import django
    django.setup()
    from django.conf import settings
    from django.core.management import call_command
    from django.core.management.commands.migrate import Command as Migrate
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor
    from book.backup import snapshot
    from book.onboarding import provision
    if settings.DATA_DIR != root:raise ValueError('实际数据路径与便携目录不一致，已停止。')
    executor=MigrationExecutor(connection)
    unknown=[m for m in executor.loader.applied_migrations if m[0]=='book' and m not in executor.loader.disk_migrations]
    if unknown:raise ValueError('此数据库来自更新的程序，拒绝使用旧版本写入。')
    if executor.migration_plan(executor.loader.graph.leaf_nodes()):
        if existed:
            copies=root/'backups';copies.mkdir(exist_ok=True)
            stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
            snapshot(db, copies/('before-upgrade-'+stamp+'-'+uuid.uuid4().hex[:8]+'.sqlite3'))
            logger.info('升级前已生成一致性数据库备份。')
        call_command(Migrate(), interactive=False, verbosity=0)
    need_owner=provision()
    if not ready.exists():create_only(ready,'pricebook-portable\n')
    logger.info('数据目录初始化完成；准备监听端口 %d。',port)
    print('数据目录：'+str(root), flush=True)
    if need_owner:print('首次使用：请在网页创建管理员，设置码见 data/首次设置码.txt。',flush=True)
    from serve import run
    try:
        run(port)
    except OSError as error:
        if getattr(error, 'winerror', None) in (10048,10013) or error.errno in (48,98):
            raise RuntimeError(f'无法监听 127.0.0.1:{port}；端口已占用或禁止绑定，请核对 data/config.toml。') from error
        raise


def main(home):
    root = Path(home).resolve() / 'data'
    # Deliberately do not fall back to a temp directory, even on permission errors.
    root.mkdir(mode=0o777 if os.name=='nt' else 0o700,exist_ok=True)
    for file in (root,root/'config.toml',root/'secret.key',root/'ledger.sqlite3',root/'.instance.lock',root/'logs',root/'backups',root/'首次设置码.txt',root/'.instance-ready'):
        if file.is_symlink() or getattr(file,'is_junction',lambda:False)():
            raise ValueError('便携数据路径包含链接或联接，已停止，请使用实际目录。')
    with instance_lock(root):
        logger, handler = logger_for(root)
        try:
            startup(root,logger)
        except KeyboardInterrupt:
            logger.info('用户停止程序。')
        except Exception as error:
            logger.error('启动或运行失败：%s',error)
            raise
        finally:
            logger.removeHandler(handler);handler.close()
