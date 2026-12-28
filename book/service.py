import hashlib
import json
from dataclasses import dataclass
from fractions import Fraction

from django.core.cache.backends.locmem import LocMemCache
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from .models import Notebook, Category, Purchase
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
    return {'id':c.pk,'name':c.name,'template':c.template,'roll':c.roll,'measure':c.measure,'archived':c.archived,'version':c.version,'count':c.n,'trash_count':c.trashed,'units':pr.units_for(),'default_unit':pr.default_unit(c)}


def state(user):
    cats = notebook(user).categories.annotate(
        n=Count("purchases", filter=Q(purchases__deleted_at__isnull=True)),
        trashed=Count("purchases", filter=Q(purchases__deleted_at__isnull=False)),
    )
    return {'categories':[cat_dict(c) for c in cats],'templates':pr.TEMPLATES,'units':{k:{'label':v[2],'dp':v[3]} for k,v in pr.UNITS.items()},'liquid_rule':pr.LIQUID_RULE}


def entry_fields(cat,body,existing=None):
    unit,amount=pr.selected_quantity(body.get('unit'),body.get('quantity'))
    spec=pr.entry_spec(cat,body.get('spec'))
    legacy=(existing.legacy_quantities if existing and existing.unit==unit and existing.quantity==amount and pr.entry_spec(cat,existing.spec)==spec else {})
    return dict(unit=unit,quantity=amount,spec=spec,cents=pr.cents(body.get("amount")),legacy_quantities=legacy)


def purchase_fields(cat,body,existing=None):
    fields=entry_fields(cat,body,existing)
    return dict(**fields, date=pr.iso_date(body.get("date")),
                channel=pr.clean_text(body.get("channel",""),"渠道",50,False),
                promo=pr.clean_text(body.get("promo",""),"活动",50,False) or "无活动",
                product=pr.clean_text(body.get("product",""),"商品名",80,False))


PAGE_SIZE = 50
# Keep quote summaries separate from authentication counters. Never cache whole orders.
_minima = LocMemCache("pricebook-minima", {"OPTIONS": {"MAX_ENTRIES": 256}})
_miss = object()


class StaleHistory(ValueError):
    pass


@dataclass(frozen=True)
class Minimum:
    pk: int
    cents: int
    rate: pr.Rate


@dataclass(frozen=True)
class PriceStats:
    low: Minimum | None
    highest: pr.Rate | None
    average: Fraction | None
    latest: pr.Rate | None
    estimates: int

    def prices(self, dp):
        def format_price(value, estimated):
            return dict(price=pr.fixed(value, dp), estimated=bool(estimated))
        if self.latest is None:
            return None
        return dict(average=format_price(self.average, self.estimates),
                    highest=format_price(self.highest.value, self.highest.estimated),
                    latest=format_price(self.latest.value, self.latest.estimated))


def filter_purchases(q, params):
    for k in ('channel','promo','product'):
        if params.get(k):
            v=pr.clean_text(params[k],k,80 if k=='product' else 50)
            q=q.filter(**{('product__icontains' if k=='product' else k):v})
    start=pr.iso_date(params['from'],'起始日期') if params.get('from') else None
    end=pr.iso_date(params['to'],'截止日期') if params.get('to') else None
    if start and end and start>end:raise pr.Invalid('起始日期不能晚于截止日期。')
    if start:q=q.filter(date__gte=start)
    if end:q=q.filter(date__lte=end)
    return q


def scope(cat, params):
    unit=params.get('unit') or pr.default_unit(cat)
    if unit not in pr.UNITS:raise pr.Invalid('请选择有效的比较单位。')
    q = filter_purchases(cat.purchases.live(), params)
    context = [cat.book_id, cat.pk, cat.version, unit]
    context.extend(params.get(k) or "" for k in ("channel", "promo", "product", "from", "to"))
    key = hashlib.sha256(json.dumps(context).encode()).hexdigest()
    return unit, q, key


def scan(q, unit, points=None):
    # The ordered query breaks equal-price ties by date then id. Prefer exact labels.
    low = None
    highest = latest = None
    total = Fraction(0)
    comparable = estimates = 0
    count = 0
    tied = set()
    fields = ["pk", "unit", "quantity", "cents", "legacy_quantities"]
    if points is not None:
        fields.extend(["date", "channel", "product", "promo"])
    for pk, source, qty, cents, legacy, *info in q.order_by("date", "pk").values_list(*fields).iterator():
        count += 1
        rate = pr.rate_for(source, qty, cents, unit, legacy)
        if rate is None:
            continue
        latest = rate  # Last comparable purchase by (date, pk), even on a tie.
        total += rate.value
        comparable += 1
        estimates += int(rate.estimated)
        if (highest is None or rate.value > highest.value or
                (rate.value == highest.value and highest.estimated and not rate.estimated)):
            highest = rate
        if low is None or rate.value < low.rate.value:
            low = Minimum(pk, cents, rate)
            tied.clear()
        elif rate.value == low.rate.value and low.rate.estimated and not rate.estimated:
            low = Minimum(pk, cents, rate)
        if points is not None:
            if rate.value == low.rate.value:
                tied.add(pk)
            date, channel, product, promo = info
            points.append(dict(id=pk, date=date.isoformat(), channel=channel, plot=float(rate.value),
                               product=product, promo=promo, amount=pr.money(cents),
                               price=pr.fixed(rate.value, pr.UNITS[unit][3]), estimated=rate.estimated))
    if points is not None:
        for point in points:
            point["lowest"] = point["id"] in tied
    stats = PriceStats(low, highest, total / comparable if comparable else None, latest, estimates)
    return stats, count, len(tied)


def check_revision(cat):
    if not Category.objects.filter(pk=cat.pk, book_id=cat.book_id, version=cat.version).exists():
        raise StaleHistory("实购记录已更新，请重新加载历史。")


def remember(cat, key, stats):
    check_revision(cat)
    # A later rollback must never publish a summary under a reusable revision.
    if transaction.get_autocommit():
        _minima.set(key, stats, 120)


def statistics(cat, unit, q, key):
    stats = _minima.get(key, _miss) if transaction.get_autocommit() else _miss
    if stats is _miss:
        stats, _, _ = scan(q, unit)
        remember(cat, key, stats)
    return stats


def trash(user, params):
    items = (Purchase.objects.trashed().filter(category__book__owner=user)
             .select_related("category").order_by("-deleted_at", "-pk"))
    page = Paginator(items, PAGE_SIZE).get_page(page_number(params.get("page", "1")))
    rows = []
    for item in page:
        category = item.category
        rows.append(dict(id=item.pk, version=item.version, category=category.pk,
                         category_name=category.name, archived=category.archived,
                         product=item.product, date=item.date.isoformat(), channel=item.channel,
                         promo=item.promo, amount=pr.money(item.cents), summary=order_summary(category, item),
                         deleted=timezone.localtime(item.deleted_at).strftime("%Y-%m-%d %H:%M")))
    return dict(rows=rows, total=page.paginator.count, page=page.number, pages=page.paginator.num_pages)


def order_summary(cat, p):
    source = f"{p.quantity} {pr.UNITS[p.unit][2].removeprefix('元/')}"
    return source + (" · " + pr.describe(cat, p.spec) if p.spec else "")


def order_row(cat, p, unit, low):
    rate = pr.rate_for(p.unit, p.quantity, p.cents, unit, p.legacy_quantities)
    summary = order_summary(cat, p)
    return dict(id=p.pk, version=p.version, date=p.date.isoformat(), channel=p.channel, promo=p.promo,
                product=p.product, amount=pr.money(p.cents), spec=p.spec, entry_unit=p.unit,
                entry_quantity=p.quantity, summary=summary, estimated=bool(rate and rate.estimated),
                price=pr.fixed(rate.value, pr.UNITS[unit][3]) if rate else None,
                plot=float(rate.value) if rate else None, lowest=bool(rate and low and rate.value==low.rate.value))


def page_number(value):
    if not value or not value.isascii() or not value.isdigit() or len(value)>18:
        raise pr.Invalid("明细位置无效。")
    return int(value)


def price_page(query, unit, descending, number, size):
    # SQLite cannot order by a purchase-specific conversion. Rank exact fractions
    # before pagination; fetch full details only for the selected page.
    ranked, missing = [], []
    fields = ("pk", "unit", "quantity", "cents", "legacy_quantities")
    for pk, source, qty, cents, legacy in query.order_by("-date", "-pk").values_list(*fields).iterator():
        rate = pr.rate_for(source, qty, cents, unit, legacy)
        if rate is None:
            missing.append(pk)
        else:
            ranked.append((rate.value, pk))
    ranked.sort(key=lambda item: item[0], reverse=descending)
    ids = [pk for _, pk in ranked] + missing
    page = Paginator(ids, size).get_page(number)
    by_id = query.select_related("category").in_bulk(page.object_list)
    return page, [by_id[pk] for pk in page if pk in by_id]


def order_list(user, params, category=None):
    base = Purchase.objects.live().filter(category__book__owner=user)
    if category is not None:
        base = base.filter(category=category)
    query = filter_purchases(base, params)
    unit = params.get("unit") or (pr.default_unit(category) if category else "sheet")
    if unit not in pr.UNITS:
        raise pr.Invalid("请选择有效的比较单位。")
    size = page_number(params.get("size", "20"))
    number = page_number(params.get("page", "1"))
    if size not in (20, 50, 100) or number < 1:
        raise pr.Invalid("页码或每页笔数无效。")
    sort = params.get("sort", "-date")
    ordering = {"-date": ("-date", "-pk"), "date": ("date", "pk"),
                "-amount": ("-cents", "-date", "-pk"), "amount": ("cents", "-date", "-pk")}
    if sort in ("price", "-price"):
        page, purchases = price_page(query, unit, sort == "-price", number, size)
    elif sort in ordering:
        page = Paginator(query.select_related("category").order_by(*ordering[sort]), size).get_page(number)
        purchases = page.object_list
    else:
        raise pr.Invalid("请选择有效的排序方式。")

    rows = []
    for purchase in purchases:
        cat = purchase.category
        row = order_row(cat, purchase, unit, None)
        original = pr.rate_for(purchase.unit, purchase.quantity, purchase.cents, purchase.unit)
        row.update(category=cat.pk, category_name=cat.name, archived=cat.archived,
                   packaging=pr.describe(cat, purchase.spec),
                   original_price=pr.fixed(original.value, pr.UNITS[purchase.unit][3]))
        rows.append(row)
    result = dict(rows=rows, total=page.paginator.count, page=page.number, pages=page.paginator.num_pages,
                  size=size, unit=unit, sort=sort)
    if params.get("choices") == "1":
        result.update(channels=list(base.exclude(channel="").order_by("channel").values_list("channel", flat=True).distinct()),
                      promos=list(base.order_by("promo").values_list("promo", flat=True).distinct()),
                      products=list(base.exclude(product="").order_by("product").values_list("product", flat=True).distinct()))
    return result


def history(cat, params):
    unit, q, key = scope(cat, params)
    result = dict(revision=cat.version, unit=unit)
    details = "offset" in params or "record" in params
    if details:
        if params.get("revision") != str(cat.version):
            raise StaleHistory("实购记录已更新，请重新加载历史。")
        low = statistics(cat, unit, q, key).low
    else:
        points = []
        stats, count, ties = scan(q, unit, points)
        low = stats.low
        result.update(points=points, total=count, low=low.pk if low else None, ties=ties,
                      comparable=len(points), estimates=stats.estimates, stats=stats.prices(pr.UNITS[unit][3]),
                      channels=list(cat.purchases.live().exclude(channel="").order_by("channel").values_list("channel", flat=True).distinct()),
                      promos=list(cat.purchases.live().order_by("promo").values_list("promo", flat=True).distinct()),
                      products=list(cat.purchases.live().exclude(product="").order_by("product").values_list("product", flat=True).distinct()))
    if "record" in params:
        page = q.filter(pk=page_number(params["record"]))
    else:
        start = page_number(params.get("offset", "0"))
        limit = 3 if not details and params.get("preview") == "1" else PAGE_SIZE
        page = list(q.order_by("-date", "-pk")[start:start+limit])
        page.reverse()  # retain chronological API order within each newest-first page
    result["rows"] = [order_row(cat, p, unit, low) for p in page]
    if not details:
        # The cheapest and last saved rows can belong to a much older page.
        extra = {low.pk} if low else set()
        if "pick" in params:
            extra.add(page_number(params["pick"]))
        extra.difference_update(row["id"] for row in result["rows"])
        result["pinned"] = [order_row(cat, p, unit, low) for p in q.filter(pk__in=extra)]
        remember(cat, key, stats)
    else:
        check_revision(cat)
    return result


def comparison(current, reference, estimated, dp, label, name):
    delta = current.value - reference
    prefix = "按估算口径，" if current.estimated or estimated else ""
    if not delta:
        return prefix + f"与{name}单价持平。"
    direction = "贵" if delta > 0 else "便宜"
    text = f"比{name}{direction} {pr.fixed(abs(delta), dp)} {label}"
    if reference:
        pct = abs(delta) * 100 / reference
        number = "不足 0.1" if pct < Fraction(1, 20) else pr.fixed(pct, 1).removesuffix(".0")
        text += f"（{number}%）"
    return prefix + text


def quote(cat,params,body,existing=None):
    fields=entry_fields(cat,body,existing)
    unit,q,key=scope(cat,params)
    stats = statistics(cat, unit, q, key)
    low = stats.low
    rate=pr.rate_for(fields["unit"],fields["quantity"],fields["cents"],unit,fields["legacy_quantities"])
    label,dp=pr.UNITS[unit][2:]
    out={'revision':cat.version,'minimum':pr.fixed(low.rate.value,dp) if low else None,'unit':unit,'label':label,'price':None,'estimated':False,'verdict':'本次计价单位与单价显示单位不能换算；仍可保存实购。','cap':None,'approximate_comparison':False}
    if rate is None:return out
    out.update(price=pr.fixed(rate.value,dp),estimated=rate.estimated)
    if not low:
        out['verdict']='当前范围内没有可比实购。';return out
    best = low.rate
    out.update(verdict=comparison(rate, best.value, best.estimated, dp, label, "当前最低"),
               versus_average=comparison(rate, stats.average, stats.estimates, dp, label, "平均"),
               versus_latest=comparison(rate, stats.latest.value, stats.latest.estimated, dp, label, "上次购买"),
               cap=pr.money(pr.cap_cents(low.cents, rate, best)),
               approximate_comparison=rate.estimated or best.estimated)
    return out
