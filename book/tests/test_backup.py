import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TransactionTestCase
from book.backup import manual_snapshot, snapshot, snapshot_list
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
    def test_snapshot_roundtrip_with_optional_fields_blank(self):
        user = get_user_model().objects.create_user("empty-metadata")
        Purchase.objects.create(category=notebook(user).categories.first(), date="2026-03-05",
                                channel="", product="", cents=1800, unit="jin", quantity="3", spec={})
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, saved, restored = (root / name for name in ("source.db", "backup.db", "restored.db"))
            with closing(sqlite3.connect(source)) as target:
                connection.connection.backup(target)
            snapshot(source, saved)
            snapshot(saved, restored)
            with closing(sqlite3.connect(restored)) as db:
                row = db.execute("SELECT channel, promo, product, unit, quantity FROM book_purchase").fetchone()
                self.assertEqual(row, ("", "无活动", "", "jin", "3"))

    def test_browser_snapshots_are_valid_new_files_and_only_metadata_is_listed(self):
        owner = get_user_model().objects.create_user("fixture")
        notebook(owner)
        with tempfile.TemporaryDirectory() as root:
            src = Path(root).resolve() / "ledger.sqlite3"
            with closing(sqlite3.connect(src)) as target:
                connection.connection.backup(target)
            self.assertEqual(snapshot_list(src), [])
            first = manual_snapshot(src)
            second = manual_snapshot(src)
            self.assertNotEqual(first, second)
            with closing(sqlite3.connect(first)) as check:
                self.assertEqual(check.execute("SELECT username FROM auth_user").fetchall(), [("fixture",)])
            (first.parent / "unrelated.sqlite3").touch()
            (first.parent / "before-upgrade-20250101T122415Z-1234cdef.sqlite3").write_bytes(first.read_bytes())
            items = snapshot_list(src)
            self.assertCountEqual([row["kind"] for row in items], ["手动备份", "手动备份", "升级前"])
            for row in items:
                self.assertEqual(set(row), {"kind", "time", "size"})
                self.assertEqual(row["size"], first.stat().st_size)
            with self.assertRaises(ValueError):
                manual_snapshot(first)
            self.assertEqual(len(snapshot_list(src)), 3)

    def test_reject_other_database(self):
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/'other.db';dest=Path(d)/'result.db'
            with closing(sqlite3.connect(src)) as db:db.execute('CREATE TABLE unrelated(id)')
            with self.assertRaises(ValueError):snapshot(src,dest)
            self.assertFalse(dest.exists())

    def test_incomplete_or_inconsistent_snapshots_are_not_restorable(self):
        owner=get_user_model().objects.create_user("sample")
        c=notebook(owner).categories.first()
        Purchase.objects.create(category=c,date="2026-01-01",channel="店",cents=1200,spec={},unit="sheet",quantity="24")
        cases=["DROP TABLE book_installation", "ALTER TABLE book_purchase DROP COLUMN quantity",
               "DELETE FROM django_migrations WHERE app='book' AND name='0002_installation'",
               "UPDATE book_purchase SET quantity='0'", "UPDATE book_purchase SET unit='unknown'",
               "UPDATE book_purchase SET legacy_quantities='[]'", "UPDATE book_purchase SET category_id=-1",
               "UPDATE book_purchase SET spec='null'", "DROP TABLE django_session"]
        with tempfile.TemporaryDirectory() as d:
            for i,sql in enumerate(cases):
                with self.subTest(sql=sql):
                    src=Path(d)/f"src-{i}.db"; target=Path(d)/"new.db"
                    with closing(sqlite3.connect(src)) as db:
                        connection.connection.backup(db)
                        db.execute(sql);db.commit()
                    with self.assertRaises(ValueError):snapshot(src,target)
                    self.assertFalse(target.exists())
