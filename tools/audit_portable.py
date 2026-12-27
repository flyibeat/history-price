"""Read-only audit of the release archive, not just its input directory."""
import argparse
import hashlib
import json
from pathlib import Path
import pefile
from PyInstaller.archive.readers import CArchiveReader


def inspect(exe):
    bundle=CArchiveReader(str(exe));names={k.replace('\\','/') for k in bundle.toc}
    inner=next(k for k in bundle.toc if k.lower().endswith('.pyz'));modules=set(bundle.open_embedded_archive(inner).toc)
    required={'assets/site.css','assets/app.js','assets/orders.js','assets/login.js','assets/password.js','templates/index.html','templates/orders.html','templates/login.html','templates/first_owner.html','templates/accounts.html','templates/account_security.html','templates/backups.html'}
    apps={'pricebook.middleware','pricebook.network','pricebook.settings','pricebook.urls','pricebook.wsgi','book.apps','book.accounts','book.onboarding','book.recovery','book.migrations.0001_initial','book.migrations.0002_installation','book.migrations.0003_purchase_units','book.migrations.0004_purchase_trash','django.contrib.auth.migrations.0001_initial','django.contrib.contenttypes.migrations.0001_initial','django.contrib.sessions.migrations.0001_initial','django.db.backends.sqlite3.base'}
    b={n for n in names if n.split('/')[0].lower() in {'.git','.venv','.local','data','backups','logs'} or n.rsplit('/',1)[-1].lower() in {'secret.key','config.toml','首次设置码.txt'} or n.lower().endswith(('.sqlite3','.sqlite3-wal','.sqlite3-shm','.db'))}
    b.update(n for n in modules if n=='book.tests' or n.startswith(('book.tests.','playwright.')))
    missing=(required-names)|(apps-modules)
    for suffix in ['_sqlite3.pyd','sqlite3.dll']:
        if not any(n.lower().endswith(suffix) for n in names):missing.add(suffix)
    with pefile.PE(str(exe),fast_load=True) as pe:
        if pe.FILE_HEADER.Machine!=0x8664:raise ValueError('Not a Windows x64 PE')
    if missing or b:raise ValueError('Missing runtime entries: '+str(sorted(missing))+'; rejected private/test entries: '+str(sorted(b)))
    digest=hashlib.sha256(exe.read_bytes()).hexdigest()
    print(json.dumps({'pe':'Windows x64','archive_entries':len(names),'python_modules':len(modules),'private_entries':len(b),'bytes':exe.stat().st_size,'sha256':digest},ensure_ascii=True))

if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('exe',type=Path);inspect(a.parse_args().exe.resolve(strict=True))
