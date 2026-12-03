from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import UserCreationForm
from django.db import IntegrityError, transaction
from django.http import Http404, HttpResponseForbidden
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from . import onboarding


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
    rows = get_user_model().objects.order_by('username').values('username', 'is_superuser', 'is_active')
    return render(request, 'accounts.html', {'form': form, 'accounts': rows})
