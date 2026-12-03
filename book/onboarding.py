"""One-time owner claim. The local file proves access to this particular instance."""
import hashlib
import hmac
import logging
import os
import secrets

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from .models import Installation

CODE_FILE = '首次设置码.txt'
logger = logging.getLogger('pricebook')


def code_for(state):
    material = ('pricebook:first-owner:v1:' + state.nonce).encode('ascii')
    return hmac.new(settings.SECRET_KEY.encode('utf-8'), material, hashlib.sha256).hexdigest()[:32]


def remove_consumed_code():
    # Database state is authoritative, including when a file is open in an editor.
    try:
        (settings.DATA_DIR / CODE_FILE).unlink(missing_ok=True)
    except OSError:
        logger.warning('首次设置码已失效；未能移除设置码文件，可手动移除。')


def provision():
    """Run locally during startup, *not* from anonymous GET requests."""
    with transaction.atomic():
        state, _ = Installation.objects.select_for_update().get_or_create(pk=1)
        if state.completed_at or get_user_model().objects.exists():
            if not state.completed_at:
                state.nonce = ''
                state.completed_at = timezone.now()
                state.save(update_fields=['nonce', 'completed_at'])
            transaction.on_commit(remove_consumed_code)
            return False
        if not state.nonce:
            state.nonce = secrets.token_hex(24)
            state.save(update_fields=['nonce'])
        code = code_for(state)
        out = settings.DATA_DIR / CODE_FILE
        try:
            fd = os.open(out, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            # Do not trust a replaced file or expose its contents in diagnostics.
            if out.is_symlink() or not out.is_file() or out.stat().st_size > 160 or not hmac.compare_digest(out.read_bytes().strip(), code.encode('ascii')):
                raise ValueError('设置码文件与此实例不符。请核对数据目录，移开旧设置码文件后重新启动。') from None
        else:
            with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
                f.write(code + '\n')
        return True


def pending():
    return bool(settings.WEB_SETUP and Installation.objects.filter(pk=1, completed_at__isnull=True).exclude(nonce='').exists()
                and not get_user_model().objects.exists())


class ClaimClosed(Exception):
    pass


@transaction.atomic
def claim(form):
    state = Installation.objects.select_for_update().filter(pk=1).first()
    if not settings.WEB_SETUP or not state or state.completed_at or not state.nonce or get_user_model().objects.exists():
        raise ClaimClosed()
    supplied = form.cleaned_data['setup_code'].encode('utf-8')
    if not hmac.compare_digest(supplied, code_for(state).encode('ascii')):
        form.add_error('setup_code', '设置码不正确。请从本实例的数据目录复制。')
        return False
    user = form.save(commit=False)
    user.is_superuser = user.is_staff = True
    user.save()
    state.completed_at = timezone.now()
    state.nonce = ''
    state.save(update_fields=['completed_at', 'nonce'])
    transaction.on_commit(remove_consumed_code)
    return True
