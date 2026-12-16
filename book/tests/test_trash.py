"""Recoverable orders stay outside all live purchase queries and retain their own identity."""
from datetime import date, timedelta
import uuid

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TransactionTestCase
from django.utils import timezone

from book import service
from book.models import Category, Purchase


class OrderTrash(TransactionTestCase):
    def setUp(self):
        service._minima.clear()
        self.addCleanup(service._minima.clear)
        self.owner = get_user_model().objects.create_user("reader")
        self.client.force_login(self.owner)
        self.cat = service.notebook(self.owner).categories.first()
        self.key = self.cat.pk
        self.entry = dict(amount="12.00", unit="hundred", quantity="24", channel="原店",
                          date="2024-11-11", promo="旧活动", product="原商品",
                          spec={"packs": 24, "sheets": 100}, request_id=str(uuid.uuid4()))
        self.buy = f"/api/buy/{self.key}/"
        self.pk = self.post(self.buy, **self.entry).json()["id"]
        self.item = f"{self.buy}{self.pk}/"
        self.trash = f"/api/trash/{self.key}/{self.pk}/"
        self.quote = f"/api/quote/{self.key}/"
        self.history = f"/api/history/{self.key}/"

    def post(self, url, **body):
        return self.client.post(url, body, content_type="application/json")

    def remove(self, version=1):
        result = self.post(self.item, action="delete", confirm=True, version=version)
        self.assertEqual(result.status_code, 200, result.content)
        self.assertTrue(result.json()["trashed"])
        return result.json()["version"]

    def category(self, action, **data):
        self.cat.refresh_from_db()
        return self.post(f"/api/category/{self.key}/", action=action, version=self.cat.version, **data)

    def counts(self):
        categories = self.client.get("/api/state/").json()["categories"]
        category = next(row for row in categories if row["id"] == self.key)
        return category["count"], category["trash_count"]

    def test_history_filters_quotes_export_and_cached_minimum_follow_recovery(self):
        other = dict(self.entry, amount="24", promo="新活动", channel="新店", request_id=str(uuid.uuid4()))
        other_pk = self.post(self.buy, **other).json()["id"]
        before = self.client.get(self.history).json()
        self.assertEqual(before["low"], self.pk)
        self.assertEqual(self.post(self.quote, **other).json()["minimum"], "0.0050")
        ver = self.remove()
        self.assertEqual(self.counts(), (1, 1))
        after = self.client.get(self.history, {"pick": self.pk}).json()
        self.assertEqual((after["total"], after["comparable"], after["low"]), (1, 1, other_pk))
        self.assertEqual(after["pinned"], [])
        self.assertEqual([row["id"] for row in after["points"]], [other_pk])
        self.assertEqual((after["channels"], after["promos"]), (["新店"], ["新活动"]))
        self.assertEqual(self.client.get(self.history, {"channel":"原店"}).json()["total"], 0)
        self.assertEqual(self.client.get(self.history, {"record":self.pk, "revision":after["revision"]}).json()["rows"], [])
        self.assertEqual(self.post(self.quote, **other).json()["minimum"], "0.0100")
        self.assertNotContains(self.client.get("/export.csv"), "原店")
        self.assertContains(self.client.get("/export.csv"), "新店")
        result = self.post(self.trash, action="restore", version=ver)
        self.assertTrue(result.json()["restored"])
        self.assertEqual(self.counts(), (2, 0))
        self.assertEqual(self.post(self.quote, **other).json()["minimum"], "0.0050")
        self.assertEqual(self.client.get(self.history).json()["low"], self.pk)
        self.assertContains(self.client.get("/export.csv"), "原店")

    def test_restore_preserves_legacy_measurements_and_original_entry(self):
        Purchase.objects.filter(pk=self.pk).update(legacy_quantities={"packs":"24", "sheets":"2400"})
        original = Purchase.objects.values().get()
        self.remove()
        Purchase.objects.update(deleted_at=timezone.now()-timedelta(days=3650))
        data = self.client.get("/api/trash/").json()
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["rows"][0]["date"], "2024-11-11")
        self.assertIn("24 百抽", data["rows"][0]["summary"])
        self.assertNotIn("entry_key", data["rows"][0])
        self.assertEqual(self.client.get(self.history, {"unit":"pack"}).json()["rows"], [])
        self.assertEqual(self.post(self.trash, action="restore", version=2).status_code, 200)
        self.assertEqual(Purchase.objects.values().get(), {**original, "version":3})
        self.assertEqual(self.client.get(self.history, {"unit":"pack"}).json()["rows"][0]["price"], "0.50")

    def test_replay_and_stale_tabs_cannot_restore_or_purge_another_generation(self):
        self.assertEqual(self.post(self.trash, action="purge", confirm=True, version=1).status_code, 404)
        version = self.remove()
        self.assertEqual(self.post(self.buy, **self.entry).status_code, 409)
        self.assertEqual(self.post(self.item, action="update", version=version, **self.entry).status_code, 404)
        self.assertEqual(self.post(self.quote, edit_id=self.pk, version=version, **self.entry).status_code, 404)
        self.assertEqual(self.post(self.item, action="delete", version=version, confirm=True).status_code, 404)
        self.assertEqual(self.post(self.trash, action="restore", version=1).status_code, 409)
        self.assertEqual(self.post(self.trash, action="restore", version=version).status_code, 200)
        self.assertTrue(self.post(self.buy, **self.entry).json()["replayed"])
        self.assertEqual(self.post(self.item, action="delete", version=1, confirm=True).status_code, 409)
        current = self.remove(3)
        self.assertEqual(self.post(self.trash, action="purge", version=version, confirm=True).status_code, 409)
        for value in (None, 1, "true", False):
            self.assertEqual(self.post(self.trash, action="purge", version=current, confirm=value).status_code, 400)
        self.assertEqual(Purchase.objects.trashed().count(), 1)
        self.assertEqual(self.post(self.trash, action="purge", version=current, confirm=True).status_code, 200)
        self.assertFalse(Purchase.objects.exists())
        self.assertEqual(self.post(self.trash, action="restore", version=current).status_code, 404)

    def test_trash_is_private_to_owner_and_original_category(self):
        self.remove()
        other = Client()
        self.assertEqual(other.get("/api/trash/").status_code, 401)
        other.force_login(get_user_model().objects.create_superuser("other"))
        self.assertEqual(other.get("/api/trash/").json()["total"], 0)
        self.assertEqual(other.get(self.trash).status_code, 405)
        for op in ("restore", "purge"):
            data = dict(action=op, version=2, confirm=True)
            self.assertEqual(other.post(self.trash, data, content_type="application/json").status_code, 404)
            wrong = self.cat.book.categories.last().pk
            self.assertEqual(self.post(f"/api/trash/{wrong}/{self.pk}/", **data).status_code, 404)
        protected = Client(enforce_csrf_checks=True)
        protected.force_login(self.owner)
        self.assertEqual(protected.post(self.trash, {"action":"restore", "version":2}, content_type="application/json").status_code, 403)
        self.assertTrue(Purchase.objects.trashed().exists())

    def test_archived_category_with_only_trash_requires_count_and_typed_name(self):
        self.remove()
        self.assertEqual(self.category("archive").status_code, 200)
        self.assertTrue(self.client.get("/api/trash/").json()["rows"][0]["archived"])
        self.assertEqual(self.counts(), (0, 1))
        for action in ("restore", "purge"):
            self.assertEqual(self.post(self.trash, action=action, version=2, confirm=True).status_code, 409)
        data = dict(count=0, confirm=True)
        self.assertEqual(self.category("purge", **data).status_code, 409)
        for count in (0, 2, True):
            self.assertEqual(self.category("purge", **data, trash_count=count, typed_name=self.cat.name).status_code, 409)
        self.assertEqual(self.category("purge", **data, trash_count=1, typed_name="").status_code, 400)
        self.assertTrue(Purchase.objects.trashed().exists())
        self.assertEqual(self.category("purge", **data, trash_count=1, typed_name=self.cat.name).status_code, 200)
        self.assertFalse(Category.objects.filter(pk=self.key).exists())
        self.assertFalse(Purchase.objects.exists())

    def test_renaming_then_unarchiving_keeps_an_order_recoverable(self):
        self.remove()
        self.category("rename", name="面巾纸")
        self.category("archive")
        self.category("restore")
        self.assertEqual(self.client.get("/api/trash/").json()["rows"][0]["category_name"], "面巾纸")
        self.assertEqual(self.post(self.trash, action="restore", version=2).status_code, 200)
        self.assertEqual(Purchase.objects.live().get().category_id, self.key)

    def test_paging_is_stable_for_identical_deletion_times(self):
        stamp = timezone.now()
        Purchase.objects.bulk_create([Purchase(category=self.cat, channel="甲", date=date(2026,1,1),
            unit="sheet", quantity="12", cents=100, spec={}, deleted_at=stamp) for _ in range(52)])
        first = self.client.get("/api/trash/").json()
        second = self.client.get("/api/trash/?page=2").json()
        self.assertEqual((first["total"], first["pages"], len(first["rows"]), len(second["rows"])), (52,2,50,2))
        ids = [row["id"] for row in first["rows"]+second["rows"]]
        self.assertEqual(ids, sorted(set(ids), reverse=True))
        self.assertEqual(self.client.get("/api/trash/?page=invalid").status_code, 400)

    def test_downgrade_cannot_silently_restore_hidden_records(self):
        self.remove()
        with self.assertRaisesRegex(RuntimeError, "回收站仍有订单"):
            call_command("migrate", "book", "0003", interactive=False, verbosity=0)
        self.assertTrue(Purchase.objects.trashed().exists())

    def test_snapshot_rejects_missing_or_invalid_deletion_state(self):
        import sqlite3
        import tempfile
        from contextlib import closing
        from pathlib import Path
        from django.db import connection
        from book.backup import snapshot

        self.remove()
        with tempfile.TemporaryDirectory() as folder:
            for i, sql in enumerate(("UPDATE book_purchase SET deleted_at='not-a-date'",
                                     "DELETE FROM django_migrations WHERE name='0004_purchase_trash'",
                                     "ALTER TABLE book_purchase RENAME COLUMN deleted_at TO unknown_state")):
                with self.subTest(sql=sql):
                    original = Path(folder) / f"bad-{i}.sqlite3"
                    target = Path(folder) / "copy.sqlite3"
                    with closing(sqlite3.connect(original)) as db:
                        connection.connection.backup(db)
                        db.execute(sql)
                        db.commit()
                    with self.assertRaises(ValueError):
                        snapshot(original, target)
                    self.assertFalse(target.exists())
