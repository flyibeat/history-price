from django.db import migrations, models


def protect_recycled_orders(apps, schema_editor):
    purchases = apps.get_model("book", "Purchase").objects.using(schema_editor.connection.alias)
    if purchases.filter(deleted_at__isnull=False).exists():
        raise RuntimeError("回收站仍有订单，不能退回不识别回收站的版本。请先恢复订单或使用升级前的备份。")


class Migration(migrations.Migration):
    dependencies = [("book", "0003_purchase_units")]
    operations = [
        migrations.AddField(
            model_name="purchase", name="deleted_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AddIndex(
            model_name="purchase",
            index=models.Index(fields=["-deleted_at", "-id"], condition=models.Q(deleted_at__isnull=False),
                               name="book_trash_date_idx"),
        ),
        migrations.RunPython(migrations.RunPython.noop, protect_recycled_orders),
    ]
