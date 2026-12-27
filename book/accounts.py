import hashlib
import logging
import sqlite3
from threading import Lock
import unicodedata

from django import forms
from django.contrib.auth import SESSION_KEY, get_user_model, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import SetPasswordForm, UserCreationForm
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.db import IntegrityError, connection, transaction
from django.http import Http404, HttpResponseBadRequest, HttpResponseForbidden
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from . import backup, onboarding


logger = logging.getLogger("pricebook")


def count_failure(key, timeout=300):
    if cache.add(key, 1, timeout):
        return 1
    try:
        return cache.incr(key)
    except ValueError:  # expired between add and incr
        cache.add(key, 1, timeout)
        return 1


def verify_password(request):
    """Share the same account-wide throttle across sensitive actions."""
    limit = f"account:verify:{request.user.pk}"
    if cache.get(limit, 0) >= 8:
        return 429, "验证次数较多，请在五分钟后重试。"
    if not request.user.check_password(request.POST.get("current_password", "")):
        if count_failure(limit) == 8:
            logger.warning("账户管理密码验证已暂时限制。")
        return 400, "当前登录账户的密码不正确。"
    cache.delete(limit)
    return 200, ""


def login_keys(request):
    # The socket peer may be a proxy. Never use unverified forwarding headers.
    name = unicodedata.normalize("NFKC", request.POST.get("username", "").strip()).casefold()
    peer = request.META.get("REMOTE_ADDR", "")
    account = hashlib.sha256(name.encode()).hexdigest()
    source = hashlib.sha256((peer + ":" + account).encode()).hexdigest()
    return "login:peer:"+source, "login:account:"+account, "login:notice:"+account


class FirstOwnerForm(UserCreationForm):
    setup_code = forms.CharField(label='本机首次设置码', max_length=80, widget=forms.PasswordInput)


@sensitive_post_parameters('password1', 'password2', 'setup_code')
@never_cache
@require_http_methods(['GET', 'POST'])
def first_owner(request):
    if not onboarding.pending():
        if request.method == 'GET':
            return redirect('login')
        raise Http404('初始化入口已关闭。')
    form = FirstOwnerForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        try:
            if onboarding.claim(form):
                return redirect('/login/?initialized=1')
        except onboarding.ClaimClosed:
            raise Http404('此实例已经完成初始化。') from None
        except IntegrityError:
            form.add_error('username', '账号未能创建；请重新核对。')
    return render(request, 'first_owner.html', {'form': form})


@sensitive_post_parameters('password1', 'password2')
@never_cache
@login_required
@require_http_methods(['GET', 'POST'])
def users(request):
    if not request.user.is_active or not request.user.is_superuser:
        return HttpResponseForbidden('仅管理员可管理子账户。', content_type='text/plain; charset=utf-8')
    form = UserCreationForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        try:
            with transaction.atomic():
                account = form.save(commit=False)
                account.is_active = True
                account.is_staff = account.is_superuser = False
                account.save()
        except IntegrityError:
            form.add_error('username', '该账号已存在。')
        else:
            return redirect('/accounts/?created=1')
    rows = get_user_model().objects.order_by('username').values(
        'pk', 'username', 'is_superuser', 'is_staff', 'is_active', 'last_login')
    return render(request, 'accounts.html', {'form': form, 'accounts': rows})


def revoke_sessions(user, keep=None):
    # Small personal installation: examine live DB sessions only on explicit actions.
    sessions = Session.objects.filter(expire_date__gt=timezone.now())
    if keep:
        sessions = sessions.exclude(session_key=keep)
    keys = [s.session_key for s in sessions.iterator()
            if s.get_decoded().get(SESSION_KEY) == str(user.pk)]
    if keys:
        Session.objects.filter(session_key__in=keys).delete()


@sensitive_post_parameters()
@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def security(request, pk=None):
    managing = pk is not None
    users = get_user_model().objects
    if managing:
        if not request.user.is_superuser:
            return HttpResponseForbidden("仅管理员可管理子账户。")
        users = users.filter(is_superuser=False, is_staff=False).exclude(pk=request.user.pk)
    target = users.filter(pk=pk if managing else request.user.pk).first()
    if not target:
        raise Http404
    action = request.POST.get("action")
    form = SetPasswordForm(target, request.POST if action == "password" else None)
    context = dict(target=target, managing=managing, form=form)
    if request.method == "GET":
        return render(request, "account_security.html", context)
    allowed = {"password", "signout"}
    if managing:
        allowed.add("disable" if target.is_active else "enable")
    if action not in allowed:
        context["error"] = "操作或账户状态有变，请重新核对。"
        return render(request, "account_security.html", context, status=409)
    status, error = verify_password(request)
    if error:
        context["error"] = error
        return render(request, "account_security.html", context, status=status)
    if action == "password" and not form.is_valid():
        return render(request, "account_security.html", context, status=400)
    with transaction.atomic():
        # Recheck authority, target role and state after the password checks.
        # Compare the loaded snapshots in memory; keep password hashes out of SQL filters.
        actor = get_user_model().objects.select_for_update().filter(
            pk=request.user.pk, is_active=True, is_superuser=request.user.is_superuser).first()
        locked = users.select_for_update().filter(pk=target.pk, is_active=target.is_active).first()
        if (not actor or not locked
                or not constant_time_compare(actor.get_session_auth_hash(), request.user.get_session_auth_hash())
                or not constant_time_compare(locked.get_session_auth_hash(), target.get_session_auth_hash())):
            context["error"] = "账户状态有变，请刷新后核对。"
            return render(request, "account_security.html", context, status=409)
        if action == "password":
            locked.set_password(form.cleaned_data["new_password1"])
            locked.save(update_fields=["password"])
        elif action in ("enable", "disable"):
            locked.is_active = action == "enable"
            locked.save(update_fields=["is_active"])
        revoke_sessions(locked, None if managing else request.session.session_key)
        if not managing and action == "password":
            update_session_auth_hash(request, locked)
            request.session.pop("login_failures", None)
    logger.info("账户安全操作已完成：%s，操作者编号 %d，目标编号 %d。", action, request.user.pk, target.pk)
    return redirect(request.path+"?done="+action)


_backup_lock = Lock()


@sensitive_post_parameters()
@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def backups(request):
    if not request.user.is_active or not request.user.is_superuser:
        return HttpResponseForbidden("仅管理员可管理备份。")
    database = connection.settings_dict["NAME"]
    context = {}
    if request.method == "POST":
        if request.POST.get("action") != "create":
            return HttpResponseBadRequest("仅支持创建新备份。")
        status, error = verify_password(request)
        if error:
            return render(request, "backups.html", {"error": error}, status=status)
        actor = get_user_model().objects.filter(pk=request.user.pk, is_active=True, is_superuser=True).first()
        if not actor or not constant_time_compare(actor.get_session_auth_hash(), request.user.get_session_auth_hash()):
            return HttpResponseForbidden("账户状态有变，请重新登录。")
        if not _backup_lock.acquire(blocking=False):
            return render(request, "backups.html", {"error": "正在创建备份，请稍后刷新。"}, status=409)
        try:
            if not cache.add("backup:cooldown", True, 60):
                return render(request, "backups.html", {"error": "请勿重复提交，一分钟内只能手动备份一次。"}, status=429)
            try:
                backup.manual_snapshot(database)
            except (OSError, ValueError, sqlite3.Error, RuntimeError):
                cache.delete("backup:cooldown")
                logger.warning("手动备份失败，操作者编号 %d。", request.user.pk)
                return render(request, "backups.html", {"error": "未能完成备份，请检查可用空间、目录权限或数据库完整性。"}, status=503)
        finally:
            _backup_lock.release()
        logger.info("手动备份已完成，操作者编号 %d。", request.user.pk)
        request.session["backup_created"] = True
        return redirect("backups")
    context["created"] = request.session.pop("backup_created", False)
    try:
        context["copies"] = backup.snapshot_list(database)
    except (OSError, ValueError, RuntimeError):
        context["error"] = "无法读取备份目录，请检查本机目录及权限。"
        return render(request, "backups.html", context, status=503)
    return render(request, "backups.html", context)
