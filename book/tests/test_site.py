import csv
import io
import secrets
import uuid
from django.contrib.auth import get_user_model
from django.test import TestCase,Client
from book.models import Category,Purchase
from book import service
from pricebook import __version__


class LedgerAPI(TestCase):
    @classmethod
    def setUpTestData(cls):
        U=get_user_model();cls.a=U.objects.create_user('reader-a');cls.b=U.objects.create_user('reader-b')
    def setUp(self):
        self.client.force_login(self.a);self.categories=self.client.get('/api/state/').json()['categories'];self.c=self.categories[0];self.k=self.c['id']
    def post(self,url,b,client=None):return (client or self.client).post(url,b,content_type='application/json')
    def buy(self,amount='24.00',packs=24,sheets=100,**kw):
        data=dict(request_id=str(uuid.uuid4()),date='2025-11-11',channel='示例店',promo='双十一',product='家庭装',amount=amount,unit='hundred',quantity=str(packs*sheets/100),spec=dict(packs=packs,sheets=sheets));data.update(kw)
        r=self.post(f'/api/buy/{self.k}/',data);self.assertEqual(r.status_code,201,r.content);return r.json()['id']
    def mut(self,key,action,**kwargs):
        c=Category.objects.get(pk=key);return self.post(f'/api/category/{key}/',{'action':action,'version':c.version,**kwargs})
    def hist(self,query=''):return self.client.get(f'/api/history/{self.k}/'+query).json()
    def test_home_shows_current_version(self):
        self.assertContains(self.client.get('/'), f'个人日用品比价<span class="app-version">v{__version__}</span>')
    def test_new_book_is_empty_and_persistent(self):
        self.assertEqual([c['name'] for c in self.categories],['抽纸','卷纸','洗衣液','柔顺剂']);self.assertFalse(Purchase.objects.exists());self.buy();self.client.logout();self.client.force_login(self.a);self.assertEqual(self.hist()['total'],1)
    def test_quotes_never_write(self):
        self.buy();q=self.post(f'/api/quote/{self.k}/?unit=hundred',{'amount':'17.10','unit':'hundred','quantity':'18','spec':{'packs':24,'sheets':75}});self.assertEqual((q.json()['price'],q.json()['cap']),('0.95','18.00'));self.assertEqual(self.hist()['total'],1);self.buy('17.10',24,75);h=self.hist('?unit=hundred');self.assertEqual((h['comparable'],next(r['price'] for r in h['rows'] if r['id']==h['low'])),(2,'0.95'))
    def test_missing_specs_remain_in_editable_list(self):
        self.buy();h=self.hist('?unit=gram');self.assertEqual((h['total'],h['comparable'],h['low']),(1,0,None));self.assertIsNone(h['rows'][0]['price']);self.assertEqual(h['rows'][0]['amount'],'24.00')
    def test_optional_purchase_metadata_and_channel_filters(self):
        url = f"/api/buy/{self.k}/"
        data = dict(request_id=str(uuid.uuid4()), date="2026-03-05", unit="jin",
                    quantity="3", amount="18.00", spec={})
        saved = self.post(url, data)
        self.assertEqual(saved.status_code, 201)
        pk = saved.json()["id"]
        replay = self.post(url, dict(data, channel="  ", promo=" ", product=""))
        self.assertTrue(replay.json()["replayed"])
        row = self.hist("?unit=jin")["rows"][0]
        self.assertEqual((row["channel"], row["promo"], row["product"], row["price"]),
                         ("", "无活动", "", "6.00"))
        self.assertEqual(self.hist()["channels"], [])
        self.buy(channel="自填店铺", product="其他商品")
        self.assertEqual(self.hist()["channels"], ["自填店铺"])
        self.assertEqual(self.hist("?channel=自填店铺")["total"], 1)
        listing = self.client.get("/api/orders/", {"choices": 1}).json()
        self.assertEqual((listing["total"], listing["channels"]), (2, ["自填店铺"]))
        self.assertEqual(next(r for r in listing["rows"] if r["id"]==pk)["channel"], "")
        edit = dict(data, action="update", version=1, channel="  随便取的店名  ", promo="大促", product="鲜果")
        self.assertEqual(self.post(f"{url}{pk}/", edit).status_code, 200)
        self.assertEqual(Purchase.objects.get(pk=pk).channel, "随便取的店名")
        edit.update(version=2, channel="", promo="", product="")
        self.assertEqual(self.post(f"{url}{pk}/", edit).status_code, 200)
        exported = self.client.get("/export.csv").content.decode("utf-8-sig")
        rows = list(csv.DictReader(io.StringIO(exported)))
        last = next(r for r in rows if r["购买日期"]==data["date"])
        self.assertEqual((last["渠道"], last["活动"], last["商品"]), ("", "无活动", ""))

    def test_optional_channel_does_not_disable_purchase_validation(self):
        data = dict(request_id=str(uuid.uuid4()), date="2026-03-05", unit="jin",
                    quantity="3", amount="18.00", spec={})
        for change in ({"date":""}, {"amount":""}, {"quantity":"0"}, {"channel":None},
                       {"channel":"店"*51}, {"channel":"店名\n"}, {"promo":"字"*51}, {"product":"字"*81}):
            with self.subTest(change=change):
                self.assertEqual(self.post(f"/api/buy/{self.k}/", {**data,**change}).status_code, 400)
        self.assertFalse(Purchase.objects.exists())

    def test_scoped_statistics_and_suggestions(self):
        self.buy("12", quantity="3", product="原包装", date="2025-01-02")
        self.buy("10", quantity="1", product="新包装", date="2025-01-02")
        self.buy("1", unit="pack", product="新包装", date="2025-01-03")
        self.buy("15", quantity="1", product="其他", channel="乙店", date="2025-01-04")
        h = self.hist("?unit=hundred&channel=示例店")
        self.assertEqual((h["total"], h["comparable"]), (3, 2))
        self.assertCountEqual(h["products"], ["原包装", "新包装", "其他"])
        stats = h["stats"]
        self.assertEqual([stats[k]["price"] for k in ("average", "latest", "highest")], ["7.00", "10.00", "10.00"])
        trial = dict(amount="5", unit="hundred", quantity="1", spec={})
        q = self.post(f"/api/quote/{self.k}/?channel=示例店&unit=hundred", trial).json()
        self.assertIn("比平均便宜 2.00 元/百抽（28.6%）", q["versus_average"])
        self.assertIn("比上次购买便宜 5.00 元/百抽（50%）", q["versus_latest"])
        self.assertEqual(self.hist("?unit=hundred&channel=示例店")["stats"], stats)
        self.assertIsNone(self.hist("?unit=liter")["stats"])
        self.assertEqual(self.hist("?unit=hundred")["stats"]["highest"]["price"], "15.00")
        self.client.force_login(self.b)
        self.assertEqual(self.client.get(f"/api/history/{self.k}/").status_code, 404)

    def test_statistics_before_rounding_and_zero_reference(self):
        self.buy("0", quantity="1", date="2025-01-02")
        trial = dict(amount="2", unit="hundred", quantity="1", spec={})
        q = self.post(f"/api/quote/{self.k}/?unit=hundred", trial).json()
        self.assertNotIn("%", q["versus_latest"])
        self.assertNotIn("%", q["versus_average"])
        self.buy("1", quantity="3", date="2025-01-03")
        self.assertEqual(self.hist("?unit=hundred")["stats"]["average"]["price"], "0.17")
        self.buy("1", quantity="3", unit="liter", date="2025-01-04")
        h = self.hist("?unit=kilo")
        self.assertTrue(h["stats"]["average"]["estimated"])
        self.assertTrue(h["stats"]["latest"]["estimated"])
        q = self.post(f"/api/quote/{self.k}/?unit=kilo", dict(trial, unit="kilo")).json()
        self.assertIn("估算", q["versus_average"])
        self.assertIn("估算", q["versus_latest"])

    def test_scope_filters_and_dates(self):
        self.buy();self.buy('18',promo='无活动',channel='另店',product='旅行装',date='2025-12-01');self.assertEqual(self.hist('?from=2025-12-01&to=2025-12-31&product=旅行&channel=另店')['total'],1);self.assertEqual(self.hist('?promo=618')['total'],0);self.assertEqual(self.client.get(f'/api/history/{self.k}/?from=2025-12-01&to=2025-01-01').status_code,400)
    def test_equal_liquid_minimum_prefers_measured_source(self):
        k=self.categories[2]['id'];base=dict(date='2025-01-01',channel='店',amount='10.00')
        for m in ('L','kg'):self.assertEqual(self.post(f'/api/buy/{k}/',dict(base,request_id=str(uuid.uuid4()),unit='liter' if m=='L' else 'kilo',quantity='1',spec={'bottles':1,'per':1,'measure':m})).status_code,201)
        for unit in ('kilo','liter'):
            h=self.client.get(f'/api/history/{k}/?unit='+unit).json();self.assertEqual((h['total'],h['estimates']), (2,1));self.assertTrue(all(r['lowest'] for r in h['rows']));self.assertFalse(next(r for r in h['rows'] if r['id']==h['low'])['estimated'])
    def test_repeat_submission_and_stale_edits(self):
        b=dict(request_id=str(uuid.uuid4()),date='2025-01-02',channel='店',amount='10',unit='hundred',quantity='1',spec={'packs':2,'sheets':50});url=f'/api/buy/{self.k}/';a=self.post(url,b);again=self.post(url,b);self.assertEqual((a.status_code,again.status_code,Purchase.objects.count()),(201,200,1));self.assertEqual(self.post(url,dict(b,amount='11')).status_code,409)
        pk=a.json()['id'];edit=dict(b,action='update',version=1,amount='9');self.assertEqual(self.post(url+f'{pk}/',edit).status_code,200);self.assertEqual(self.post(url+f'{pk}/',edit).status_code,409);self.assertEqual(self.post(url+f'{pk}/',{'action':'delete','version':2}).status_code,400);self.assertEqual(self.post(url+f'{pk}/',{'action':'delete','confirm':True,'version':2}).status_code,200)
    def test_two_stage_delete(self):
        self.buy();self.assertEqual(self.mut(self.k,'purge',confirm=True,count=1,typed_name='抽纸').status_code,409);self.assertEqual(self.mut(self.k,'rename',name='面巾纸').status_code,200);self.mut(self.k,'archive');self.assertEqual(self.hist()['total'],1)
        self.assertEqual(self.post(f'/api/quote/{self.k}/',{}).status_code,409);self.assertEqual(self.post(f'/api/buy/{self.k}/',{'request_id':str(uuid.uuid4())}).status_code,409);self.assertEqual(self.mut(self.k,'restore').status_code,200);self.mut(self.k,'archive');self.assertEqual(self.mut(self.k,'purge',confirm=True,count=0,typed_name='面巾纸').status_code,409)
        for n in ('面巾纸 ','抽纸',''):self.assertEqual(self.mut(self.k,'purge',confirm=True,count=1,typed_name=n).status_code,400)
        self.assertEqual(self.mut(self.k,'purge',confirm=True,count=1,typed_name='面巾纸').json()['purchases'],1);self.assertFalse(Purchase.objects.exists());self.assertEqual(len(self.client.get('/api/state/').json()['categories']),3)
    def test_purge_all_does_not_reseed(self):
        for c in self.categories:self.mut(c['id'],'archive');self.assertEqual(self.mut(c['id'],'purge',confirm=True,count=0).status_code,200)
        self.assertEqual(self.client.get('/api/state/').json()['categories'],[]);self.assertEqual(self.post('/api/categories/',{'name':'新起点','template':'piece'}).status_code,201)
    def test_name_validation(self):
        self.assertEqual(self.post('/api/categories/',{'name':'  抽纸 ','template':'paper'}).status_code,409);self.mut(self.k,'archive');self.assertEqual(self.post('/api/categories/',{'name':'抽纸','template':'piece'}).status_code,409)
        for name in ('','   ','a'*33):self.assertEqual(self.post('/api/categories/',{'name':name,'template':'piece'}).status_code,400)
    def test_personal_isolation(self):
        pk=self.buy();other=Client();other.force_login(self.b);self.assertNotEqual(other.get('/api/state/').json()['categories'][0]['id'],self.k);self.assertEqual(other.get(f'/api/history/{self.k}/').status_code,404);self.assertEqual(self.post(f'/api/buy/{self.k}/{pk}/',{'action':'delete','version':1,'confirm':True},other).status_code,404);self.assertNotIn('家庭装',other.get('/export.csv').content.decode('utf-8-sig'));self.assertTrue(Purchase.objects.filter(pk=pk).exists())
    def test_auth_and_csrf(self):
        anon=Client();self.assertEqual(anon.get('/').status_code,302);self.assertEqual(anon.get('/api/state/').status_code,401);self.assertEqual(anon.get('/export.csv').status_code,302);self.assertEqual(anon.get('/register/').status_code,404);c=Client(enforce_csrf_checks=True);c.force_login(self.a);response=c.get('/');self.assertEqual(response.status_code,200);self.assertIn('no-store',response['Cache-Control']);u='/api/categories/';b={'name':'试用品','template':'piece'};self.assertEqual(self.post(u,b,c).status_code,403);self.assertEqual(c.post(u,b,content_type='application/json',HTTP_X_CSRFTOKEN=c.cookies['csrftoken'].value).status_code,201)
    def test_login_and_logout(self):
        self.client.logout();pw=secrets.token_urlsafe(22);self.a.set_password(pw);self.a.save();r=self.client.post('/login/',{'username':self.a.username,'password':pw});self.assertEqual(r.status_code,302);self.assertEqual(self.client.get('/').status_code,200);self.assertEqual(self.client.get('/logout/').status_code,405);self.client.post('/logout/');self.assertEqual(self.client.get('/api/state/').status_code,401)
    def test_export_includes_original_and_is_spreadsheet_safe(self):
        self.buy(product='=示例',channel='@示例');self.mut(self.k,'archive');resp=self.client.get('/export.csv');self.assertTrue(resp.content.startswith(b'\xef\xbb\xbf'));row=list(csv.reader(io.StringIO(resp.content.decode('utf-8-sig'))))[1];self.assertEqual(row[1],'已移除');self.assertEqual(row[2],"'=示例");self.assertEqual(row[4],"'@示例");self.assertIn('24 包 × 100 抽',row)
