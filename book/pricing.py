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
UNITS = {'hundred':('sheets',100,'元/百抽',2),'sheet':('sheets',1,'元/抽',4),'pack':('packs',1,'元/包',2),'gram':('g',1,'元/克',4),'kilo':('g',1000,'元/千克',2),'liter':('ml',1000,'元/升',2),'ml':('ml',1,'元/毫升',4),'roll':('rolls',1,'元/卷',2),'piece':('pieces',1,'元/件',2),'bottle':('bottles',1,'元/瓶（袋）',2)}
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


def units_for(cat):
    if cat.template=='piece':return ['piece']
    if cat.template=='paper':return ['hundred','pack','sheet','gram']
    if cat.template=='weight':return ['kilo','gram','roll' if cat.roll else 'piece']
    if cat.template=='liquid':return ['liter','ml','kilo','gram','bottle'] if cat.measure in ('L','mL') else ['kilo','gram','liter','ml','bottle']
    raise Invalid('不支持的计价方式。')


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
    raise Invalid('不支持的计价方式。')


def describe(cat,s):
    if cat.template=='piece':return f"共 {s['pieces']} 件"
    if cat.template=='paper':return f"{s['packs']} 包 × {s['sheets']} 抽"+(f" · 总净重 {s['grams']} 克" if s.get('grams') else '')
    if cat.template=='weight':return f"总净重 {s['grams']} 克"+(f" · {s['count']} {'卷' if cat.roll else '件'}" if s.get('count') else '')
    return f"{s['bottles']} 瓶（袋） × {s['per']} {MEASURES[s['measure']]}"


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


def calc(cat,s,paid_cents,unit):
    if unit not in units_for(cat):raise Invalid('此品类不支持所选计价单位。')
    key,scale,_,_=UNITS[unit];q=denominators(cat,s);amount=q.get(key);estimated=False
    if amount is None and cat.template=='liquid' and key in ('g','ml'):
        amount=q.get('ml' if key=='g' else 'g');estimated=amount is not None
    if not amount:return None
    amount=Fraction(amount)
    return Rate(Fraction(paid_cents*scale,100)/amount,amount,estimated)


def fixed(v,dp):
    with localcontext() as ctx:
        ctx.prec=80; val=Decimal(v.numerator)/Decimal(v.denominator)
        while dp<8 and val and abs(val)<Decimal('0.5')/(10**dp):dp+=1
        return format(val.quantize(Decimal(1).scaleb(-dp),rounding=ROUND_HALF_UP),'f')


def cap_cents(low_cents,current_rate,low_rate):
    result=Fraction(low_cents)*current_rate.amount/low_rate.amount
    return result.numerator//result.denominator
