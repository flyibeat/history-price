from fractions import Fraction
from types import SimpleNamespace
from django.test import SimpleTestCase
from book import pricing as p


def cat(kind,roll=False,measure='kg'):return SimpleNamespace(template=kind,roll=roll,measure=measure)

class PriceRules(SimpleTestCase):
    def test_paper_package_can_reverse_ranking(self):
        c=cat('paper');old=p.validate_spec(c,{'packs':24,'sheets':100});new=p.validate_spec(c,{'packs':24,'sheets':75})
        self.assertEqual(p.calc(c,old,2400,'hundred').value,1)
        self.assertEqual(p.calc(c,new,2160,'hundred').value,Fraction(6,5))
        self.assertEqual(p.calc(c,new,2160,'pack').value,Fraction(9,10))
        self.assertEqual(p.cap_cents(2400,p.calc(c,new,2160,'hundred'),p.calc(c,old,2400,'hundred')),1800)
        self.assertIsNone(p.calc(c,new,2160,'gram'))
    def test_roll_weight_is_total(self):
        c=cat('weight',True);s=p.validate_spec(c,{'grams':'1800','count':18})
        self.assertEqual(p.calc(c,s,2520,'kilo').value,14);self.assertEqual(p.calc(c,s,2520,'roll').value,Fraction(7,5))
        self.assertEqual(p.calc(c,s,2520,'liter').value,14);self.assertTrue(p.calc(c,s,2520,'liter').estimated)
    def test_liquid_both_directions_preserve_label(self):
        c=cat('liquid');s=p.validate_spec(c,{'bottles':2,'per':'1.50','measure':'kg'});v=p.validate_spec(c,{'bottles':1,'per':500,'measure':'mL'})
        self.assertEqual(p.calc(c,s,3300,'kilo').value,11);self.assertFalse(p.calc(c,s,3300,'kilo').estimated)
        self.assertTrue(p.calc(c,s,3300,'liter').estimated);self.assertTrue(p.calc(c,v,500,'kilo').estimated)
        self.assertEqual(p.calc(c,v,500,'liter').value,10);self.assertFalse(p.calc(c,v,500,'ml').estimated)
        self.assertFalse(p.calc(c,v,500,'bottle').estimated);self.assertIn('500 毫升',p.describe(c,v));self.assertEqual(p.cap_cents(3300,p.calc(c,v,500,'kilo'),p.calc(c,s,3300,'kilo')),550)
    def test_legacy_calc_uses_order_measure_not_category_default(self):
        for default_measure,order_measure,exact_unit,estimated_unit in (
            ('L','g','kilo','liter'), ('kg','mL','liter','kilo'),
        ):
            with self.subTest(default_measure=default_measure, order_measure=order_measure):
                c=cat('liquid',measure=default_measure)
                spec=p.validate_spec(c,{'bottles':2,'per':500,'measure':order_measure})
                exact=p.calc(c,spec,2400,exact_unit)
                estimated=p.calc(c,spec,2400,estimated_unit)
                self.assertEqual((exact.value,exact.estimated),(24,False))
                self.assertEqual((estimated.value,estimated.estimated),(24,True))
    def test_cap_rounds_down_in_cents(self):
        c=cat('piece');a=p.calc(c,{'pieces':3},100,'piece');b=p.calc(c,{'pieces':2},80,'piece')
        self.assertEqual(p.cap_cents(100,b,a),66)
    def test_validation_and_zero(self):
        for v in ('',-1,'1e3','NaN','1.234'):
            with self.subTest(v=v),self.assertRaises(p.Invalid):p.cents(v)
        for v in ('0','-1','1.5','1e3',True,None):
            with self.subTest(v=v),self.assertRaises(p.Invalid):p.validate_spec(cat('piece'),{'pieces':v})
        self.assertEqual(p.cents('0'),0);self.assertEqual(p.cents('.50'),50)
        with self.assertRaises(p.Invalid):p.iso_date('2026-02-30')
        with self.assertRaises(p.Invalid):p.validate_spec(cat('liquid'),{'measure':{},'per':1,'bottles':1})
