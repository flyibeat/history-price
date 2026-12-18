"""Portable bootstrap. Never infer writable storage from cwd or the one-file bundle."""
from contextlib import contextmanager
from datetime import datetime, timezone
from dataclasses import dataclass
from ipaddress import IPv4Network, IPv6Network, ip_address, ip_network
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
# 后台端口，不必与公网 HTTPS 端口相同。默认只监听本机，不会自动修改防火墙。
port = 8765
# 如需手机用 HTTP 直连，改为服务器实际的内网 IP；程序会同时保留 127.0.0.1。
# 例：listen_host = "192.0.2.10"（示意地址，请替换）。此项选本机网卡，不筛选访问者。
# HTTP 不加密密码或账本，只在可信内网或加密隧道使用，勿将此端口直接暴露到公网。
listen_host = "127.0.0.1"

# 可信反向代理：只填直接连接买价簿后台的代理地址，不填手机、电脑等访客的 IP。
# 不用反代：保持下面的示例全部注释；名单为空，不影响正常直连。
# 使用反代：只去掉所需地址行开头的 #，换成实际地址。保留英文双引号和逗号，不要另写第二个 trusted_proxies。
# 除 127.0.0.1 外，以下均为文档专用示例地址，不能原样用作实际代理地址。
# 单个 IP 和 CIDR 网段可以混填。优先写单个 IP；只有整段设备都应被信任时才填网段，且须写网络地址。
trusted_proxies = [
    # "127.0.0.1",         # 同机 Lucky，且通过 127.0.0.1 回源
    # "192.0.2.20",      # 第一台独立反代的 IP（示例）
    # "192.0.2.21",      # 第二台独立反代的 IP（示例）
    # "198.51.100.0/24",     # IPv4 代理网段（示例）；只信任一台时填其 IP，不加 /24
    # "2001:db8:10::/64",  # IPv6 代理网段（示例）；不用 IPv6 就保留注释
]
# 多个 HTTPS 域名和外部端口由 Lucky 路由，无需在这里填写。Lucky 须只转发已配置的站点，
# 保留外部 Host（包括非默认端口），并覆盖 X-Forwarded-Proto 为 https。不需要 X-Forwarded-For。
# 使用可信反代或内网监听时，下方 public_origin 必须留空。

# 旧版单入口 HTTPS 模式（只监听本机、trusted_proxies 留空）。反代时填浏览器地址栏里的 HTTPS 来源：协议 + 域名或 IP + 可选端口，不要路径、账号或通配符。
# 例：public_origin = "https://price.example.com" 或 "https://price.example.com:8443"。
# 仅在反代终止 HTTPS 且回传 X-Forwarded-Proto: https 时填写；纯本机使用留空 ""。
public_origin = ""
'''


def create_only(path, text, encoding='utf-8'):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, 'w', encoding=encoding, newline='\n') as out:
        out.write(text)


@dataclass(frozen=True)
class PortableConfig:
    port: int
    public_origin: str
    listen_host: str = '127.0.0.1'
    trusted_proxies: tuple[IPv4Network | IPv6Network, ...] = ()


def _listen_address(value):
    if not isinstance(value, str) or '%' in value:
        raise ValueError('listen_host 须为本机网卡的 IPv4 或 IPv6 地址。')
    try:
        address = ip_address(value.strip())
    except ValueError as error:
        raise ValueError('listen_host 须为本机网卡的 IPv4 或 IPv6 地址，不带端口。') from error
    if address.is_unspecified or address.is_multicast:
        raise ValueError('listen_host 须指定实际网卡地址，不能使用所有网卡或组播地址。')
    return str(address)


def _proxy_networks(values):
    if not isinstance(values, list):
        raise ValueError('trusted_proxies 须为 IP 或 CIDR 字符串数组；不使用代理时填 []。')
    networks = []
    for value in values:
        if not isinstance(value, str) or '%' in value:
            raise ValueError('trusted_proxies 每项须为单个 IP 或 CIDR 网络地址。')
        try:
            network = ip_network(value.strip(), strict=True)
        except ValueError as error:
            raise ValueError('trusted_proxies 每项须为单个 IP 或 CIDR 网络地址（网段不带主机位）。') from error
        if not network.prefixlen:
            raise ValueError('trusted_proxies 不可将所有地址设为可信代理；直连不需要加入此名单。')
        networks.append(network)
    return tuple(dict.fromkeys(networks))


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
    if set(values) - {'port', 'public_origin', 'listen_host', 'trusted_proxies'}:
        raise ValueError('config.toml 只支持 port、public_origin、listen_host 和 trusted_proxies，未改动原配置。')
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
    listen_host = _listen_address(values.get('listen_host', '127.0.0.1'))
    proxies = _proxy_networks(values.get('trusted_proxies', []))
    if origin and (proxies or listen_host != '127.0.0.1'):
        raise ValueError('旧版 public_origin 不可和内网监听或可信反代名单混用；新模式请将 public_origin 留空。')
    return PortableConfig(port, origin, listen_host, proxies)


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
    config = config_for(root)
    port, origin = config.port, config.public_origin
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
    from pricebook import __version__
    print(f'买价簿 v{__version__}', flush=True)
    print('数据目录：'+str(root), flush=True)
    if need_owner:print('首次使用：请在网页创建管理员，设置码见 data/首次设置码.txt。',flush=True)
    from serve import listener_endpoints, run
    try:
        run(port, listen_host=config.listen_host, trusted_proxies=config.trusted_proxies)
    except OSError as error:
        if getattr(error, 'winerror', None) in (10048, 10013, 10049) or error.errno in (48, 49, 98, 99):
            targets = '、'.join(listener_endpoints(config.listen_host, port))
            raise RuntimeError(f'无法监听 {targets}；请检查端口是否被占用、地址是否属于本机以及 data/config.toml。') from error
        raise


def main(home):
    root = Path(home).resolve() / 'data'
    # Deliberately do not fall back to a temp directory, even on permission errors.
    root.mkdir(mode=0o777 if os.name=='nt' else 0o700,exist_ok=True)
    check_data_paths(root)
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


def check_data_paths(root):
    for file in (root,root/'config.toml',root/'secret.key',root/'ledger.sqlite3',root/'.instance.lock',root/'logs',root/'backups',root/'首次设置码.txt',root/'.instance-ready'):
        if file.is_symlink() or getattr(file,'is_junction',lambda:False)():
            raise ValueError('便携数据路径包含链接或联接，已停止，请使用实际目录。')


def reset_owner_password(home):
    """Console-only owner password recovery for this portable instance; never serves HTTP."""
    root = Path(home).resolve() / 'data'
    if not root.is_dir():
        raise ValueError('未找到数据目录：'+str(root)+'。请先正常启动买价簿并创建管理员。')
    check_data_paths(root)
    if not (root/'ledger.sqlite3').is_file() or not (root/'secret.key').is_file():
        raise ValueError('数据目录缺少 ledger.sqlite3 或 secret.key，未修改任何数据。请核对实例目录。')
    os.environ['DJANGO_SETTINGS_MODULE']='pricebook.settings'
    os.environ['PRICEBOOK_PORTABLE_BOOT']='1'
    os.environ['PRICEBOOK_DATA_DIR']=str(root)
    os.environ.pop('PRICEBOOK_PUBLIC_ORIGIN',None)
    os.environ.pop('PRICEBOOK_SECRET_KEY',None)
    import django
    django.setup()
    from book.recovery import run
    return run(root)
