from fractions import Fraction
from unittest.mock import patch
import uuid

from django.contrib.auth import get_user_model
from django.test import TestCase, TransactionTestCase

from book import pricing, service
from book.models import Purchase
from book.service import notebook


class StabilityTests(TestCase):
    def setUp(self):
        user=get_user_model().objects.create_user("buyer")
        self.client.force_login(user)
        self.cat=notebook(user).categories.first()
        self.buy=f"/api/buy/{self.cat.pk}/"
        self.quote=f"/api/quote/{self.cat.pk}/"
        self.history=f"/api/history/{self.cat.pk}/"
        self.data=dict(request_id=str(uuid.uuid4()),date="2026-02-02",channel="甲",
                       amount="24",unit="hundred",quantity="24",spec={"packs":24,"sheets":100})

    def post(self,url,**data):
        return self.client.post(url,{**self.data,**data},content_type="application/json")

    def test_revision_and_price_follow_only_committed_writes(self):
        def read():return self.client.get(self.history).json()
        before=read()["revision"]
        pk=self.post(self.buy).json()["id"]
        current=read()["revision"]
        self.assertGreater(current,before)
        self.assertTrue(self.post(self.buy).json()["replayed"])
        self.assertEqual(read()["revision"],current)
        url=f"{self.buy}{pk}/"
        self.post(url,action="update",version=1,amount="12")
        quote=self.post(self.quote).json()
        self.assertEqual((quote["revision"],quote["minimum"]),(current+1,"0.0050"))
        self.assertEqual(self.post(url,action="update",version=1).status_code,409)
        self.assertEqual(read()["revision"],current+1)
        self.post(url,action="delete",confirm=True,version=2)
        self.assertIsNone(self.post(self.quote).json()["minimum"])
        self.assertEqual(read()["revision"],current+2)

    def test_preview_applies_only_the_original_orders_unchanged_dimensions(self):
        pk=self.post(self.buy).json()["id"]
        Purchase.objects.filter(pk=pk).update(legacy_quantities={"sheets":"2400","packs":"24"})
        url=self.quote+"?unit=pack"
        args=dict(edit_id=pk,version=1,amount="21.60")
        self.assertEqual(self.post(url,**args).json()["price"],"0.90")
        for delta in ({"quantity":"12"},{"unit":"sheet"},{"spec":{"packs":12}}):
            self.assertIsNone(self.post(url,**args,**delta).json()["price"])
        self.assertEqual(self.post(url,edit_id=pk,version=2).status_code,409)
        other=self.cat.book.categories.last()
        self.assertEqual(self.post(f"/api/quote/{other.pk}/",**args).status_code,404)
        self.assertIsNone(self.post(url,legacy_quantities={"packs":"24"}).json()["price"])
        self.assertEqual(Purchase.objects.get().version,1)

    def test_invalid_entry_does_not_scan_history(self):
        self.post(self.buy)
        with patch("book.pricing.rate_for",side_effect=AssertionError("unexpected price calculation")):
            for args in ({"quantity":""},{"amount":"-1"},{"spec":{"packs":0}}):
                self.assertEqual(self.post(self.quote,**args).status_code,400)

    def test_nonzero_is_never_displayed_as_free(self):
        self.assertEqual(pricing.fixed(Fraction(1,300000000),4),"小于 0.00000001")
        self.assertEqual(pricing.fixed(Fraction(1,200000000),4),"0.00000001")
        self.assertEqual(pricing.fixed(Fraction(0),4),"0.0000")


class CachedHistory(TransactionTestCase):
    def setUp(self):
        service._minima.clear()
        self.addCleanup(service._minima.clear)
        user=get_user_model().objects.create_user("viewer")
        self.client.force_login(user)
        self.cat=notebook(user).categories.first()
        self.history=f"/api/history/{self.cat.pk}/"
        self.quote=f"/api/quote/{self.cat.pk}/"
        self.buy=f"/api/buy/{self.cat.pk}/"
        self.data=dict(unit="sheet",quantity="100",amount="2",channel="甲",date="2026-02-02")

    def post(self,url,**kwargs):
        return self.client.post(url,{**self.data,**kwargs},content_type="application/json").json()

    def test_pages_pin_old_minimum_and_exclude_incompatible_prices(self):
        entries=[Purchase(category=self.cat,unit="sheet",quantity="100",spec={},
                          cents=100+i,date="2025-01-01",channel="甲") for i in range(55)]
        entries[1].unit="liter"
        Purchase.objects.bulk_create(entries)
        first=self.client.get(self.history,{"pick":entries[1].pk}).json()
        self.assertEqual((first["total"],len(first["points"]),len(first["rows"])),(55,54,50))
        self.assertEqual(first["low"],entries[0].pk)
        self.assertEqual([r["id"] for r in first["pinned"]],[entries[0].pk,entries[1].pk])
        self.assertNotIn("spec",first["points"][0])
        args=dict(revision=first["revision"])
        with patch.object(service, "scan", side_effect=AssertionError("repeat scan")):
            second=self.client.get(self.history,dict(args,offset=50)).json()
            row=self.client.get(self.history,dict(args,record=entries[3].pk)).json()
            self.assertEqual(self.post(self.quote)["minimum"],"0.0100")
        self.assertNotIn("points",second)
        self.assertEqual(len(second["rows"]),5)
        self.assertIsNone(second["rows"][1]["price"])
        self.assertEqual(row["rows"],[second["rows"][3]])
        filtered=self.client.get(self.history,dict(args,record=entries[3].pk,channel="乙")).json()
        self.assertEqual(filtered["rows"],[])
        self.post(self.buy, request_id=str(uuid.uuid4()))
        self.assertEqual(self.client.get(self.history,dict(args,offset=50)).status_code,409)

    def test_cache_is_scoped_and_invalidated_after_write_edit_and_delete(self):
        self.assertIsNone(self.post(self.quote)["minimum"])
        pk=self.post(self.buy,request_id=str(uuid.uuid4()))["id"]
        url=f"{self.buy}{pk}/"
        self.assertEqual(self.post(self.quote)["minimum"],"0.0200")
        self.assertEqual(self.post(self.quote+"?unit=hundred")["minimum"],"2.00")
        self.assertIsNone(self.post(self.quote+"?channel=乙")["minimum"])
        self.assertIsNone(self.post(self.quote+"?from=2026-02-03")["minimum"])
        self.assertIsNone(self.post(self.quote+"?product=其他")["minimum"])
        self.post(url,action="update",version=1,amount="1")
        self.assertEqual(self.post(self.quote)["minimum"],"0.0100")
        self.post(url,action="delete",version=2,confirm=True)
        self.assertIsNone(self.post(self.quote)["minimum"])

    def test_stale_snapshot_is_not_cached(self):
        self.post(self.buy,request_id=str(uuid.uuid4()))
        with self.assertRaises(service.StaleHistory):
            service.history(self.cat,{})
