"""Initialize a signing key without printing or overwriting it."""
import os
import secrets
from pricebook.paths import data_dir

if __name__ == '__main__':
    root = data_dir()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    key = root / 'secret.key'
    try:
        fd = os.open(key, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        if not key.is_file() or len(key.read_text(encoding='ascii').strip()) < 50:
            raise SystemExit('已有签名文件无效，未覆盖。请检查实例目录。')
        print('已有实例签名文件，保持不变。')
    else:
        with os.fdopen(fd, 'w', encoding='ascii', newline='\n') as out:
            out.write(secrets.token_urlsafe(64) + '\n')
        print('已初始化实例，下一步运行数据库迁移。')
