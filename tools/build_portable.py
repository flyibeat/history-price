"""Build on Windows x64 from a clean runtime-only source staging tree."""
import os
from pathlib import Path
import platform
import secrets
import shutil
import struct
import subprocess
import sys
import uuid

ROOT=Path(__file__).resolve().parents[1]


def build():
    if os.name!='nt' or struct.calcsize('P')!=8 or platform.machine().upper() not in ('AMD64','X86_64'):
        raise SystemExit('This target must be built with Windows x64 Python.')
    run=ROOT/'build'/('portable-'+uuid.uuid4().hex)
    stage=run/'source';stage.mkdir(parents=True)
    # No VCS metadata, databases, real configs, credentials, tests or app instances.
    files=['portable_entry.py','serve.py','manage.py','pricebook/__init__.py','pricebook/paths.py','pricebook/portable.py','pricebook/settings.py','pricebook/wsgi.py','pricebook/urls.py','pricebook/middleware.py','pricebook/network.py','book/__init__.py','book/apps.py','book/models.py','book/views.py','book/accounts.py','book/onboarding.py','book/recovery.py','book/service.py','book/pricing.py','book/backup.py','assets/site.css','assets/app.js','assets/orders.js','assets/login.js','assets/password.js','templates/index.html','templates/orders.html','templates/login.html','templates/first_owner.html','templates/accounts.html','templates/backups.html','templates/account_security.html']
    files.extend(str(f.relative_to(ROOT)) for f in sorted((ROOT/'book'/'migrations').glob('*.py')))
    for rel in files:
        src=ROOT/rel;dest=stage/rel
        if not src.is_file() or src.is_symlink():raise SystemExit('Unexpected source: '+rel)
        dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(src,dest)
    env=os.environ.copy();env.update(PYINSTALLER_CONFIG_DIR=str(run/'cache'),PYTHONDONTWRITEBYTECODE='1',PYTHONUTF8='1',DJANGO_SETTINGS_MODULE='pricebook.settings',PRICEBOOK_DATA_DIR=str(run/'analysis-instance'),PRICEBOOK_SECRET_KEY=secrets.token_urlsafe(64),PRICEBOOK_PUBLIC_ORIGIN='')
    for k in ('PYTHONPATH','PYTHONHOME','PRICEBOOK_PORTABLE_BOOT'):env.pop(k,None)
    # The analysis-only key is ephemeral, never a source/data file or a runtime default.
    argv=[sys.executable,'-B','-m','PyInstaller','--noconfirm','--onefile','--console','--noupx','--name','PriceBook','--distpath',str(run/'out'),'--workpath',str(run/'work'),'--specpath',str(run/'spec'),'--paths',str(stage),'--add-data',str(stage/'assets')+':assets','--add-data',str(stage/'templates')+':templates']
    for mod in ['pricebook.settings','pricebook.middleware','pricebook.network','pricebook.urls','pricebook.wsgi','book.apps','book.views','book.accounts','book.onboarding','book.recovery','book.migrations.0001_initial','book.migrations.0002_installation','book.migrations.0003_purchase_units','book.migrations.0004_purchase_trash','django.db.backends.sqlite3.base','django.core.management.commands.migrate','django.contrib.auth.backends','django.template.backends.django','django.template.loaders.filesystem','django.template.loaders.app_directories','django.template.loaders.cached','django.forms.renderers','django.contrib.sessions.backends.db','django.contrib.auth.password_validation']:
        argv+=['--hidden-import',mod]
    for package in ['django.contrib.auth.migrations','django.contrib.contenttypes.migrations','django.contrib.sessions.migrations']:
        argv+=['--collect-submodules',package]
    for mod in ['book.tests','django.contrib.admin','django.contrib.admindocs','django.contrib.gis','tkinter','IPython','pytest','playwright']:
        argv+=['--exclude-module',mod]
    proc=subprocess.run(argv+[str(stage/'portable_entry.py')],cwd=stage,env=env)
    if proc.returncode:raise SystemExit('PyInstaller failed; diagnostic directory: '+str(run))
    exe=run/'out'/'PriceBook.exe';dest=ROOT/'dist'/'PriceBook.exe';dest.parent.mkdir(exist_ok=True)
    temporary=dest.with_name('.PriceBook-'+uuid.uuid4().hex+'.tmp');shutil.copyfile(exe,temporary);os.replace(temporary,dest)
    print('ARTIFACT',dest,'BYTES',dest.stat().st_size,flush=True)

if __name__=='__main__':build()
