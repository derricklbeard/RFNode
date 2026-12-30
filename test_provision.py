"""Offline only. All OS operations use fixtures."""
import base64,json,os,subprocess,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent/'private'))
import provision as p

def profile(addr='44.100.1.8'):
    return f"""[Interface]
PrivateKey = {base64.b64encode(bytes(range(32))).decode()}
Address = fe80::1/64, {addr}/24
DNS = 44.1.1.1
MTU = 1380
[Peer]
PublicKey = {base64.b64encode(bytes(range(1,33))).decode()}
Endpoint = 44.100.1.2:44000
AllowedIPs = 0.0.0.0/0, ::/0
PersistentKeepalive = 20
"""

class Identity(unittest.TestCase):
    def test_hostname(self):
        self.assertNotEqual(p.generated(),p.generated())
        self.assertEqual(p.hostname('Radio-7'),'radio-7')
        for value in ['','foo.local','a'*64,'-a','a-','aa\n','x y','127.0.0.1','localhost',';','/tmp/name','123']:
            with self.assertRaises(ValueError):p.hostname(value)
        with patch.object(p,'current',return_value='radio'),patch.object(p,'run',return_value='radio2.local 10.1.1.1'):
            self.assertTrue(p.conflict('radio2'))
            self.assertFalse(p.conflict('radio'))

    def test_lan(self):
        for addr,net in [('10.1.2.3','10.1.2.0/24'),('192.168.1.20','192.168.1.0/24'),('172.20.10.4','172.20.10.0/24')]:
            with patch.object(Path,'exists',return_value=True),patch.object(Path,'read_text',return_value='trusted'),patch.object(p,'run',side_effect=['trusted',json.dumps([dict(addr_info=[dict(local=addr,prefixlen=24)])])]):
                local=p.lan()
            self.assertEqual(str(local.network),net)
            rules=p.rules(local,'44.100.3.4',False)
            self.assertIn('lan { '+net,rules)
            self.assertNotIn('add element inet coto remote',rules)
            self.assertIn('radio-7',p.includes('radio-7',addr)[0].decode())
        with patch.object(Path,'exists',return_value=True),patch.object(Path,'read_text',return_value='trusted'),patch.object(p,'run',return_value='other'):
            with self.assertRaises(ValueError):p.lan()

    def test_config(self):
        raw=p.render(p.parse(profile()))
        self.assertEqual(p.validated(raw),p.parse(profile()))
        self.assertNotIn(b'DNS',raw)
        self.assertNotIn(b'fe80',raw)
        for mutation in [b'PostUp = echo test',b'Table = auto',b'PreDown = test']:
            with self.assertRaises(ValueError):p.validated(raw+mutation+b'\n')
        for invalid in ['1.2.3.4','44.192.2.4','10.0.0.1','127.0.0.1']:
            with self.assertRaises(ValueError):p.parse(profile(invalid))
        for invalid in ['PostUp = foo','PreDown = foo','[Peer]','DNS = 1.2.3.4','AllowedIPs = 192.168.1.0/24','Endpoint = 1.1.1.1:22']:
            with self.assertRaises(ValueError):p.parse(profile()+invalid)
        for a,b in [('0.0.0.0/0','10.0.0.0/8'),('44.100.1.2','192.168.1.1'),('44000','0'),('PrivateKey = ','PrivateKey = !')]:
            with self.assertRaises(ValueError):p.parse(profile().replace(a,b))
        with self.assertRaises(ValueError):p.parse(profile(),'44.1.2.3')

    def test_two_input_methods_and_trust(self):
        state=dict(address='',version='v',admin=False,lan='192.168.2.3')
        fields=dict(line.split(' = ',1) for line in profile().splitlines() if ' = ' in line)
        manual=dict(fields,Address='44.100.1.8')
        del manual['DNS']
        job=dict(version='v',address='44.100.1.8',action='validate',fields=fields,admin=False)
        with patch.object(p,'lan',return_value=p.ip.IPv4Interface('192.168.2.3/24')):
            for client,dest,ok in [('192.168.2.7','192.168.2.3',True),('10.77.0.2','10.77.0.1',False),
                                   ('44.1.2.3','192.168.2.3',False),('192.168.2.7','44.1.2.3',False),('','',False)]:
                self.assertEqual(p.trusted_client({'X-Coto-Wifi':client,'X-Coto-Destination':dest}),ok)
        with patch.object(p,'info',return_value=state),patch.object(p,'check_peer') as peer,patch.object(p,'apply') as apply,patch.object(p,'atomic') as write:
            for values in (fields,manual):
                result=p.action(dict(job,fields=values),trusted=True)
                self.assertNotIn(fields['PrivateKey'],json.dumps(result))
                peer.assert_called_with(p.parse(profile()))
            for action in ('apply','replace','validate','reconnect','disable'):
                with self.assertRaises(p.FieldError):p.action(dict(job,action=action))
            for field,invalid in [('AllowedIPs','192.168.2.0/24'),('PrivateKey','BAD'),('PostUp','bad'),
                                  ('Address','44.1.2.3'),('MTU','0'),('Endpoint','127.0.0.1:80'),
                                  ('PublicKey','x\nPrivateKey=x')]:
                with self.assertRaises(p.FieldError) as err:
                    p.action(dict(job,fields=dict(fields,**{field:invalid})),trusted=True)
                self.assertNotIn(fields['PrivateKey'],str(err.exception))
            apply.assert_not_called()
            write.assert_not_called()
            p.action(dict(job,action='apply'),trusted=True)
            apply.assert_called_once_with(p.parse(profile()),False)
            state['address']='44.100.1.8'
            p.action(dict(job,action='replace',fields=manual),trusted=True)
            self.assertEqual(apply.call_count,2)
            with patch.object(p,'CONF') as cfg:
                cfg.read_bytes.return_value=p.render(p.parse(profile()))
                p.action(dict(version='v',action='reconnect',admin=False),trusted=True)
                self.assertEqual(apply.call_count,3)

    def test_health(self):
        addr='44.100.1.8'
        with patch.object(p.time,'time',return_value=200),patch.object(p,'run',side_effect=['peer 190','inet '+addr+'/32','dev wg44 table 44077']):
            self.assertEqual(p.health(addr),dict(address=True,routing=True,handshake=True,external='Not tested',age=10))
        self.assertFalse(p.health('')['handshake'])

    def test_replace_disable_rollback(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root/'server').mkdir()
        state=root/'profiles'
        state.write_text('{"network":{"peers":[]}}')
        self.enterContext(patch.multiple(p,SAF=root,CONF=root/'wg44.conf',PUBLIC=root/'address',ADMIN=root/'admin',
            PHONE=root/'phone',REV=root/'revision',STATE=state))
        self.enterContext(patch.object(os,'fchmod',create=True))
        commands=[]
        def fake(*args,**kw):
            commands.append(args)
            return 'fake'
        def remote(addr,admin):
            p.atomic(p.PUBLIC,addr.encode() if addr else None,0o644)
            p.atomic(p.ADMIN,b'yes' if admin else None)
        self.enterContext(patch.object(p,'run',side_effect=fake))
        self.enterContext(patch.object(p,'guard'))
        self.enterContext(patch.object(p,'reload_web'))
        self.enterContext(patch.object(p,'update_remote',side_effect=remote))
        self.enterContext(patch.object(p.time,'sleep'))
        health=self.enterContext(patch.object(p,'health',return_value=dict(handshake=True,address=True,routing=True)))
        # Isolate this fixture even if the test host has a real wg44.
        device=root/'wg44'
        self.enterContext(patch.object(p,'Path',side_effect=lambda path:
            device if path=='/sys/class/net/wg44' else Path(path)))
        device.mkdir()
        with self.assertRaisesRegex(ValueError,'unmanaged interface'):
            p.apply(p.parse(profile()))
        self.assertFalse(p.CONF.exists())
        device.rmdir()
        p.apply(p.parse(profile()))
        self.assertEqual(p.public(),'44.100.1.8')
        self.assertFalse(p.ADMIN.exists())
        previous=p.CONF.read_bytes()
        health.return_value['handshake']=False
        with self.assertRaises(ValueError):p.apply(p.parse(profile('44.100.1.9')),True)
        self.assertEqual(previous,p.CONF.read_bytes())
        self.assertEqual(p.public(),'44.100.1.8')
        self.assertFalse(p.ADMIN.exists())
        health.return_value['handshake']=True
        p.apply(p.parse(profile('44.100.1.9')),True)
        self.assertEqual(p.validated(p.CONF.read_bytes())['addr'],'44.100.1.9')
        self.assertTrue(p.ADMIN.exists())
        with patch.object(p,'current',return_value='radio'),patch.object(p,'lan',return_value=p.ip.IPv4Interface('10.1.1.2/24')):
            self.assertNotIn(p.parse(profile())['key'],json.dumps(p.info()))
        p.apply(None)
        self.assertFalse(p.CONF.exists() or p.PUBLIC.exists() or p.ADMIN.exists())
        self.assertNotIn(p.parse(profile())['key'],str(commands))

if __name__=='__main__':unittest.main()
