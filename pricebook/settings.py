import os
import secrets
import sys
from urllib.parse import urlsplit
from django.core.exceptions import ImproperlyConfigured
from .paths import BASE, data_dir

TESTING = not getattr(sys, 'frozen', False) and len(sys.argv) > 1 and sys.argv[1] == 'test'
DATA_DIR = data_dir()
WEB_SETUP = bool(getattr(sys, 'frozen', False)) or os.environ.get('PRICEBOOK_PORTABLE_BOOT') == '1'
SECRET_KEY = '' if getattr(sys, 'frozen', False) else os.environ.get('PRICEBOOK_SECRET_KEY', '').strip()
if not SECRET_KEY:
    if TESTING:
        SECRET_KEY = secrets.token_urlsafe(64)
    else:
        try:
            SECRET_KEY = (DATA_DIR / 'secret.key').read_text(encoding='ascii').strip()
        except FileNotFoundError as error:
            raise ImproperlyConfigured('先运行 python init_instance.py 初始化实例。') from error
if len(SECRET_KEY) < 50:
    raise ImproperlyConfigured('签名密钥至少需要 50 个字符。')
DEBUG = False
ALLOWED_HOSTS = ['127.0.0.1','localhost','[::1]']
ORIGIN = os.environ.get('PRICEBOOK_PUBLIC_ORIGIN','').strip().rstrip('/')
CSRF_TRUSTED_ORIGINS = []
if ORIGIN:
    url = urlsplit(ORIGIN)
    if url.scheme!='https' or not url.hostname or url.username or url.password or url.path or url.query or url.fragment or '*' in url.netloc:
        raise ImproperlyConfigured('PRICEBOOK_PUBLIC_ORIGIN 须为 HTTPS 来源，不含路径、账号或通配符。')
    ALLOWED_HOSTS.append(url.hostname)
    CSRF_TRUSTED_ORIGINS = [ORIGIN]
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO','https')
SECURE_SSL_REDIRECT = bool(ORIGIN)
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = bool(ORIGIN)
SESSION_COOKIE_HTTPONLY = CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = CSRF_COOKIE_SAMESITE = 'Lax'
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'same-origin'
X_FRAME_OPTIONS = 'DENY'
ROOT_URLCONF = 'pricebook.urls'
WSGI_APPLICATION = 'pricebook.wsgi.application'
INSTALLED_APPS = ['django.contrib.auth','django.contrib.contenttypes','django.contrib.sessions','book.apps.BookConfig']
MIDDLEWARE = ['django.middleware.security.SecurityMiddleware','pricebook.middleware.BrowserPolicy','django.contrib.sessions.middleware.SessionMiddleware','django.middleware.common.CommonMiddleware','django.middleware.csrf.CsrfViewMiddleware','django.contrib.auth.middleware.AuthenticationMiddleware','django.middleware.clickjacking.XFrameOptionsMiddleware']
TEMPLATES = [{'BACKEND':'django.template.backends.django.DjangoTemplates','DIRS':[BASE/'templates'],'APP_DIRS':True,'OPTIONS':{'context_processors':['django.template.context_processors.request','django.contrib.auth.context_processors.auth']}}]
DATABASES = {'default':{'ENGINE':'django.db.backends.sqlite3','NAME':':memory:' if TESTING else DATA_DIR/'ledger.sqlite3','OPTIONS':{'timeout':15,'transaction_mode':'IMMEDIATE'},'TEST':{'NAME':':memory:'}}}
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
LANGUAGE_CODE = 'zh-hans'
TIME_ZONE = 'Asia/Shanghai'
USE_TZ = True
LOGIN_URL = '/login/'
LOGIN_REDIRECT_URL = '/'
LOGOUT_REDIRECT_URL = '/login/'
DATA_UPLOAD_MAX_MEMORY_SIZE = 128*1024
DATA_UPLOAD_MAX_NUMBER_FIELDS = 128
AUTH_PASSWORD_VALIDATORS = [{'NAME':'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},{'NAME':'django.contrib.auth.password_validation.MinimumLengthValidator','OPTIONS':{'min_length':12}},{'NAME':'django.contrib.auth.password_validation.CommonPasswordValidator'},{'NAME':'django.contrib.auth.password_validation.NumericPasswordValidator'}]
