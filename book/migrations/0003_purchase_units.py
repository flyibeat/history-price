"""Preserve existing order measurements while adding per-purchase comparison units."""
from decimal import Decimal, InvalidOperation

from django.db import migrations, models


SCALES = {'piece': ('pieces', 1), 'hundred': ('sheets', 100),
          'kilo': ('g', 1000), 'liter': ('ml', 1000)}


def number(value, label):
    try:
        result = Decimal(str(value))
    except (TypeError, ValueError, InvalidOperation) as error:
        raise ValueError(f'旧订单的{label}不能迁移，请先核对订单数据。') from error
    if not result.is_finite() or result <= 0:
        raise ValueError(f'旧订单的{label}必须大于零，请先核对订单数据。')
    return result


def text(value):
    return format(value.normalize(), 'f')


def migrate_orders(apps, schema_editor):
    Purchase = apps.get_model('book', 'Purchase')
    db = schema_editor.connection.alias
    for purchase in Purchase.objects.using(db).select_related('category').iterator():
        cat, spec = purchase.category, purchase.spec
        if not isinstance(spec, dict):
            raise ValueError(f'旧订单 {purchase.pk} 的包装规格无效，未迁移。')
        kind = cat.template
        if kind == 'piece':
            amounts = {'pieces': number(spec.get('pieces'), '件数')}
            unit = 'piece'
        elif kind == 'paper':
            packs = number(spec.get('packs'), '包数')
            sheets = number(spec.get('sheets'), '每包抽数')
            amounts = {'packs': packs, 'sheets': packs * sheets}
            if spec.get('grams') not in (None, ''):
                amounts['g'] = number(spec['grams'], '总净重')
            unit = 'hundred'
        elif kind == 'weight':
            amounts = {'g': number(spec.get('grams'), '总净重')}
            if spec.get('count') not in (None, ''):
                amounts['rolls' if cat.roll else 'pieces'] = number(spec['count'], '总卷数或件数')
            unit = 'kilo'
        elif kind == 'liquid':
            bottles = number(spec.get('bottles'), '瓶袋数')
            per = number(spec.get('per'), '每份净含量')
            measure = spec.get('measure')
            if measure not in ('kg', 'g', 'L', 'mL'):
                raise ValueError(f'旧订单 {purchase.pk} 的包装单位无效，未迁移。')
            unit = 'kilo' if measure in ('kg', 'g') else 'liter'
            amounts = {'bottles': bottles,
                       ('g' if unit == 'kilo' else 'ml'): bottles * per * (1000 if measure in ('kg', 'L') else 1)}
        else:
            raise ValueError(f'旧订单 {purchase.pk} 的计价方式未知，未迁移。')
        dimension, scale = SCALES[unit]
        purchase.unit = unit
        purchase.quantity = text(amounts[dimension] / scale)
        purchase.legacy_quantities = {key: text(val) for key, val in amounts.items()}
        purchase.save(update_fields=['unit', 'quantity', 'legacy_quantities'])


class Migration(migrations.Migration):
    dependencies = [('book', '0002_installation')]
    operations = [
        migrations.AddField(model_name='purchase', name='unit', field=models.CharField(max_length=12, null=True)),
        migrations.AddField(model_name='purchase', name='quantity', field=models.CharField(max_length=64, null=True)),
        migrations.AddField(model_name='purchase', name='legacy_quantities', field=models.JSONField(default=dict)),
        migrations.RunPython(migrate_orders, migrations.RunPython.noop),
        migrations.AlterField(model_name='purchase', name='unit', field=models.CharField(max_length=12)),
        migrations.AlterField(model_name='purchase', name='quantity', field=models.CharField(max_length=64)),
    ]
