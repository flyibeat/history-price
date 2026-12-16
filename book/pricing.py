"""Server-side unit prices. Compare exact rational numbers; round only for the screen."""
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP, localcontext
from fractions import Fraction

TEMPLATES = {'piece':'按件','paper':'按包和抽数','weight':'按总重量','liquid':'按瓶／袋净含量'}
MEASURES = {'kg':'千克','g':'克','L':'升','mL':'毫升'}
# Base dimension, units of that dimension, display label, displayed decimals.
UNITS = {'hundred':('sheets',100,'元/百抽',2),'sheet':('sheets',1,'元/抽',4),'pack':('packs',1,'元/包',2),'gram':('g',1,'元/克',4),'kilo':('g',1000,'元/千克',2),'jin':('g',500,'元/斤',2),'liter':('ml',1000,'元/升',2),'ml':('ml',1,'元/毫升',4),'roll':('rolls',1,'元/卷',2),'piece':('pieces',1,'元/件',2),'bottle':('bottles',1,'元/瓶（袋）',2)}
LIQUID_RULE = '1 千克 ≈ 1 升（1 克 ≈ 1 毫升）'


class Invalid(ValueError):
    pass


def clean_text(v, label, maxlen, required=True):
    if not isinstance(v,str) or any(unicodedata.category(c).startswith('C') for c in v):
        raise Invalid(f'{label}须为有效文本。')
    v=' '.join(v.strip().split())
    if required and not v: raise Invalid(f'请填写{label}。')
    if len(v)>maxlen: raise Invalid(f'{label}最多 {maxlen} 个字符。')
    return v


def name_key(s):
    return unicodedata.normalize('NFKC',s).casefold()


def iso_date(v,label='购买日期'):
    if not isinstance(v,str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}',v):
        raise Invalid(f'{label}须为有效日期。')
    try: return date.fromisoformat(v)
    except ValueError: raise Invalid(f'{label}须为有效日期。') from None


def cents(v):
    s=str(v).strip()
    if not re.fullmatch(r'(?:[0-9]{1,8}(?:\.[0-9]{1,2})?|\.[0-9]{1,2})',s):raise Invalid('到手总价须为非负金额，最多两位小数。')
    return int(Decimal(s)*100)


def money(c):return f'{c//100}.{c%100:02d}'


def quantity(v,label,*,integer=False,optional=False):
    if optional and (v is None or v==''):return None
    s=str(v).strip()
    pat=r'[0-9]{1,8}' if integer else r'(?:[0-9]{1,8}(?:\.[0-9]{1,4})?|\.[0-9]{1,4})'
    if not re.fullmatch(pat,s):raise Invalid(f'{label}须为正整数。' if integer else f'{label}须为正数，最多四位小数。')
    x=Decimal(s)
    if not 0<x<=10000000:raise Invalid(f'{label}须大于零且不超过一千万。')
    return int(x) if integer else format(x.normalize(),'f')


def units_for(cat=None):
    # Packaging styles never restrict the units a person may record or compare.
    return list(UNITS)


def default_unit(cat):
    # The initial choice follows the packaging style; it never restricts the units available.
    if cat.template=='piece':return 'piece'
    if cat.template=='paper':return 'sheet'
    if cat.template=='weight':return 'kilo'
    if cat.template=='liquid':return 'liter' if cat.measure in ('L','mL') else 'kilo'
    return 'piece'


def selected_quantity(raw_unit, raw_quantity):
    if not isinstance(raw_unit, str) or raw_unit not in UNITS:
        raise Invalid('请选择本次计价单位。')
    text=str(raw_quantity).strip()
    if not re.fullmatch(r'(?:[0-9]{1,18}(?:\.[0-9]{1,8})?|\.[0-9]{1,8})',text) or not 0<Decimal(text)<=10**18:
        raise Invalid('本次数量须大于零，最多八位小数。')
    return raw_unit, format(Decimal(text).normalize(),'f')


def validate_spec(cat,raw):
    if not isinstance(raw,dict):raise Invalid('请填写包装规格。')
    def q(k,label,**opts):return quantity(raw.get(k),label,**opts)
    if cat.template=='piece':return {'pieces':q('pieces','总件数',integer=True)}
    if cat.template=='paper':return {'packs':q('packs','总包数',integer=True),'sheets':q('sheets','每包抽数',integer=True),'grams':q('grams','总净重',optional=True)}
    if cat.template=='weight':return {'grams':q('grams','总净重'),'count':q('count','卷数或件数',integer=True,optional=True)}
    if cat.template=='liquid':
        u=raw.get('measure')
        if not isinstance(u,str) or u not in MEASURES:raise Invalid('请选择包装实际标注的单位。')
        return {'bottles':q('bottles','瓶／袋数',integer=True),'per':q('per','每份净含量'),'measure':u}
    raise Invalid('不支持的包装信息样式。')


def entry_spec(cat, raw):
    # Packaging is optional context for new purchases, not a unit constraint.
    if raw is None:return {}
    if not isinstance(raw,dict):raise Invalid('包装规格须为有效表单。')
    fields={'piece':[('pieces','总件数',True)],
            'paper':[('packs','总包数',True),('sheets','每包抽数',True),('grams','总净重',False)],
            'weight':[('grams','总净重',False),('count','卷数或件数',True)],
            'liquid':[('bottles','瓶／袋数',True),('per','每份净含量',False)]}
    if cat.template not in fields:raise Invalid('不支持的包装信息样式。')
    out={}
    for key,label,integer in fields[cat.template]:
        val=quantity(raw.get(key),label,integer=integer,optional=True)
        if val is not None:out[key]=val
    if cat.template=='liquid' and 'per' in out:
        unit=raw.get('measure')
        if not isinstance(unit,str) or unit not in MEASURES:raise Invalid('请选择包装实际标注的单位。')
        out['measure']=unit
    return out


def describe(cat,s):
    if not s:return '未补充包装信息'
    if cat.template=='piece':return f"共 {s['pieces']} 件" if s.get('pieces') else '未补充包装信息'
    if cat.template=='paper':
        parts=[]
        if s.get('packs'):parts.append(f"{s['packs']} 包")
        if s.get('sheets'):parts.append(f"{s['sheets']} 抽")
        text=' × '.join(parts)
        if s.get('grams'):text+=(' · ' if text else '')+f"总净重 {s['grams']} 克"
        return text or '未补充包装信息'
    if cat.template=='weight':
        parts=[]
        if s.get('grams'):parts.append(f"总净重 {s['grams']} 克")
        if s.get('count'):parts.append(f"{s['count']} {'卷' if cat.roll else '件'}")
        return ' · '.join(parts) or '未补充包装信息'
    parts=[]
    if s.get('bottles'):parts.append(f"{s['bottles']} 瓶（袋）")
    if s.get('per') and s.get('measure') in MEASURES:parts.append(f"{s['per']} {MEASURES[s['measure']]}" )
    return ' × '.join(parts) or '未补充包装信息'


def denominators(cat,s):
    if cat.template=='piece':return {'pieces':s['pieces']}
    if cat.template=='paper':return {'packs':s['packs'],'sheets':s['packs']*s['sheets'],'g':Decimal(s['grams']) if s.get('grams') else None}
    if cat.template=='weight':return {'g':Decimal(s['grams']),('rolls' if cat.roll else 'pieces'):s.get('count')}
    u=s['measure']; amount=s['bottles']*Decimal(s['per'])*(1000 if u in ('kg','L') else 1)
    return {'bottles':s['bottles'],('g' if u in ('kg','g') else 'ml'):amount}


@dataclass(frozen=True)
class Rate:
    value: Fraction
    amount: Fraction
    estimated: bool


def legacy_amounts(cat, spec):
    # Migration alone may retain extra measured dimensions from old packaging.
    return {key:format(Decimal(value).normalize(),'f') for key,value in denominators(cat,spec).items() if value is not None}


def rate_for(source_unit, source_quantity, paid_cents, target_unit, legacy=None):
    if source_unit not in UNITS or target_unit not in UNITS:raise Invalid('请选择有效的计价单位。')
    source_dim,source_scale=UNITS[source_unit][:2]
    target_dim,target_scale=UNITS[target_unit][:2]
    base=(source_quantity if isinstance(source_quantity,Fraction) else Fraction(Decimal(str(source_quantity))))*source_scale
    if base<=0:raise Invalid('本次数量须大于零。')
    if source_dim==target_dim:
        amount,estimated=base,False
    elif legacy and legacy.get(target_dim) is not None:
        amount,estimated=Fraction(Decimal(str(legacy[target_dim]))),False
    elif target_dim in ('g','ml'):
        opposite='ml' if target_dim=='g' else 'g'
        if source_dim==opposite:
            amount,estimated=base,True
        elif legacy and legacy.get(opposite) is not None:
            amount,estimated=Fraction(Decimal(str(legacy[opposite]))),True
        else:return None
    else:return None
    if amount<=0:raise Invalid('订单的换算数量须大于零。')
    return Rate(Fraction(paid_cents*target_scale,100)/amount,amount,estimated)


def calc(cat,s,paid_cents,unit):
    # Old packaging-based helper is retained for historical regression tests.
    amounts=legacy_amounts(cat,s)
    # Use the order's measured dimension, not the UI default.
    if cat.template=='liquid':
        source='ml' if s['measure'] in ('L','mL') else 'gram'
    else:
        source={'piece':'piece','paper':'sheet','weight':'gram'}[cat.template]
    key,scale=UNITS[source][:2]
    return rate_for(source,Fraction(Decimal(amounts[key]))/scale,paid_cents,unit,amounts)


def fixed(v,dp):
    with localcontext() as ctx:
        ctx.prec=80; val=Decimal(v.numerator)/Decimal(v.denominator)
        while dp<8 and val and abs(val)<Decimal('0.5')/(10**dp):dp+=1
        rounded=val.quantize(Decimal(1).scaleb(-dp),rounding=ROUND_HALF_UP)
        if val>0 and not rounded:return "小于 0.00000001"
        return format(rounded,'f')


def cap_cents(low_cents,current_rate,low_rate):
    result=Fraction(low_cents)*current_rate.amount/low_rate.amount
    return result.numerator//result.denominator
