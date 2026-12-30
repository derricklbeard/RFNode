"""Offline only. Disposable signing key, filesystem, package database and service manager."""
import sys, unittest, tempfile, subprocess, json, io, zipfile, time, base64, hashlib, contextlib
from pathlib import Path
from unittest.mock import patch,Mock
sys.path.insert(0,str(Path(__file__).resolve().parent/'private'))
import software as s

def openssl(*args,data=None):
    return subprocess.run(['openssl',*args],input=data,capture_output=True,check=True).stdout

class Updates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp=tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.key=str(Path(tmp.name)/'sign.pem')
        openssl('genpkey','-algorithm','RSA','-pkeyopt','rsa_keygen_bits:3072','-out',cls.key)
        cls.public=openssl('pkey','-in',cls.key,'-pubout')

    def sign(self,data):
        return base64.b64encode(openssl('dgst','-sha256','-sign',self.key,data=data)).decode()

    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.assets={}
        self.pkgs={k:'1' for k in s.DEBS}
        self.activate=Mock()
        self.enterContext(patch.multiple(s,STORE=root/'store',ROOT=root,LIB=root/'lib',
            packages=lambda:self.pkgs,fetch=self.fetch,maintenance=contextlib.nullcontext,
            activate=self.activate,guard_check=Mock(),dashboard_check=Mock(),network_state=lambda:{}))
        self.enterContext(patch.object(s.platform,'machine',return_value='aarch64'))
        self.enterContext(patch.object(s.os,'sync',create=True))
        s.STORE.mkdir()
        s.LIB.mkdir()
        (root/'run').mkdir()
        (s.LIB/'release.pub').write_bytes(self.public)
        for names in s.FILES.values():
            for name in names:
                p=s.destination(name)
                p.parent.mkdir(parents=True,exist_ok=True)
                p.write_bytes(b'original')
        for file,body in [('proc/device-tree/model',b'Raspberry Pi Zero 2 W Rev 1.0\0'),
              ('etc/os-release',b'VERSION_CODENAME=trixie'),('var/lib/coto-release.json',{'installed':29}),
              ('proc/sys/kernel/random/boot_id',b'first'),('etc/coto-web/users',b'preserve'),
              ('var/lib/coto-profiles/profiles.json',{'enabled':[],'profiles':{}})]:
            p=root/file
            p.parent.mkdir(parents=True,exist_ok=True)
            s.put(p,body)
        self.page=s.LIB/'dashboard.html'
        self.catalog={'sequence':5,'target':s.TARGET,'expires':int(time.time())+86400,'updates':[],'upstream':{'coto':'3'}}
        self.offer('coto',{'dashboard.html':b'updated'})

    def fetch(self,name,path,limit):
        data=self.assets[name]
        self.assertLessEqual(len(data),limit)
        path.write_bytes(data)

    def offer(self,k,files):
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w') as archive:
            for name,content in files.items():archive.writestr(name,content)
        body=buf.getvalue()
        sha=hashlib.sha256(body).hexdigest()
        self.assets[sha+'.zip']=body
        self.catalog['updates'].append({'component':k,'from':s.inventory()[k]['revision'],
            'version':'2','notes':'Test','reboot':True,'size':len(body),'sha256':sha,'signature':self.sign(body)})

    def publish(self,bad=False):
        data=json.dumps(self.catalog).encode()
        self.assets['catalog.json']=json.dumps(dict(data=base64.b64encode(data).decode(),
            signature=self.sign(data+b'bad' if bad else data))).encode()

    def prepare(self):
        self.publish()
        s.check()
        return dict(action='install',components=[r['component'] for r in self.catalog['updates']],
                    fingerprint=s.summary()['fingerprint'])

    def test_inventory_offline(self):
        self.assertEqual(len(s.summary()['rows']),10)
        self.assertFalse(s.summary()['valid'])
        self.assertIn('Build 29',s.summary()['rows']['coto']['installed'])
        self.assertFalse(self.assets.get('catalog.json'))

    def test_update_all(self):
        self.offer('mercury',{'mercury':b'\x7fELF\x02\x01'+bytes(12)+b'\xb7\0'})
        request=self.prepare()
        self.assertEqual(s.summary()['rows']['coto']['upstream'],'3')
        s.install(request)
        self.assertEqual(self.page.read_bytes(),b'updated')
        self.assertEqual((s.STORE/'backup/etc/coto-web/users').read_bytes(),b'preserve')
        self.assertEqual((s.ROOT/'etc/coto-web/users').read_bytes(),b'preserve')
        self.assertTrue(s.summary()['reboot'])
        (s.ROOT/'proc/sys/kernel/random/boot_id').write_bytes(b'second')
        self.assertFalse(s.summary()['reboot'])
        self.assertIsNone(s.summary()['rows']['coto']['offer'])
        with self.assertRaises(s.Rejected):s.install(request)

    def test_failed_check_invalidates_offers(self):
        req=self.prepare()
        self.publish(True)
        s.put(s.STORE/'job',dict(action='check'))
        s.work()
        self.assertFalse(s.summary()['valid'])
        self.assertTrue(s.summary()['checked'])
        with self.assertRaises(s.Rejected):s.install(req)

    def test_catalog_failure_details(self):
        from urllib.error import HTTPError,URLError
        for error,phrase in [(HTTPError('fixture',404,'missing',None,None),'No signed catalog'),
                             (URLError('fixture'),'internet access'),
                             (s.Rejected('Signature verification failed'),'Signature verification failed')]:
            with patch.object(s,'fetch',side_effect=error):
                s.put(s.STORE/'job',dict(action='check'))
                s.work()
            state=s.summary()
            self.assertTrue(state['attempt'])
            self.assertIsNone(state['checked'])
            self.assertFalse(state['valid'])
            self.assertIn(phrase,state['status']['message'])

    def test_invalid_package_signature(self):
        self.catalog['updates'][0]['signature']=self.sign(b'different')
        with self.assertRaisesRegex(s.Rejected,'Signature'):s.install(self.prepare())
        self.assertEqual(self.page.read_bytes(),b'original')

    def test_expiry_and_replay(self):
        self.prepare()
        self.catalog['sequence']=4
        self.publish()
        with self.assertRaisesRegex(s.Rejected,'Older'):s.check()
        self.catalog['expires']=0
        self.publish()
        with self.assertRaisesRegex(s.Rejected,'Expired'):s.check()

    def test_incompatible(self):
        self.publish()
        with patch.object(s.platform,'machine',return_value='x86_64'),self.assertRaises(s.Rejected):s.check()
        self.catalog['updates'][0]['from']='wrong'
        with self.assertRaisesRegex(s.Rejected,'version changed'):s.install(self.prepare())

    def test_no_space(self):
        req=self.prepare()
        with patch.object(s.shutil,'disk_usage',return_value=Mock(free=1)),self.assertRaisesRegex(s.Rejected,'storage'):s.install(req)
        self.activate.assert_not_called()

    def test_interrupted_download(self):
        req=self.prepare()
        self.assets[next(iter(self.assets))]=b'partial'
        with self.assertRaisesRegex(s.Rejected,'Incomplete'):s.install(req)
        self.assertEqual(self.page.read_bytes(),b'original')

    def test_forbidden_files(self):
        self.catalog['updates'].clear()
        self.offer('coto',{'../release.pub':b'bad'})
        with self.assertRaisesRegex(s.Rejected,'Unexpected'):s.install(self.prepare())

    def test_failed_health_rolls_back(self):
        req=self.prepare()
        self.activate.side_effect=[s.Rejected('health'),None]
        with self.assertRaisesRegex(s.Rejected,'health'):s.install(req)
        self.assertEqual(self.page.read_bytes(),b'original')
        self.assertFalse((s.STORE/'pending').exists())
        self.assertEqual(self.activate.call_count,2)

    def test_power_loss(self):
        req=self.prepare()
        self.activate.side_effect=KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):s.install(req)
        self.assertEqual(self.page.read_bytes(),b'updated')
        s.recover(True)
        s.recover(True)
        self.assertEqual(self.page.read_bytes(),b'original')
        self.assertFalse(s.summary()['status']['busy'])

    def test_interlocks(self):
        req=self.prepare()
        path=s.ROOT/'var/lib/coto-profiles/profiles.json'
        profile=dict(mode='audio',rx_only=False,modem='mercury',rf_port=7)
        state=dict(enabled=['HF'],profiles={'HF':profile})
        s.put(path,state)
        with self.assertRaises(s.Deferred):s.install(req)
        profile['rx_only']=True
        s.put(path,state)
        folder=s.ROOT/'run/coto-radio/p7'
        folder.mkdir(parents=True)
        for name in ('tune','tx-test'):
            file=folder/(name+'.json')
            s.put(file,dict(deadline=time.monotonic()+60))
            with self.assertRaises(s.Deferred):s.install(req)
            file.unlink()
        self.assertEqual(s.services({'mercury':['mercury']},state),['coto-radio'])
        self.assertEqual(s.services({'ardop':['ardopcf']},state),[])

    def test_debian_pair(self):
        self.catalog['updates'].clear()
        self.offer('nftables',{'old.deb':b'old','new.deb':b'new'})
        req=self.prepare()
        def mockcmd(*args,**kwargs):
            if args[0]=='openssl':return real(*args,**kwargs)
            if args[0]=='dpkg-deb':
                return {'Architecture':'arm64','Version':'2' if 'new.deb' in args[2] else '1',
                        'Installed-Size':'100','Package':'nftables'}[args[-1]]
            self.assertEqual(args[0],'dpkg')
        real=s.command
        with patch.object(s,'command',side_effect=mockcmd),patch.object(s,'dpkg',side_effect=lambda p:self.pkgs.update(nftables='2' if p.read_bytes()==b'new' else '1')):
            self.activate.side_effect=[s.Rejected('health'),None]
            with self.assertRaisesRegex(s.Rejected,'health'):s.install(req)
            self.assertEqual(self.pkgs['nftables'],'1')

    def test_queue(self):
        self.publish()
        with patch.object(s,'command',return_value='inactive'):
            with self.assertRaises(s.Rejected):s.enqueue(dict(action='shell'))
            s.enqueue(dict(action='check'))
            with self.assertRaises(s.Rejected):s.enqueue(dict(action='check'))
        s.work()
        self.assertTrue(s.summary()['valid'])
        self.assertFalse(s.summary()['status']['busy'])

if __name__=='__main__':unittest.main()
