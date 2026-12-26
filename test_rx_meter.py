"""Offline Linux RX tests. Synthetic PCM only, no ALSA devices or RF."""
import base64
import json
import io
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parent/'private'))
import packet_monitor
import rx_meter as rx

# Split each PCM block across writes to exercise incomplete pipe reads.
PCM="""import os,time
block=b'\\x00\\xc0'*960
while True:
    os.write(1,block[:641])
    time.sleep(.004)
    os.write(1,block[641:])
    time.sleep(.016)
"""

class Telemetry(unittest.TestCase):
    def test_snr_and_event_history(self):
        with patch.object(packet_monitor.threading,'Thread'),patch('builtins.print'), \
                patch.object(packet_monitor.time,'time',return_value=1000) as clock:
            events=packet_monitor.ModemEvents(None,True)
            events.read(io.BytesIO(b'DECODED FRAME 7: 42 bytes, SNR: -5.25 dB\n'
                                   b'Station ID heard: CALL=N0TEST (+2.5 dB)\n'
                                   b'DECODED FRAME 8: SNR: -- dB\n'),True)
            self.assertEqual(events.data()['snr'],[[1000,-5.25],[1000,2.5]])
            self.assertEqual(len(events.data()['events']),3)
            for now in (999,1300):
                clock.return_value=now
                self.assertEqual(events.data()['snr'],[])
                self.assertEqual(events.data()['stamp'],now)

    def test_expired_and_missing_bench_audio(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(packet_monitor.time,'monotonic',return_value=10))
        peak=lambda:packet_monitor.tx_peak(root)
        self.assertIsNone(peak())
        (root/'tx-test.json').write_text('{"deadline":11,"peak":-6.5}')
        self.assertEqual(peak(),-6.5)
        (root/'tune.json').write_text('{"deadline":12,"tx_peak":0}')
        self.assertEqual(peak(),0)
        (root/'tx-test.json').write_text('{"deadline":10,"peak":-6.5}')
        for raw in ('null','{"deadline":12,"tx_peak":true}','{"deadline":12,"tx_peak":NaN}',
                    '{"deadline":9,"tx_peak":-8}'):
            (root/'tune.json').write_text(raw)
            self.assertIsNone(peak())

@unittest.skipUnless(sys.platform=='linux','requires Linux inotify and eventfd')
class Demand(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(rx,'OUT',self.root/'rx.json'))
        rx.put('starting')
        # Count completed writes. Mock(wraps=...) increments before the atomic
        # replacement, so another thread could still read the starting snapshot.
        self.put=Mock()
        write=rx.put
        def publish(*args,**kwargs):
            write(*args,**kwargs)
            self.put(*args,**kwargs)
        self.enterContext(patch.object(rx,'put',publish))
        self.modem=Mock()
        self.modem.poll.return_value=None
        self.processes=[]
        self.program=PCM
        launch=subprocess.Popen
        def fake(cmd,**kw):
            self.assertEqual(cmd[0],'arecord')
            proc=launch([sys.executable,'-IB','-c',self.program],**kw)
            self.processes.append(proc)
            return proc
        self.enterContext(patch.object(rx.subprocess,'Popen',side_effect=fake))
        self.spectrum=self.enterContext(patch.object(packet_monitor,'Spectrum'))
        self.spectrum.return_value.row.return_value=bytes(512)
        self.enterContext(patch.object(packet_monitor.socket,'create_connection',side_effect=OSError))
        self.addCleanup(self.check_stopped)

    def check_stopped(self):
        for proc in self.processes:self.assertIsNotNone(proc.poll())
        self.modem.kill.assert_not_called()
        self.modem.terminate.assert_not_called()

    def start(self,modem=None):
        packet=(self.root,8300,dict(name='example',modem=modem,baud=300)) if modem else None
        self.monitor=rx.Monitor(os.environ.copy(),self.modem,packet)
        self.addCleanup(self.monitor.stop)

    def wait(self,predicate,timeout=5):
        end=time.monotonic()+timeout
        while not predicate():
            if time.monotonic()>=end:self.fail('Timed out waiting for RX observer')
            time.sleep(.025)

    def view(self):
        return json.loads(rx.OUT.read_bytes())

    def scope(self,fast=False,query=b'bins=512'):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(3)
            s.connect(str(self.root/'scope.sock'))
            header=b'X-Coto-Scope-Fast: 1\r\n' if fast else b''
            s.sendall(b'GET /?'+query+b' HTTP/1.0\r\n'+header+b'\r\n')
            response=s.makefile('rb')
            with response:headers,body=response.read().split(b'\r\n\r\n',1)
            self.assertIn(b'Content-Length: %d'%len(body),headers)
            if b'raw=1' in query:
                self.assertIn(b'application/octet-stream',headers)
                meta,data=body.split(b'\n',1)
                return json.loads(meta),data
            return json.loads(body)

    def test_binary_batches_and_legacy_tabs(self):
        bins=bytes(range(256))*2
        self.spectrum.return_value.row.return_value=bins
        self.start('direwolf')
        query=b'bins=512&raw=1&status=1'
        self.assertEqual(self.scope(False,query)[1],b'')
        self.scope(True,query)
        for fast in (False,True):
            self.wait(lambda:len(self.scope(fast,query)[0]['rows'])>=3)
            meta,data=self.scope(fast,query)
            self.assertIn('tx_peak',meta['telemetry'])
            self.assertEqual(data,bins*len(meta['rows']))
            for n,peak,size in meta['rows']:
                self.assertEqual((peak,size),(16384,512))
            cursor=('&after=%s-%d-0'%(meta['session'],meta['rows'][-2][0])).encode()
            self.assertEqual(self.scope(fast,query+cursor)[0]['rows'][0],meta['rows'][-1])
            for args,expected in [(b'bins=512',bins),(b'',bins[::2])]:
                self.assertEqual(base64.b64decode(self.scope(fast,args)['rows'][0][2]),expected)

    def test_binary_without_fft_still_reports_peak(self):
        self.spectrum.side_effect=OSError
        self.start('mercury')
        query=b'bins=512&raw=1'
        self.wait(lambda:self.scope(False,query)[0]['rows'])
        meta,data=self.scope(False,query)
        self.assertTrue(meta['error'])
        self.assertEqual(data,b'')
        self.assertEqual(meta['rows'][0][1:],[16384,0])

    def test_idle_ignores_other_files(self):
        self.start('direwolf')
        for name in ['interface','rx.next','drive.json','tune.json']:
            (self.root/name).write_text('test')
            (self.root/name).read_bytes()
        time.sleep(.75)
        self.assertFalse(self.processes)
        self.put.assert_not_called()
        self.spectrum.assert_not_called()
        self.assertTrue(self.monitor.thread.is_alive())

    def test_dashboard_only_expires_and_reopens(self):
        self.start()  # Xara has its own spectrum stream.
        self.assertEqual(self.view()['state'],'starting')
        self.wait(lambda:self.put.call_count>=2)
        first=self.view()
        self.assertEqual(first['state'],'live')
        self.assertEqual(first['peaks'][-1],16384)
        self.assertLessEqual(len(first['peaks']),125)
        proc=self.processes[0]
        self.wait(lambda:proc.poll() is not None)
        self.assertEqual(self.put.call_args.args,('starting',))
        count=self.put.call_count
        time.sleep(.3)
        self.assertEqual(self.put.call_count,count)
        self.view()
        self.wait(lambda:self.put.call_count>count)
        self.assertNotEqual(self.view()['session'],first['session'])
        self.assertEqual(len(self.processes),2)

    def test_link_state_does_not_depend_on_profile_text(self):
        self.start('mercury')
        (self.root/'interface').write_text('BPQ linked / Waiting for BPQ')
        self.assertFalse(self.scope()['connected'])
        self.monitor.scope.linked=True
        self.assertTrue(self.scope()['connected'])
        self.monitor.scope.linked=False
        self.assertFalse(self.scope()['connected'])

    def test_scope_rates_share_capture_without_dashboard_writes(self):
        self.start('mercury')
        self.scope()
        self.scope(True)
        self.wait(lambda:self.spectrum.return_value.row.called)
        self.wait(lambda:self.scope()['rows'] and self.scope(True)['rows'])
        self.assertEqual(len(self.processes),1)
        self.wait(lambda:self.processes[0].poll() is not None)
        self.wait(lambda:self.spectrum.return_value.close.called)
        self.put.assert_not_called()
        self.scope(True)
        self.wait(lambda:len(self.processes)==2)

    def test_dashboard_and_scope_expire_independently(self):
        self.start('ardop')
        self.view()
        self.wait(lambda:self.put.call_count>0)
        self.spectrum.assert_not_called()
        for _ in range(4):
            self.scope()
            time.sleep(.85)
        self.assertEqual(self.put.call_args.args,('starting',))
        self.assertEqual(len(self.processes),1)
        self.assertIsNone(self.processes[0].poll())
        self.view()
        self.wait(lambda:self.spectrum.return_value.close.called)
        self.assertIsNone(self.processes[0].poll())
        self.assertEqual(self.view()['state'],'live')
        self.assertEqual(len(self.processes),1)

    def test_stalled_capture_stops_and_releases_descriptors(self):
        self.program='import time;time.sleep(30)'
        self.start('direwolf')
        self.scope()
        self.wait(lambda:bool(self.processes))
        self.monitor.stop()
        self.assertFalse(self.monitor.thread.is_alive())
        self.assertFalse((self.root/'scope.sock').exists())
        for fd in (self.monitor.signal,self.monitor.watch):
            with self.assertRaises(OSError):os.fstat(fd)

    def test_stalled_scope_expires_without_stop(self):
        self.program='import time;time.sleep(30)'
        self.start('direwolf')
        self.scope()
        self.wait(lambda:bool(self.processes))
        self.wait(lambda:self.processes[0].poll() is not None)
        self.put.assert_not_called()
        self.assertTrue(self.monitor.thread.is_alive())

    def test_watch_failure_does_not_disable_spectrum(self):
        with patch.object(rx,'watch_dashboard',side_effect=OSError('injected failure')):
            self.start('ardop')
        self.assertEqual(self.view()['state'],'offline')
        self.assertFalse(self.processes)
        self.scope()
        self.wait(lambda:self.spectrum.return_value.row.called)
        self.assertEqual(len(self.processes),1)

    def test_failure_does_not_retry_after_viewer_leaves(self):
        self.program='raise SystemExit(1)'
        self.start('direwolf')
        self.scope()
        self.wait(lambda:self.put.called)
        self.assertEqual(self.put.call_args.args,('offline',))
        time.sleep(rx.RETRY+.2)
        self.assertEqual(len(self.processes),1)
        self.program=PCM
        self.scope()
        self.wait(lambda:self.spectrum.return_value.row.called)
        self.assertEqual(len(self.processes),2)

if __name__=='__main__':
    unittest.main()
