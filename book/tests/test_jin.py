import uuid
from fractions import Fraction
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from book import pricing as pr
from book.models import Purchase


def category(template, roll=False, measure='kg'):
    return SimpleNamespace(template=template, roll=roll, measure=measure)


class UnitRules(SimpleTestCase):
    def test_all_units_available_for_every_category_and_jin_is_500_grams(self):
        self.assertEqual(pr.UNITS['jin'], ('g', 500, '元/斤', 2))
        for kind in ('piece', 'paper', 'weight', 'liquid'):
            with self.subTest(kind=kind):
                self.assertEqual(pr.units_for(category(kind)), list(pr.UNITS))
        self.assertEqual(pr.default_unit(category('piece')), 'piece')
        self.assertEqual(pr.default_unit(category('paper')), 'sheet')
        self.assertEqual(pr.default_unit(category('weight')), 'kilo')
        self.assertEqual(pr.default_unit(category('liquid', measure='kg')), 'kilo')
        self.assertEqual(pr.default_unit(category('liquid', measure='g')), 'kilo')
        self.assertEqual(pr.default_unit(category('liquid', measure='L')), 'liter')
        self.assertEqual(pr.default_unit(category('liquid', measure='mL')), 'liter')

    def test_mass_volume_estimate_independent_of_category(self):
        for kind in ('piece', 'paper', 'weight', 'liquid'):
            with self.subTest(kind=kind):
                self.assertEqual(pr.rate_for('liter', '0.5', 500, 'jin').value, 5)
                self.assertTrue(pr.rate_for('liter', '0.5', 500, 'jin').estimated)
                self.assertEqual(pr.rate_for('kilo', '1.8', 2520, 'jin').value, 7)
                self.assertFalse(pr.rate_for('kilo', '1.8', 2520, 'jin').estimated)
        self.assertIsNone(pr.rate_for('pack', '10', 500, 'jin'))
        self.assertIsNone(pr.rate_for('piece', '2', 500, 'roll'))
        self.assertEqual(pr.rate_for('hundred', '10', 1000, 'sheet').value, Fraction(1,100))
        self.assertEqual(pr.rate_for('gram', '500', 1000, 'liter').value, 20)

    def test_source_quantity_and_packaging_are_independent(self):
        spec=pr.entry_spec(category('paper'), {'packs':'10', 'sheets':'100', 'grams':'1000'})
        self.assertEqual(spec, {'packs':10,'sheets':100,'grams':'1000'})
        self.assertIsNone(pr.rate_for('pack', '10', 2000, 'jin'))
        self.assertEqual(pr.entry_spec(category('paper'), {}), {})
        self.assertEqual(pr.entry_spec(category('piece'), {}), {})
        self.assertEqual(pr.entry_spec(category('liquid'), {'per':'500','measure':'mL'}), {'per':'500','measure':'mL'})
        for invalid in (None, '', '0', '-1', 'NaN', '1e3', '0.123456789'):
            with self.subTest(invalid=invalid), self.assertRaises(pr.Invalid):
                pr.selected_quantity('liter', invalid)
        self.assertEqual(pr.selected_quantity('jin', '.00000001'), ('jin', '0.00000001'))
        with self.assertRaises(pr.Invalid):pr.selected_quantity('imaginary', '1')

    def test_historical_extra_quantities_are_per_order_only(self):
        extra={'packs':'24', 'sheets':'2400', 'g':'1200'}
        self.assertEqual(pr.rate_for('hundred','24',2400,'pack',extra).value,1)
        self.assertEqual(pr.rate_for('hundred','24',2400,'jin',extra).value,10)
        self.assertEqual(pr.rate_for('hundred','24',2400,'liter',extra).value,20)
        self.assertTrue(pr.rate_for('hundred','24',2400,'liter',extra).estimated)
        self.assertIsNone(pr.rate_for('hundred','24',2400,'pack'))
        self.assertIsNone(pr.rate_for('hundred','24',2400,'jin'))


class UnitLedgerAPI(TestCase):
    def setUp(self):
        user=get_user_model().objects.create_user('unit-reader')
        self.client.force_login(user)
        self.categories=self.client.get('/api/state/').json()['categories']

    def post(self,url,body):
        return self.client.post(url,body,content_type='application/json')

    def buy(self,key,amount,unit,quantity,spec=None,date='2025-01-01',channel='店'):
        body=dict(request_id=str(uuid.uuid4()),date=date,channel=channel,promo='测试活动',
                  amount=amount,unit=unit,quantity=quantity,spec=spec)
        response=self.post(f'/api/buy/{key}/',body)
        self.assertEqual(response.status_code,201,response.content)
        return response.json()['id']

    def history(self,key,unit='jin',extra=''):
        response=self.client.get(f'/api/history/{key}/?unit={unit}{extra}')
        self.assertEqual(response.status_code,200,response.content)
        return response.json()

    def quote(self,key,amount,source,quantity,target='jin',extra='',spec=None):
        response=self.post(f'/api/quote/{key}/?unit={target}{extra}',
                           dict(amount=amount,unit=source,quantity=quantity,spec=spec))
        self.assertEqual(response.status_code,200,response.content)
        return response.json()

    def test_catalogue_is_global_for_defaults_and_custom_categories(self):
        for template in ('piece','paper','weight','liquid'):
            response=self.post('/api/categories/', {'name':'自建'+template,'template':template})
            self.assertEqual(response.status_code,201,response.content)
        state=self.client.get('/api/state/').json()
        self.assertEqual(state['units']['jin'], {'label':'元/斤','dp':2})
        for cat in state['categories']:
            with self.subTest(name=cat['name']):
                self.assertEqual(cat['units'],list(pr.UNITS))
        self.assertEqual([c['default_unit'] for c in state['categories'][:4]],
                         ['sheet','kilo','kilo','liter'])

    def test_category_default_unit_matches_packaging_and_stays_selectable(self):
        paper=self.categories[0]['id']
        self.buy(paper,'24.00','hundred','24')
        response=self.client.get(f'/api/history/{paper}/')
        self.assertEqual(response.status_code,200,response.content)
        h=response.json()
        self.assertEqual((h['unit'],h['rows'][0]['price']),('sheet','0.0100'))
        self.assertEqual(self.history(paper,unit='hundred')['rows'][0]['price'],'1.00')
        self.assertEqual(self.history(paper,unit='jin')['rows'][0]['price'],None)
        self.assertEqual(self.history(paper,unit='pack')['rows'][0]['price'],None)

    def test_jin_history_chart_quote_cap_and_filtered_scope(self):
        key=self.categories[1]['id']
        best=self.buy(key,'25.20','kilo','1.8',{'grams':'1800','count':18},
                      date='2025-01-02',channel='低价店')
        self.buy(key,'16.00','kilo','1',channel='另店')
        h=self.history(key)
        self.assertEqual((h['unit'],h['low'],h['total'],h['comparable']),('jin',best,2,2))
        self.assertEqual([r['price'] for r in h['rows']], ['8.00','7.00'])
        self.assertEqual([r['plot'] for r in h['rows']], [8.0,7.0])
        self.assertEqual(h['estimates'],0)
        self.assertEqual(h['rows'][1]['entry_unit'],'kilo')
        self.assertEqual(h['rows'][1]['entry_quantity'],'1.8')
        self.assertIn('1800 克',h['rows'][1]['summary'])
        quote=self.quote(key,'17.40','kilo','1.2')
        self.assertEqual((quote['label'],quote['price'],quote['cap']),('元/斤','7.25','16.80'))
        self.assertIn('贵 0.25 元/斤',quote['verdict'])
        self.assertEqual(self.quote(key,'17.40','kilo','1.2','kilo')['cap'],quote['cap'])
        scoped=self.quote(key,'17.40','kilo','1.2',extra='&channel=另店')
        self.assertEqual(scoped['cap'],'19.20')
        self.assertEqual(self.history(key,extra='&channel=另店')['comparable'],1)
        self.assertEqual(Purchase.objects.count(),2)

    def test_any_category_can_record_any_unit_and_unsupported_rows_stay_visible(self):
        paper=self.categories[0]['id']
        liter=self.buy(paper,'5.00','liter','0.5',{'packs':10,'sheets':100})
        other=self.buy(paper,'20.00','pack','10',date='2025-01-02')
        mass=self.buy(paper,'4.00','kilo','0.5',date='2025-01-03')
        h=self.history(paper)
        self.assertEqual((h['total'],h['comparable'],h['estimates'],h['low']),(3,2,1,mass))
        self.assertEqual([r['price'] for r in h['rows']], ['5.00',None,'4.00'])
        self.assertEqual([r['plot'] for r in h['rows']], [5.0,None,4.0])
        self.assertEqual(h['rows'][1]['id'],other)
        self.assertEqual(h['rows'][1]['entry_unit'],'pack')
        self.assertEqual(h['rows'][1]['entry_quantity'],'10')
        self.assertIn('10 包',h['rows'][1]['summary'])
        self.assertTrue(h['rows'][0]['estimated'])
        self.assertFalse(h['rows'][2]['estimated'])
        original=self.quote(paper,'10.00','pack','10')
        self.assertIsNone(original['price'])
        self.assertIsNone(original['cap'])
        self.assertIn('仍可保存实购',original['verdict'])
        self.assertEqual(Purchase.objects.count(),3)
        piece=self.post('/api/categories/',{'name':'随意品类','template':'piece'}).json()['id']
        self.buy(piece,'2.00','ml','500',{'pieces':8})
        self.assertEqual(self.history(piece,unit='gram')['rows'][0]['price'],'0.0040')
        self.assertEqual(self.history(piece,unit='piece')['comparable'],0)
        self.assertEqual(self.history(piece,unit='piece')['rows'][0]['spec']['pieces'],8)
        self.assertEqual(self.history(paper,unit='pack')['rows'][0]['id'],liter)
        self.assertIsNone(self.history(paper,unit='pack')['rows'][0]['price'])

    def test_liquid_mixed_measurements_and_exact_tie(self):
        key=self.categories[2]['id']
        self.buy(key,'10.00','liter','1',{'bottles':1,'per':1,'measure':'L'})
        exact=self.buy(key,'10.00','kilo','1',{'bottles':1,'per':1,'measure':'kg'},date='2025-01-02')
        h=self.history(key,unit='kilo')
        self.assertEqual(h['low'],exact)
        self.assertEqual([r['estimated'] for r in h['rows']],[True,False])
        self.assertTrue(all(r['lowest'] for r in h['rows']))
        self.assertIn('1 千克',h['rows'][1]['summary'])

    def test_edit_preserves_legacy_only_while_unit_quantity_and_spec_unchanged(self):
        key=self.categories[0]['id']
        cat=Purchase._meta.get_field('category').remote_field.model.objects.get(pk=key)
        spec={'packs':24,'sheets':100,'grams':'1200'}
        order=Purchase.objects.create(category=cat,date='2025-01-01',channel='旧店',cents=2400,
                                      unit='hundred',quantity='24',spec=spec,
                                      legacy_quantities={'packs':'24','sheets':'2400','g':'1200'})
        self.assertEqual(self.history(key,unit='jin')['rows'][0]['price'],'10.00')
        first={'action':'update','version':1,'amount':'21.60','unit':'hundred','quantity':'24',
               'spec':spec,'date':'2025-01-01','channel':'旧店','promo':'无活动','product':''}
        resp=self.post(f'/api/buy/{key}/{order.pk}/',first)
        self.assertEqual(resp.status_code,200,resp.content)
        order.refresh_from_db()
        self.assertIn('g',order.legacy_quantities)
        changed=dict(first,version=2,quantity='12')
        resp=self.post(f'/api/buy/{key}/{order.pk}/',changed)
        self.assertEqual(resp.status_code,200,resp.content)
        order.refresh_from_db()
        self.assertEqual(order.legacy_quantities,{})
        self.assertIsNone(self.history(key,unit='jin')['rows'][0]['price'])
        self.assertEqual(self.history(key,unit='hundred')['rows'][0]['price'],'1.80')

    def test_edit_old_order_ignores_null_optional_packaging_field(self):
        key=self.categories[0]['id']
        cat=Purchase._meta.get_field('category').remote_field.model.objects.get(pk=key)
        order=Purchase.objects.create(category=cat,date='2025-01-01',channel='旧店',cents=2400,
                                      unit='hundred',quantity='24',
                                      spec={'packs':24,'sheets':100,'grams':None},
                                      legacy_quantities={'packs':'24','sheets':'2400'})
        body={'action':'update','version':1,'amount':'21.60','unit':'hundred','quantity':'24',
              'spec':{'packs':'24','sheets':'100','grams':''},'date':'2025-01-01',
              'channel':'旧店','promo':'无活动','product':''}
        response=self.post(f'/api/buy/{key}/{order.pk}/',body)
        self.assertEqual(response.status_code,200,response.content)
        order.refresh_from_db()
        self.assertEqual(order.legacy_quantities,{'packs':'24','sheets':'2400'})
        self.assertEqual(self.history(key,unit='pack')['rows'][0]['price'],'0.90')
        body.update(version=2,spec={'packs':'12','sheets':'100','grams':''})
        response=self.post(f'/api/buy/{key}/{order.pk}/',body)
        self.assertEqual(response.status_code,200,response.content)
        order.refresh_from_db()
        self.assertEqual(order.legacy_quantities,{})
        self.assertIsNone(self.history(key,unit='pack')['rows'][0]['price'])

    def test_invalid_unit_or_quantity_rejected_without_purchase(self):
        key=self.categories[0]['id']
        for unit,qty in (('fake','1'),('liter',''),('liter','0'),('liter','-1'),('liter','NaN')):
            response=self.post(f'/api/buy/{key}/',dict(request_id=str(uuid.uuid4()),amount='5',
                                unit=unit,quantity=qty,date='2025-01-01',channel='店'))
            self.assertEqual(response.status_code,400,response.content)
        self.assertEqual(Purchase.objects.count(),0)
