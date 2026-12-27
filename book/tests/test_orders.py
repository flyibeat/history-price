from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.utils import timezone

from book.models import Purchase
from book.service import notebook


class OrderPages(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("ledger-user")
        cls.paper, cls.roll, cls.soap, cls.soft = notebook(cls.user).categories.all()
        cls.other = notebook(get_user_model().objects.create_user("neighbour")).categories.first()

    def setUp(self):
        self.client.force_login(self.user)

    def add(self, cat=None, **overrides):
        row = dict(date="2025-10-02", channel="超市", promo="日常", product="原木",
                   cents=500, unit="sheet", quantity="500", spec={})
        row.update(overrides)
        return Purchase.objects.create(category=cat or self.paper, **row)

    def query(self, **params):
        response = self.client.get("/api/orders/", params)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def test_preview_three_newest_without_losing_old_selected_minimum_or_statistics(self):
        old = self.add(date="2024-01-01", cents=99)
        pick = self.add(date="2024-01-02")
        latest = [self.add(cents=600+i).pk for i in range(5)]
        data = self.client.get(f"/api/history/{self.paper.pk}/", {"preview": 1, "pick": pick.pk}).json()
        self.assertEqual([r["id"] for r in data["rows"]], latest[-3:])
        self.assertCountEqual([r["id"] for r in data["pinned"]], [old.pk, pick.pk])
        self.assertEqual((data["low"], len(data["points"]), data["total"]), (old.pk, 7, 7))

    def test_page_login_owner_scope_choices_trash_and_archived(self):
        self.assertEqual(Client().get("/orders/").status_code, 302)
        self.assertEqual(Client().get("/api/orders/").status_code, 401)
        self.assertEqual(self.client.get("/orders/").status_code, 200)
        self.add(self.other, channel="旁人", product="别人的商品")
        self.add(deleted_at=timezone.now(), channel="已删")
        self.add()
        self.roll.archived = True
        self.roll.save(update_fields=["archived"])
        self.add(self.roll, channel="街角店", product="卷纸", unit="roll", quantity="2")
        response = self.client.get("/api/orders/", {"category":self.other.pk})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.client.post("/api/orders/").status_code, 405)
        all_rows = self.query(choices=1)
        self.assertEqual(all_rows["total"], 2)
        self.assertCountEqual(all_rows["channels"], ["超市", "街角店"])
        self.assertCountEqual(all_rows["products"], ["卷纸", "原木"])
        subset = self.query(category=self.roll.pk, choices=1)
        self.assertTrue(subset["rows"][0]["archived"])
        self.assertEqual(subset["channels"], ["街角店"])

    def test_filters_original_values_and_date_order(self):
        self.add(product="家庭抽纸", date="2025-11-11", promo="双十一", spec={"packs":5,"sheets":100})
        self.add(date="2025-12-01", promo="双十一")
        self.add(channel="网店", date="2025-11-11", promo="双十一")
        self.add(product="家庭抽纸", date="2025-11-10", promo="双十一")
        p = self.query(category=self.paper.pk, channel="超市", product="家庭", promo="双十一",
                       **{"from":"2025-11-11", "to":"2025-11-11"})
        self.assertEqual(p["total"], 1)
        row = p["rows"][0]
        self.assertEqual((row["original_price"],row["packaging"]), ("0.0100", "5 包 × 100 抽"))
        self.assertEqual(self.query(sort="date")["rows"][0]["date"], "2025-11-10")
        self.assertEqual(self.query()["rows"][0]["date"], "2025-12-01")
        self.assertEqual(self.query(product="没有的商品")["total"], 0)

    def test_exact_price_across_pages_estimates_and_unconvertible_last(self):
        cheaper = self.add(cents=100, unit="kilo", quantity="3")
        other = self.add(self.soap, cents=100, unit="liter", quantity="2.99")
        for i in range(22):
            self.add(self.soap, cents=200+i, unit="gram", quantity="1000")
        missing = self.add(unit="roll", cents=1)
        low = self.query(sort="price", unit="kilo")
        self.assertEqual([r["id"] for r in low["rows"][:2]], [cheaper.pk, other.pk])
        self.assertEqual([r["price"] for r in low["rows"][:2]], ["0.33", "0.33"])
        self.assertTrue(low["rows"][1]["estimated"])
        for order in ("price", "-price"):
            last = self.query(sort=order, unit="kilo", page=2)["rows"][-1]
            self.assertEqual((last["id"],last["price"],last["entry_unit"]), (missing.pk,None,"roll"))
        self.assertEqual(self.query(sort="-price",unit="kilo")["rows"][0]["price"], "2.21")
        self.assertEqual(self.query(sort="amount")["rows"][0]["id"],missing.pk)
        self.assertEqual(self.query(sort="-amount")["rows"][0]["amount"],"2.21")

    def test_pagination_order_and_invalid_parameters(self):
        ids = [self.add().pk for _ in range(105)]
        for size in (20,50,100):
            first = self.query(size=size)
            self.assertEqual(len(first["rows"]), size)
            last = self.query(size=size,page=999)
            self.assertEqual(last["page"], first["pages"])
            self.assertEqual(last["rows"][-1]["id"], ids[0])
        for params in ({"sort":"bad"},{"page":"-2"},{"size":"0"},{"size":"200"},{"category":"x"},
                       {"unit":"bad"},{"from":"2026-01-02","to":"2026-01-01"}):
            self.assertEqual(self.client.get("/api/orders/", params).status_code, 400)
