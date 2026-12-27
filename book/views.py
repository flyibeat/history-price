import csv
import json
import uuid
from functools import wraps
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import F
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET
from django.utils import timezone
from pricebook import __version__
from pricebook.paths import BASE
from .models import Category, Purchase
from . import accounts, pricing as pr, service


class Conflict(ValueError):
    pass


def api(*methods):
    def decorate(fn):
        @wraps(fn)
        def wrapped(request,*args,**kwargs):
            if not request.user.is_authenticated:
                return JsonResponse({'error':'登录已过期，请重新登录。'},status=401)
            if request.method not in methods:
                r=JsonResponse({'error':'请求方式不符。'},status=405);r['Allow']=', '.join(methods);return r
            try:return fn(request,*args,**kwargs)
            except Http404:return JsonResponse({'error':'找不到该记录。'},status=404)
            except pr.Invalid as e:return JsonResponse({'error':str(e)},status=400)
            except (Conflict,service.StaleHistory) as e:return JsonResponse({'error':str(e)},status=409)
        return wrapped
    return decorate


def body(request):
    if request.content_type!='application/json':raise pr.Invalid('请求格式须为 JSON。')
    try: data=json.loads(request.body)
    except (ValueError,UnicodeError,RecursionError):raise pr.Invalid('无效的数据格式。') from None
    if not isinstance(data,dict):raise pr.Invalid('请输入有效的表单。')
    return data


def category_for(request,key,lock=False):
    qs=Category.objects.filter(book__owner=request.user)
    if lock:qs=qs.select_for_update()
    return get_object_or_404(qs,pk=key)


def version(obj,b):
    if type(b.get('version')) is not int or b['version']!=obj.version:
        raise Conflict('记录已变动，请刷新后重新核对。')


def editable(c):
    if c.archived:raise Conflict('该品类已移除，恢复后才能录入或修改。')


class SignIn(LoginView):
    template_name='login.html'
    redirect_authenticated_user=True

    def dispatch(self,request,*args,**kwargs):
        if not request.user.is_authenticated:
            from .onboarding import pending
            if pending():
                from django.shortcuts import redirect
                return redirect('first-owner')
        return super().dispatch(request,*args,**kwargs)

    def post(self,request,*args,**kwargs):
        self.peer_key,self.account_key,self.notice_key=accounts.login_keys(request)
        if cache.get(self.peer_key,0)>=8 or cache.get(self.account_key,0)>=20:
            response=HttpResponse('登录失败次数较多，请在五分钟后重试。',status=429,content_type='text/plain; charset=utf-8')
            response['Retry-After']='300'
            return response
        return super().post(request,*args,**kwargs)

    def form_invalid(self,form):
        peer=accounts.count_failure(self.peer_key)
        total=accounts.count_failure(self.account_key)
        accounts.count_failure(self.notice_key,86400)
        if peer==8 or total==20:
            accounts.logger.warning("登录失败次数达到限制，已暂时限制重试。")
        if self.request.headers.get('Accept') == 'application/json':
            return JsonResponse({'ok': False}, status=400)
        return super().form_invalid(form)

    def form_valid(self,form):
        response=super().form_valid(form)
        failures=cache.get(self.notice_key,0)
        cache.delete_many([self.peer_key,self.account_key,self.notice_key])
        if failures:
            self.request.session["login_failures"]=failures
        else:
            self.request.session.pop("login_failures",None)
        if self.request.headers.get('Accept') == 'application/json':
            return JsonResponse({'username': form.get_user().get_username(), 'next': response.url})
        return response


@require_GET
@login_required
@ensure_csrf_cookie
def home(request):
    return render(request, 'index.html', {'app_version': __version__, 'order_page': request.resolver_match.url_name == 'orders'})


@require_GET
def asset(request,name):
    types={'site.css':'text/css; charset=utf-8','app.js':'text/javascript; charset=utf-8','orders.js':'text/javascript; charset=utf-8','login.js':'text/javascript; charset=utf-8','password.js':'text/javascript; charset=utf-8'}
    if name not in types:raise Http404
    response=FileResponse((BASE/'assets'/name).open('rb'),content_type=types[name])
    response['Cache-Control']='no-cache'
    return response


@api('GET')
def ledger_state(request):return JsonResponse(service.state(request.user))


@api("GET")
def orders(request):
    key = request.GET.get("category")
    category = category_for(request, service.page_number(key)) if key else None
    return JsonResponse(service.order_list(request.user, request.GET, category))


@api('POST')
def create_category(request):
    b=body(request);book=service.notebook(request.user);name=pr.clean_text(b.get('name'),'品类名称',32);tpl=b.get('template')
    if not isinstance(tpl,str) or tpl not in pr.TEMPLATES:raise pr.Invalid('请选择包装信息样式。')
    try:
        with transaction.atomic():c=Category.objects.create(book=book,name=name,name_key=pr.name_key(name),template=tpl)
    except IntegrityError:raise Conflict('已有同名品类（含已移除），可恢复或另起名称。') from None
    return JsonResponse({'id':c.pk},status=201)


@api('POST')
def change_category(request,key):
    b=body(request);action=b.get('action')
    with transaction.atomic():
        c=category_for(request,key,True);version(c,b)
        if action=='rename':
            editable(c);c.name=pr.clean_text(b.get('name'),'品类名称',32);c.name_key=pr.name_key(c.name)
        elif action=='archive':editable(c);c.archived=True
        elif action=='restore':
            if not c.archived:raise Conflict('此品类已经可用。')
            c.archived=False
        elif action=='purge':
            if not c.archived:raise Conflict('只能彻底删除已移除品类。')
            live = c.purchases.live().count()
            trashed = c.purchases.trashed().count()
            confirmed_trash = b.get("trash_count", 0)
            if (b.get("confirm") is not True or type(b.get("count")) is not int or b["count"] != live
                    or type(confirmed_trash) is not int or confirmed_trash != trashed):
                raise Conflict("实购或回收站笔数有变，请重新核对。")
            if live + trashed and b.get("typed_name") != c.name:
                raise pr.Invalid("必须输入完整且完全相同的品类名。")
            c.delete()
            return JsonResponse({"purged":True, "purchases":live, "trash_count":trashed})
        else:raise pr.Invalid('未知的品类操作。')
        c.version+=1
        try:
            with transaction.atomic():c.save(update_fields=['name','name_key','archived','version'])
        except IntegrityError:raise Conflict('已有同名品类（含已移除）。') from None
    return JsonResponse({'id':c.pk,'version':c.version})


@api('GET')
def history(request,key):return JsonResponse(service.history(category_for(request,key),request.GET))


@api('POST')
def quote(request,key):
    c=category_for(request,key);editable(c)
    data=body(request)
    original=None
    if "edit_id" in data:
        pk=data["edit_id"]
        if type(pk) is not int or not 0<pk<2**63:raise pr.Invalid("请选择要修改的实购。")
        original=get_object_or_404(c.purchases.live(),pk=pk)
        version(original,data)
    return JsonResponse(service.quote(c,request.GET,data,original))


def purchases_changed(category):
    # Same transaction as the write. Replayed submissions never advance the revision.
    Category.objects.filter(pk=category.pk).update(version=F("version")+1)


@api('POST')
def new_purchase(request,key):
    b=body(request)
    try:request_id=uuid.UUID(str(b.get('request_id','')))
    except (ValueError,AttributeError):raise pr.Invalid('缺少有效的本次提交标识，请重新打开表单。') from None
    with transaction.atomic():
        c=category_for(request,key,True);editable(c);fields=service.purchase_fields(c,b)
        old=c.purchases.filter(entry_key=request_id).first()
        if old:
            if old.deleted_at is not None:
                raise Conflict("此笔实购已移入回收站，如需恢复请在回收站操作。")
            if any(getattr(old,k)!=v for k,v in fields.items()):raise Conflict('同一提交标识已被使用，请核对实购历史。')
            return JsonResponse({'id':old.pk,'version':old.version,'replayed':True})
        item=Purchase.objects.create(category=c,entry_key=request_id,**fields)
        purchases_changed(c)
    return JsonResponse({'id':item.pk,'version':item.version},status=201)


@api('POST')
def change_purchase(request,key,pk):
    b=body(request)
    with transaction.atomic():
        c=category_for(request,key,True);editable(c)
        item=get_object_or_404(c.purchases.live().select_for_update(),pk=pk);version(item,b)
        if b.get('action')=='delete':
            if b.get("confirm") is not True:raise pr.Invalid("请确认移入回收站。")
            item.deleted_at = timezone.now()
            item.version += 1
            item.save(update_fields=["deleted_at", "version"])
            purchases_changed(c)
            return JsonResponse({"deleted": True, "trashed": True, "version": item.version})
        if b.get('action')!='update':raise pr.Invalid('未知的实购操作。')
        for k,v in service.purchase_fields(c,b,item).items():setattr(item,k,v)
        item.version+=1;item.save()
        purchases_changed(c)
    return JsonResponse({'id':item.pk,'version':item.version})


@api("GET")
def trash(request):
    return JsonResponse(service.trash(request.user, request.GET))


@api("POST")
def change_trashed_purchase(request, key, pk):
    data = body(request)
    with transaction.atomic():
        category = category_for(request, key, True)
        editable(category)
        item = get_object_or_404(category.purchases.trashed().select_for_update(), pk=pk)
        version(item, data)
        if data.get("action") == "restore":
            item.deleted_at = None
            item.version += 1
            item.save(update_fields=["deleted_at", "version"])
            result = {"id": item.pk, "version": item.version, "restored": True}
        elif data.get("action") == "purge":
            if data.get("confirm") is not True:
                raise pr.Invalid("请再次确认彻底删除这笔实购。")
            item.delete()
            result = {"purged": True}
        else:
            raise pr.Invalid("未知的回收站操作。")
        purchases_changed(category)
    return JsonResponse(result)


def safe_cell(value):
    s=str(value)
    return "'"+s if s.lstrip().startswith(('=','+','-','@')) or s.startswith(('\t','\r','\n')) else s


@require_GET
@login_required
def export_csv(request):
    response=HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition']='attachment; filename="price-notebook.csv"'
    response.write('\ufeff');writer=csv.writer(response)
    writer.writerow(['品类','品类状态','商品','购买日期','渠道','活动','实付总额（元）','包装原规格','本次计价单位','本次数量','本次单价'])
    for r in Purchase.objects.live().select_related('category').filter(category__book__owner=request.user).order_by('date','pk').iterator():
        c=r.category;u=r.unit;rate=pr.rate_for(u,r.quantity,r.cents,u)
        writer.writerow([safe_cell(v) for v in [c.name,'已移除' if c.archived else '可用',r.product,r.date.isoformat(),r.channel,r.promo,pr.money(r.cents),pr.describe(c,r.spec),pr.UNITS[u][2],r.quantity,pr.fixed(rate.value,pr.UNITS[u][3])]])
    return response
