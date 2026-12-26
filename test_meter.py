"""Offline accounting tests with synthetic counters, clock and network transitions."""
import datetime as dt
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parent/'private'))
import meter

class Usage(unittest.TestCase):
    def setUp(self):
        self.start=dt.datetime(2028,2,29).timestamp()
        self.conf=dict(meter.DEFAULT,ssids=['Cell'],day=31,limit=1)
        self.h=meter.history(self.start-120)

    def test_reset_and_first_sample(self):
        old={'wan_rx':800,'wan_tx':30}
        self.assertEqual(meter.changes(old,dict(wan_rx=45,wan_tx=55,new=600)),
                         dict(wan_rx=45,wan_tx=25,new=0))

    def test_cycle_and_midnight(self):
        meter.record(self.h,self.start-3,self.start+2,
                     dict(wan_rx=63,wan_tx=37,wan_0_rx=40,wan_0_tx=10),True)
        now=meter.totals(self.h,self.start+2,self.conf)
        self.assertEqual((now['start'],now['end']),('2028-02-29','2028-03-31'))
        self.assertEqual((now['used'],now['cell']['today'],now['cell']['rolling']),(40,40,100))
        self.assertEqual(now['apps'],{meter.UNITS[0]:20})
        self.assertEqual(now['remaining'],10**9-40)
        self.assertEqual(self.h['days']['2028-02-28']['cell'],60)
        self.assertEqual(meter.cycle(dt.datetime(2027,2,28),31)[1],dt.datetime(2027,3,31))
        self.assertEqual(meter.cycle(dt.datetime(2028,1,1),31)[0],dt.datetime(2027,12,31))

    def test_edge_only(self):
        meter.record(self.h,self.start,self.start+5,
            dict(wan_rx=30,wan_tx=32,wan_0_rx=200,wan_0_tx=100,host_0_tx=500,lan_0_tx=700),True)
        meter.record(self.h,self.start+5,self.start+10,dict(wan_rx=9,wan_tx=5),False)
        now=meter.totals(self.h,self.start+10,self.conf)
        self.assertEqual(now['used'],62)
        self.assertEqual(now['all']['today'],76)
        self.assertEqual(now['apps'],{meter.UNITS[0]:300})

    def test_restart_and_reboot(self):
        with patch.object(meter,'atomic') as write:
            meter.persist(self.h,'boot1',self.start,True,dict(wan_rx=50,wan_tx=60,host_0_rx=100))
        saved=write.call_args.args[1]
        self.assertNotIn('host_0_rx',saved['cursor']['values'])
        for boot,total in [('boot1',40),('boot2',0)]:
            h=json.loads(json.dumps(saved))
            for _ in range(2):
                meter.resume(h,boot,self.start+10,False,dict(wan_rx=80,wan_tx=70))
            self.assertEqual(meter.totals(h,self.start+10,self.conf)['used'],total)

    def test_running_meter(self):
        # One minute on a hotspot followed by a switch to unmetered Wi-Fi.
        self.start+=3600
        ticks=iter(range(0,76,5))
        clock=Mock()
        clock.now=next(ticks)
        clock.monotonic.side_effect=lambda:clock.now
        clock.time.side_effect=lambda:self.start+clock.now
        def advance(_):clock.now=next(ticks)
        clock.sleep.side_effect=advance
        output=[]
        def write(path,value,*_):output.append((path,json.loads(json.dumps(value))))
        def read():return dict(wan_rx=100+clock.now,wan_tx=100+clock.now)
        store=Mock()
        store.exists.return_value=True
        store.read_bytes.return_value=json.dumps(dict(self.h,cursor=dict(boot='boot',cell=True,
            stamp=self.start-10,values=dict(wan_rx=80,wan_tx=80)))).encode()
        paths=Mock()
        paths.return_value.read_text.return_value='boot'
        paths.return_value.exists.return_value=True
        counters=Mock()
        counters.read.side_effect=read
        local={4:'192.168.0.0/16',6:'fe80::/10'}
        with patch.multiple(meter,STORE=store,P=paths,signal=Mock(),time=clock,Counters=lambda:counters,
                install=Mock(),config=lambda:self.conf,atomic=write,groups=lambda:{},fingerprint=lambda:1,
                network=Mock(side_effect=[('Cell',local),('Home',local)]),sp=Mock(run=Mock(return_value=Mock(returncode=0)))):
            with self.assertRaises(StopIteration):meter.run()
        summaries=[v for p,v in output if p==meter.PUBLIC/'usage.json']
        self.assertEqual(summaries[0]['used'],50)
        self.assertEqual(summaries[0]['rx'],8)
        self.assertEqual(summaries[-1]['used'],160)
        self.assertEqual(summaries[-1]['all']['today'],190)
        self.assertFalse(summaries[-1]['low'])
        saves=[v for p,v in output if p is store]
        self.assertEqual(len(saves),2)  # network switch and clean exit
        self.assertEqual(saves[-1]['cursor']['values']['wan_rx'],175)

if __name__=='__main__':unittest.main()
