"""Console-only owner password recovery for a source deployment."""
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from book.recovery import RecoveryError, run


class Command(BaseCommand):
    help = "在本机终端交互输入新密码，重置已启用的管理员账号；不改动账本和其他账号。"

    def handle(self, **options):
        root = Path(settings.DATA_DIR)
        if not root.is_dir():
            raise CommandError("未找到数据目录：" + str(root) + "。请核对 PRICEBOOK_DATA_DIR。")
        try:
            code = run(root, output=self.stdout)
        except RecoveryError as error:
            raise CommandError(str(error)) from error
        if code:
            raise CommandError("密码未修改。")
        return None
