from pathlib import Path
import sqlite3
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from book.backup import snapshot

class Command(BaseCommand):
    help = '将实例完整数据库一致性备份至一个新文件。'
    def add_arguments(self, parser):
        parser.add_argument('target')
    def handle(self, **opts):
        live=Path(settings.DATABASES['default']['NAME']).resolve()
        target=Path(opts['target']).expanduser().resolve()
        if target==live:raise CommandError('目标不能是当前实例的运行库。')
        try:result=snapshot(live,target)
        except (ValueError,OSError,sqlite3.Error) as e:raise CommandError(str(e)) from e
        self.stdout.write(self.style.SUCCESS('已写入并校验：'+str(result)))
