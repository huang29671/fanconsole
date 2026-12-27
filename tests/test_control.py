import unittest,sys,random
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from control import *

class Test(unittest.TestCase):
    def setUp(self):
        self.x=Control()
        self.c=config({},{})
    def step(self,t,v,g=42,**kw):
        return self.x.step(t,(v,g),config(self.c,kw))
    def test_auto(self):
        self.assertEqual(self.step(0,40)['duty'],0)
        self.assertEqual(self.step(2,55)['duty']>=34,True)
        for i in range(4,47,2): self.assertGreaterEqual(self.step(i,40)['duty'],22)
        self.assertEqual(self.step(48,40)['duty'],0)
        self.assertEqual(self.step(50,52)['duty'],0)
        self.assertGreaterEqual(self.step(52,56)['duty'],48)
    def test_sensor(self):
        for mode in MODES:
            for v,g in [(None,45),(49,None),(0,44),(float('nan'),30),(127,49),(38,70),(70,38),(None,None)]:
                self.assertEqual(self.step(100,v,g,mode=mode)['duty'],100)
        self.assertEqual(self.step(102,62)['duty'],100)
        self.assertEqual(self.step(110,60)['duty'],100)
        self.assertFalse(self.step(112,50)['protected'])
    def test_off(self):
        self.assertEqual(self.step(0,45,mode='off')['remaining'],600)
        self.assertEqual(self.step(599,46,mode='off')['remaining'],1)
        self.assertTrue(self.step(600,47,mode='off')['resume'])
        self.assertTrue(self.step(702,62,mode='off')['resume'])
    def test_manual_guard(self):
        self.assertGreaterEqual(self.step(0,60,mode='manual', manual_duty=22)['duty'],62)
        self.assertEqual(self.step(3,50,mode='manual',manual_duty=22)['duty'],22)
    def test_spike(self):
        self.step(0,40)
        self.assertEqual(self.step(.01,42,71)['duty'],100)
    def test_invalid(self):
        for bad in ({'start_temp':46},{'manual_duty':0},{'start_temp':None},{'min_duty':float('nan')},{'mode':'other'},{'curve':[]},{'manual_duty':True},{'stop_temp':100}):
            with self.assertRaises(ValueError):config(self.c,bad)
    def test_ranges(self):
        rng=random.Random(18)
        for i in range(10000):
            t=rng.randrange(32,82)
            d=self.step(i*2,t,mode=rng.choice(MODES))
            self.assertTrue(d['duty']==0 or 22<=d['duty']<=100)
            if t>=70:self.assertEqual(d['duty'],100)
            if t>=60:self.assertGreaterEqual(d['duty'],62)
    def test_curve(self):
        for a in range(40,56):
            for d in range(22,61):
                c=config({},dict(start_temp=a,stop_temp=a-4,min_duty=d))
                self.assertEqual(interpolate(c,a),d)
                self.assertEqual(interpolate(c,70),100)
                self.assertTrue(all(p[0]<q[0] and p[1]<=q[1] for p,q in zip(c['curve'],c['curve'][1:])))
if __name__=='__main__':unittest.main()
