from django.db import transaction
from django.db.models import Count
from .models import Notebook,Category
from . import pricing as pr

DEFAULTS=(('抽纸','paper',False,'kg'),('卷纸','weight',True,'kg'),('洗衣液','liquid',False,'kg'),('柔顺剂','liquid',False,'mL'))


def notebook(user):
    book=Notebook.objects.filter(owner=user).first()
    if book:return book
    with transaction.atomic():
        book,created=Notebook.objects.get_or_create(owner=user)
        if created:
            Category.objects.bulk_create([Category(book=book,name=n,name_key=pr.name_key(n),template=t,roll=r,measure=m) for n,t,r,m in DEFAULTS])
        return book


def cat_dict(c):
    return {'id':c.pk,'name':c.name,'template':c.template,'roll':c.roll,'measure':c.measure,'archived':c.archived,'version':c.version,'count':c.n,'units':pr.units_for(),'default_unit':pr.default_unit(c)}


def state(user):
    cats=notebook(user).categories.annotate(n=Count('purchases'))
    return {'categories':[cat_dict(c) for c in cats],'templates':pr.TEMPLATES,'units':{k:{'label':v[2],'dp':v[3]} for k,v in pr.UNITS.items()},'liquid_rule':pr.LIQUID_RULE}


def purchase_fields(cat,body,existing=None):
    unit,amount=pr.selected_quantity(body.get('unit'),body.get('quantity'))
    spec=pr.entry_spec(cat,body.get('spec'))
    legacy=(existing.legacy_quantities if existing and existing.unit==unit and existing.quantity==amount and pr.entry_spec(cat,existing.spec)==spec else {})
    return dict(date=pr.iso_date(body.get('date')),channel=pr.clean_text(body.get('channel'),'渠道',50),promo=pr.clean_text(body.get('promo',''),'活动',50,False) or '无活动',product=pr.clean_text(body.get('product',''),'商品名',80,False),cents=pr.cents(body.get('amount')),spec=spec,unit=unit,quantity=amount,legacy_quantities=legacy)


def comparison(cat,params):
    unit=params.get('unit') or pr.default_unit(cat)
    if unit not in pr.UNITS:raise pr.Invalid('请选择有效的比较单位。')
    q=cat.purchases.all()
    for k in ('channel','promo','product'):
        if params.get(k):
            v=pr.clean_text(params[k],k,80 if k=='product' else 50)
            q=q.filter(**{('product__icontains' if k=='product' else k):v})
    start=pr.iso_date(params['from'],'起始日期') if params.get('from') else None
    end=pr.iso_date(params['to'],'截止日期') if params.get('to') else None
    if start and end and start>end:raise pr.Invalid('起始日期不能晚于截止日期。')
    if start:q=q.filter(date__gte=start)
    if end:q=q.filter(date__lte=end)
    rows=[(p,pr.rate_for(p.unit,p.quantity,p.cents,unit,p.legacy_quantities)) for p in q.order_by('date','id')]
    valid=[(p,rate) for p,rate in rows if rate is not None]
    # Prefer the original dimension for the displayed source if exact prices tie.
    low=min(valid,key=lambda pair:(pair[1].value,pair[1].estimated,pair[0].date,pair[0].pk),default=None)
    return unit,rows,low


def history(cat,params):
    unit,rows,low=comparison(cat,params);dp=pr.UNITS[unit][3]
    out=[]
    for p,rate in rows:
        source=f"{p.quantity} {pr.UNITS[p.unit][2].removeprefix('元/')}"
        detail=pr.describe(cat,p.spec)
        out.append(dict(id=p.pk,version=p.version,date=p.date.isoformat(),channel=p.channel,promo=p.promo,product=p.product,amount=pr.money(p.cents),spec=p.spec,entry_unit=p.unit,entry_quantity=p.quantity,summary=source+((' · '+detail) if p.spec else ''),price=pr.fixed(rate.value,dp) if rate else None,plot=float(rate.value) if rate else None,estimated=bool(rate and rate.estimated),lowest=bool(rate and rate.value==low[1].value)))
    return {'unit':unit,'rows':out,'low':low[0].pk if low else None,'total':len(out),'comparable':sum(x['price'] is not None for x in out),'estimates':sum(x['estimated'] for x in out),'channels':list(cat.purchases.order_by('channel').values_list('channel',flat=True).distinct()),'promos':list(cat.purchases.order_by('promo').values_list('promo',flat=True).distinct())}


def quote(cat,params,body):
    unit,rows,low=comparison(cat,params)
    source,amount=pr.selected_quantity(body.get('unit'),body.get('quantity'))
    pr.entry_spec(cat,body.get('spec'))
    paid=pr.cents(body.get('amount'))
    rate=pr.rate_for(source,amount,paid,unit)
    label,dp=pr.UNITS[unit][2:]
    out={'unit':unit,'label':label,'price':None,'estimated':False,'verdict':'本次计价单位与当前比较单位不能换算；仍可保存实购。','cap':None,'approximate_comparison':False}
    if rate is None:return out
    out.update(price=pr.fixed(rate.value,dp),estimated=rate.estimated)
    if not low:
        out['verdict']='当前范围内没有可比实购。';return out
    old,best=low;delta=rate.value-best.value;approx=rate.estimated or best.estimated
    if not delta:text='与当前最低单价持平。'
    else:
        text='比当前最低'+('贵 ' if delta>0 else '便宜 ')+pr.fixed(abs(delta),dp)+' '+label
        if best.value:
            pct=abs(delta)*100/best.value
            text+='（'+('不足 0.1' if pct<1/20 else pr.fixed(pct,1).removesuffix('.0'))+'%）'
    out.update(verdict=('按估算口径，' if approx else '')+text,cap=pr.money(pr.cap_cents(old.cents,rate,best)),approximate_comparison=approx)
    return out
