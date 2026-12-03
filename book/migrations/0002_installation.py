from django.conf import settings
from django.db import migrations, models
from django.utils import timezone


def protect_existing_accounts(apps, schema_editor):
    db = schema_editor.connection.alias
    users = apps.get_model(*settings.AUTH_USER_MODEL.split('.'))
    if users.objects.using(db).exists():
        apps.get_model('book', 'Installation').objects.using(db).get_or_create(
            pk=1, defaults={'completed_at': timezone.now()})


class Migration(migrations.Migration):
    dependencies = [('book', '0001_initial')]
    operations = [
        migrations.CreateModel(name='Installation', fields=[
            ('id', models.PositiveSmallIntegerField(default=1, editable=False, primary_key=True, serialize=False)),
            ('nonce', models.CharField(blank=True, default='', max_length=64)),
            ('completed_at', models.DateTimeField(blank=True, null=True)),
        ]),
        migrations.RunPython(protect_existing_accounts, migrations.RunPython.noop),
    ]
