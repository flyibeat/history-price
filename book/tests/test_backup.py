import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TransactionTestCase
from book.backup import snapshot
from book.models import Purchase
from book.service import notebook

class SafeSnapshot(TransactionTestCase):
    def test_backup_and_restore_with_original_orders_and_account(self):
        u=get_user_model().objects.create_user('backup-reader');c=notebook(u).categories.first();Purchase.objects.create(category=c,date='2025-01-01',channel='样例',cents=2400,spec={'packs':24,'sheets':100,'grams':None},unit='hundred',quantity='24')
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/'source.db';bak=Path(d)/'backup.db';restore=Path(d)/'restored.db'
            with closing(sqlite3.connect(src)) as target:connection.connection.backup(target)
            snapshot(src,bak);snapshot(bak,restore)
            with closing(sqlite3.connect(restore)) as db:
                self.assertEqual(db.execute('SELECT cents, unit, quantity FROM book_purchase').fetchall(),[(2400,'hundred','24')])
                self.assertEqual(db.execute('SELECT username FROM auth_user').fetchall(),[('backup-reader',)])
            original=bak.read_bytes()
            with self.assertRaises(ValueError):snapshot(src,bak)
            self.assertEqual(bak.read_bytes(),original)
    def test_reject_other_database(self):
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/'other.db';dest=Path(d)/'result.db'
            with closing(sqlite3.connect(src)) as db:db.execute('CREATE TABLE unrelated(id)')
            with self.assertRaises(ValueError):snapshot(src,dest)
            self.assertFalse(dest.exists())
