"""Offline Build 29 tests. Only generated credentials, temporary roots and fake services."""
from email.message import Message
import base64
from contextlib import chdir
import io
import json
import re
import ssl
import os
from pathlib import Path
import shutil
import socketserver
import subprocess
import sys
import tarfile
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parent
SRC=ROOT/'private'
sys.path[:0]=[str(SRC),str(ROOT)]
if os.name=='nt':
    # Import Linux handlers for their pure validators only.
    for module in ('pwd','fcntl','termios','grp'):
        sys.modules[module]=types.ModuleType(module)
    socketserver.UnixStreamServer=object
import recovery as r
import safari,device
import themes

USERS=r.WEB+'users'
STARTER=r.WEB+'password'
def encode(obj):
    return json.dumps(obj).encode()

def archive(files,duplicate=None):
    raw=io.BytesIO()
    with tarfile.open(fileobj=raw,mode='w:gz') as t:
        for name in list(files)+([duplicate] if duplicate else []):
            info=tarfile.TarInfo(name)
            info.size=len(files[name])
            t.addfile(info,io.BytesIO(files[name]))
    return raw.getvalue()

def openssl(*args,stdin=None):
    return subprocess.check_output(['openssl',*args],input=stdin,stderr=subprocess.PIPE)

def credentials(password):
    return b'coto:'+openssl('passwd','-6','-stdin',stdin=password)

def certificates(path):
    def issue(*args):
        openssl('req','-new','-newkey','ec','-pkeyopt','ec_paramgen_curve:prime256v1',
                '-nodes','-x509','-days','2',*args)
    issue('-subj','/CN=Fixture CA','-keyout',path/'ca.key','-out',path/'ca.pem',
          '-addext','basicConstraints=critical,CA:TRUE')
    openssl('x509','-in',path/'ca.pem','-outform','DER','-out',path/'local-ca.der')
    openssl('req','-new','-newkey','ec','-pkeyopt','ec_paramgen_curve:prime256v1','-nodes',
            '-subj','/CN=coto.local','-keyout',path/'leaf.key','-out',path/'req')
    (path/'ext').write_text('subjectAltName=DNS:coto.local,IP:'+'44.100.2.3'+'\n')
    openssl('x509','-req','-in',path/'req','-CA',path/'ca.pem','-CAkey',path/'ca.key',
            '-set_serial','42','-days','2','-extfile',path/'ext','-out',path/'leaf.pem')
    def load(name):return (path/name).read_bytes()
    return {r.WEB+'cert.pem':load('leaf.pem'),r.WEB+'key.pem':load('leaf.key'),
            r.WEB+'local-ca.der':load('local-ca.der'),
            **{r.SAF+item:load(Path(item).name) for item in
               ['server/leaf.pem','server/leaf.key','server/ca.pem','server/ca.key',
                'client/ca.pem','client/ca.key']}}

def tunnel(script,name):
    template=(SRC/script).read_text().split(name+' <<EOF\n',1)[1].split('\nEOF',1)[0]
    for token in ('$server','$phone','$peer','$pub','$key'):
        template=template.replace(token,base64.b64encode(bytes(range(32))).decode())
    template=template.replace('127.0.0.1:51820','44.100.2.3:51820')
    if name=='wg44.conf':
        return r.provision.render(dict(addr='44.100.2.3',mtu='1380',keep='20',endpoint='44.100.1.1:44000',
            peer=base64.b64encode(bytes(range(32))).decode(),key=base64.b64encode(bytes(range(1,33))).decode()))
    return (template+'\n').encode()

class Build(unittest.TestCase):
    def check_font(self,source):
        self.assertEqual(source.count('url("/coto-relay.ttf")'),1)
        self.assertNotIn('data:font/',source)
        self.assertIn(themes.license_text,source)

    def test_pages(self):
        helper=(ROOT/'radio-tabs.js').read_text()
        for page in themes.pages:
            html=themes.render(SRC/page)
            self.check_font(html)
            self.assertEqual(html.count(helper),int(page in ('dashboard.html','ports.html','radio.html')))

    def test_shared_font(self):
        with tempfile.TemporaryDirectory() as tmp,chdir(tmp):
            out=Path('work/private')
            out.mkdir(parents=True)
            for name in ('bpq-style.css','bpq-appearance.js','xara-style.css'):
                shutil.copyfile(ROOT/name,out.parent/name)
            themes.write_bpq()
            self.assertEqual((out/'coto-relay.ttf').read_bytes(),(ROOT/'BlackOpsOne-Regular.ttf').read_bytes())
            for name in ('coto-bpq.css','coto-xara.css'):
                self.check_font((out/name).read_text(encoding='utf8'))

    def test_font_cache_scope(self):
        for name in ('nginx.conf','safari-nginx.conf'):
            config=(SRC/name).read_text(encoding='utf8')
            before,route=config.split('location = /coto-relay.ttf {')
            route=route.split('}',1)[0]
            self.assertIn('add_header Cache-Control "no-store" always;',before)
            self.assertIn('auth_request /_session;',before)
            self.assertNotIn('auth_request off',route)
            self.assertIn('default_type font/ttf;',route)
            self.assertIn('add_header Cache-Control "private, max-age=86400";',route)
            self.assertIn('add_header X-Frame-Options SAMEORIGIN always;',route)
            self.assertIn('add_header Referrer-Policy same-origin always;',route)

class BrowserAccess(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(safari,'ROOT',self.root))
        self.enterContext(patch.object(os,'fchown',create=True))
        if os.name=='nt':self.enterContext(patch.object(os,'fchmod',create=True))
        self.allow=self.root/'allowed.map'
        self.allow.write_bytes(b'')

    @unittest.skipUnless(shutil.which('sh'),'Requires a POSIX shell')
    def test_local_issuer_is_unique_and_survives_restart(self):
        script=(SRC/'local-cert.sh').read_text()
        script=script.replace('cd /etc/coto-web','').replace('/run/coto-local.', './coto-local.')
        script=script.replace('/usr/local/lib/coto/COTO-local.cer','COTO-local.cer')
        script=re.sub(r'(?m)^    ip=\$.*$', '    ip=192.0.2.17',script)
        for path in ('/etc/','/usr/','/run/','ip -4'):self.assertNotIn(path,script)
        issuers=[]
        for folder in ('first','reimage'):
            d=self.root/folder
            d.mkdir()
            def run(*args):
                return subprocess.check_output(['openssl',*args],cwd=d)
            for attempt in range(2):
                subprocess.run(['sh','-eu','-s','coto','192.0.2.17'],input=script.encode(),cwd=d,check=True,capture_output=True)
                files=[(d/name).read_bytes() for name in ('COTO-local.cer','cert.pem','key.pem')]
                if attempt:self.assertEqual(files,original)
                else:original=files
            run('x509','-inform','DER','-in','COTO-local.cer','-out','ca.pem')
            issuers.append(run('x509','-in','ca.pem','-noout','-subject'))
            run('verify','-CAfile','ca.pem','-verify_ip','192.0.2.17','cert.pem')
            self.assertFalse((d/'ca.key').exists())
            subprocess.run(['sh','-eu','-s','bench-2','10.1.1.7'],input=script.encode(),cwd=d,check=True,capture_output=True)
            self.assertEqual(original[0],(d/'COTO-local.cer').read_bytes())
            run('verify','-CAfile','ca.pem','-verify_ip','10.1.1.7','cert.pem')
            run('verify','-CAfile','ca.pem','-verify_hostname','bench-2.local','cert.pem')
        self.assertNotEqual(*issuers)

    def test_password_replacement_and_failure(self):
        from unittest.mock import Mock
        login=r.login
        def digest(text,salt=None):
            args=['-salt',salt] if salt else []
            return openssl('passwd','-6',*args,'-stdin',stdin=text.encode()+b'\n').decode().strip()
        users,starter=self.root/'users',self.root/'password'
        self.enterContext(patch.multiple(login,ROOT=self.root,USERS=users,STARTER=starter,
                                         fcntl=Mock(),digest=digest))
        old,new='FixtureStarter123','FixtureChanged123'
        login.change(None,old,starter=True)
        initial=users.read_bytes()
        save=login.save
        def fail_users(path,text,mode):
            if path==users:raise OSError('write')
            save(path,text,mode)
        with patch.object(login,'save',side_effect=fail_users):
            with self.assertRaises(OSError):login.change(old,new)
            with self.assertRaises(OSError):login.change(None,new,starter=True)
        self.assertEqual(starter.read_text().strip(),old)
        self.assertEqual(users.read_bytes(),initial)
        login.change(old,new)
        self.assertFalse(starter.exists())
        with self.assertRaises(ValueError):login.change(old,'OtherFixture123')
        self.assertEqual(users.read_text().strip(),'coto:'+digest(new,users.read_text().split('$')[2]))

    def test_registry_rollback(self):
        with patch.object(safari.subprocess,'run') as run:
            safari.apply_devices({'phone':'A1'})
            for failures in ([OSError('nginx check')],[None,OSError('restart'),None]):
                run.side_effect=failures
                with self.assertRaises(OSError):safari.apply_devices({})
                self.assertEqual(safari.read_devices(),{'phone':'A1'})
            run.side_effect=None
            write=safari.atomic
            def fail_registry(path,data):
                if path.name=='devices.json':raise OSError('write')
                write(path,data)
            with patch.object(safari,'atomic',side_effect=fail_registry):
                with self.assertRaises(OSError):safari.apply_devices({'phone':'A1','laptop':'B2'})
            self.assertEqual(safari.read_devices(),{'phone':'A1'})
            self.allow.write_bytes(b'')
            with self.assertRaises(ValueError):safari.read_devices()

    def test_download_expiry(self):
        with patch.object(device.subprocess,'run') as timer:
            first=device.publish(self.root,'phone',1,b'old')
            second=device.publish(self.root,'phone',1,b'new')
            self.assertEqual([c.args[0][-1] for c in timer.call_args_list],[str(first),str(second)])
            first.unlink()
            self.assertEqual(second.read_bytes(),b'new')
            timer.side_effect=OSError('timer')
            with self.assertRaises(OSError):device.publish(self.root,'phone',1,b'failed')
            self.assertEqual(set(self.root.iterdir()),{second,self.allow})

    def handshake(self,client):
        # Two in-memory TLS endpoints, with no network listener.
        server=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.load_cert_chain(self.root/'server/leaf.pem',self.root/'server/leaf.key')
        server.load_verify_locations(self.root/'client/ca.pem')
        server.verify_mode=ssl.CERT_REQUIRED
        incoming,outgoing=ssl.MemoryBIO(),ssl.MemoryBIO()
        peer=server.wrap_bio(incoming,outgoing,server_side=True)
        browser=client.wrap_bio(outgoing,incoming,server_hostname=safari.PUBLIC)
        for _ in range(10):
            for endpoint in (browser,peer):
                try:endpoint.do_handshake()
                except ssl.SSLWantReadError:continue
                if endpoint is peer:return peer.getpeercert()['serialNumber']
        self.fail('Incomplete TLS handshake')

    def test_separate_client_identities(self):
        with patch.object(safari,'openssl',side_effect=openssl):
            safari.initialize()
            def session():
                return ssl.create_default_context(cafile=str(self.root/'server/ca.pem'))
            with self.assertRaises(ssl.SSLError):self.handshake(session())
            browsers={}
            for label in ('laptop','phone'):
                work=self.root/label
                work.mkdir()
                serial=safari.issue(self.root/'client',label,'clientAuth',work)
                browsers[label]=session()
                browsers[label].load_cert_chain(work/'leaf.pem',work/'leaf.key')
                self.assertEqual(self.handshake(browsers[label]),serial)
                with patch.object(safari.subprocess,'run'):
                    safari.apply_devices(dict(safari.read_devices(),**{label:serial}))
            devices=safari.read_devices()
            self.assertNotEqual(devices.pop('phone'),devices['laptop'])
            with patch.object(safari.subprocess,'run'):safari.apply_devices(devices)
            for label,client in browsers.items():
                entry=(self.handshake(client)+' 1;').encode()
                self.assertEqual(entry in self.allow.read_bytes().splitlines(),label=='laptop')

    def test_login_scope_expiry_and_stream_revocation(self):
        import socket,threading,stream_gate
        from unittest.mock import Mock
        login=r.login
        self.enterContext(patch.multiple(login,sessions={},watches={}))
        def request(path,token='',scope='station.local:',password='synthetic credentials'):
            h=object.__new__(login.Handler)
            body=encode(dict(user='coto',password=password)) if path=='login' else b''
            h.path='/'+path
            h.headers=Message()
            for k,v in [('Content-Type','application/json'),('Content-Length',str(len(body))),
                        ('X-Coto-Token',token),('X-Coto-Scope',scope),('X-COTO-Action',path),
                        ('Authorization','Basic ignored')]:h.headers[k]=v
            h.rfile=io.BytesIO(body)
            h.wfile=io.BytesIO()
            h.send_header=Mock()
            h.send_response=Mock()
            h.end_headers=Mock()
            if path=='check':h.do_GET()
            else:h.do_POST()
            return h.send_response.call_args.args[0],dict(c.args for c in h.send_header.call_args_list)
        with patch.object(login,'verify',side_effect=lambda u,p:p=='synthetic credentials'):
            self.assertEqual(request('login',password='wrong')[0],401)
            status,headers=request('login')
            self.assertEqual(status,204)
            cookie=headers['Set-Cookie']
            for attr in ('__Host-coto=','Secure','HttpOnly','SameSite=Strict','Path=/'):self.assertIn(attr,cookie)
            token=cookie.split(';')[0].split('=')[1]
            other=login.issue('station.local:')
            self.assertEqual(request('check',token)[0],204)
            self.assertEqual(request('check',token,'192.168.4.33:')[0],401)
            self.assertEqual(request('check',token,'station.local:serial')[0],401)
            self.assertEqual(request('check')[0],401)
            streams=[]
            for _ in range(2):
                pairs=[socket.socketpair() for _ in range(3)]
                for pair in pairs:
                    for sock in pair:
                        self.enterContext(sock)
                        sock.settimeout(2)
                (owner,watch),(client,front),(back,server)=pairs
                watch.sendall(f'GET /watch HTTP/1.0\r\nX-Coto-Token: {token}\r\nX-Coto-Scope: station.local:\r\n\r\n'.encode())
                login.Handler(owner,('127.0.0.1',0),None)
                owner.close()
                self.assertEqual(watch.recv(2),b'OK')
                thread=threading.Thread(target=stream_gate.pump,args=(watch,front,back),daemon=True)
                thread.start()
                client.sendall(b'ping')
                self.assertEqual(server.recv(4),b'ping')
                server.sendall(b'pong')
                self.assertEqual(client.recv(4),b'pong')
                streams.append(thread)
            self.assertEqual(request('logout',token)[0],204)
            for thread in streams:
                thread.join(2)
                self.assertFalse(thread.is_alive())
            self.assertEqual(request('check',token)[0],401)
            self.assertEqual(request('check',other)[0],204)
            with patch.object(login.time,'monotonic',return_value=login.time.monotonic()+login.TTL+1):
                self.assertEqual(request('check',other)[0],401)

    def test_logout(self):
        from unittest.mock import Mock
        for action,status in [('logout',204),('password',403),('',403)]:
            h=object.__new__(r.login.Handler)
            h.path='/logout'
            token=r.login.issue('test')
            h.headers=Message()
            for k,v in [('X-COTO-Action',action),('X-Coto-Token',token),('X-Coto-Scope','test')]:
                h.headers[k]=v
            h.send_response=Mock()
            h.send_header=Mock()
            h.end_headers=Mock()
            h.wfile=io.BytesIO()
            h.do_POST()
            h.send_response.assert_called_once_with(status)
            self.assertEqual(r.login.authenticated(token,'test'),status!=204)
            if status==204:h.send_header.assert_any_call('Set-Cookie',r.login.COOKIE+'='+r.login.ATTR+'; Max-Age=0')
            r.login.revoke(token)
        for page in themes.pages:
            self.assertIn('/session.js',themes.render(SRC/page))
        for name in ('nginx.conf','safari-nginx.conf'):
            cfg=(SRC/name).read_text(encoding='utf8')
            route=cfg.split('location = /logout {')[1].split('}')[0]
            self.assertIn('proxy_set_header Authorization "";',route)
            self.assertIn('proxy_set_header Cookie "";',route)
            self.assertIn('proxy_pass http://unix:/run/coto-password.sock:/logout;',route)

    def test_launchers_and_auth_boundaries(self):
        page=themes.render(SRC/'dashboard.html').split('id="console-heading"')[1].split('id="account"')[0]
        links=re.findall(r'<a href="([^"]+)" target="_blank" rel="noopener">',page)
        self.assertEqual(len(links),14)
        for name in ('nginx.conf','safari-nginx.conf'):
            cfg=(SRC/name).read_text(encoding='utf8')
            self.assertIn('auth_request /_session;',cfg)
            self.assertNotIn('auth_basic',cfg)
            self.assertEqual(re.findall(r'location = (\S+) \{\s*(?:internal;\s*)?auth_request off;',cfg),
                             ['/signin.html','/_session','/login'])
            self.assertIn('proxy_pass http://unix:/run/coto-password.sock:/check;',cfg)
            self.assertIn('proxy_set_header X-Coto-Token $coto_token;',cfg)
            self.assertIn('proxy_pass http://$xara_backend/$asset;',cfg)
            route=cfg.split('location / {')[-1]
            self.assertIn('proxy_pass http://$bpq_backend$request_uri;',route)
            self.assertIn('proxy_set_header Cookie $app_cookies;',route)
            self.assertIn('proxy_set_header Authorization "";',route)
            self.assertNotIn('proxy_set_header Cookie "";',route)
            pattern=next(line.strip().split()[0][1:] for line in cfg.splitlines()
                         if '~^cross-site:GET:navigate:document:1:' in line)
            for path in links:self.assertRegex('cross-site:GET:navigate:document:1:'+path,pattern)
        self.assertIn('ssl_verify_client on;',cfg)
        self.assertIn('if ($authorized_device = 0) { return 403; }',cfg)
        self.assertIn('location ^~ /enroll/ { return 404; }',cfg)

class UnitSnapshot(unittest.TestCase):
    def test_snapshot(self):
        rows=[]
        for job in r.JOBS:
            unit=job if '.' in job else job+'.service'
            state='active' if job in ('coto-web','coto-password.socket','coto-password.service') else 'inactive'
            rows.append(f'Id={unit}\nLoadState=loaded\nActiveState={state}')
        with patch.object(subprocess,'check_output',return_value='\n\n'.join(rows)) as show:
            self.assertEqual(r.active_jobs(),['coto-password.socket','coto-web'])
            show.return_value=rows[0]
            with self.assertRaises(ValueError):r.active_jobs()

class Recovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            cls.certs=certificates(Path(tmp))
        cls.login=credentials(b'FakeBackup1234\n')
        cls.current=credentials(b'FakeCurrent1234\n')

    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=root=Path(temp.name)
        self.commands=[]
        self.enterContext(patch.object(r,'active_jobs',return_value=['coto-web','coto-password.socket']))
        def fake_run(*args):
            self.commands.append(args)
            if args[0]=='nginx' and '-p' in args:
                config=Path(args[-1]).read_text(encoding='utf8')
                self.assertNotIn(' /etc/coto-',config)
                self.assertNotIn('pid /run/',config)
        self.enterContext(patch.object(r,'run',side_effect=fake_run))
        self.enterContext(patch.object(r.os,'fchown',create=True))
        if os.name=='nt':
            self.enterContext(patch.object(r.os,'fchmod',create=True))
            self.enterContext(patch.object(r.login,'digest',side_effect=lambda text,salt:
                openssl('passwd','-6','-salt',salt,'-stdin',stdin=text.encode()+b'\n').decode().strip()))
        (root/'var/backups').mkdir(parents=True)
        for name in r.FILES|r.APPS|{r.PUBLIC_CA,'var/lib/coto-done'}:
            (root/name).parent.mkdir(parents=True,exist_ok=True)
            if name not in r.OPTIONAL:(root/name).touch()
        for name in (*r.CONFIGS,'vpn.sh','activate44.sh','bpq32.cfg'):
            shutil.copyfile(SRC/name,root/r.LIB/name)
        (root/USERS).write_bytes(self.current)
        (root/STARTER).write_bytes(b'FakeCurrent1234\n')
        (root/'var/lib/linbpq/linmail.cfg').write_text(
            'main :\n{\n  BBSApplNum = 1;\n  BBSName = "TEST";\n  SYSOPCall = "TEST";\n};\n')
        (root/'var/lib/linbpq/chatconfig.cfg').write_text('Chat :\n{\n  ApplNum = 2;\n};\n')
        (root/'var/lib/linbpq/UIUtil.cfg').unlink()
        self.state=json.loads((SRC/'profiles.json').read_bytes())
        self.state['station']['call']='W1XYZ'
        self.state['profiles']['FTX-1 HF'].pop('setup')
        self.state['profiles']['FTX-1 HF'].update(audio='Fake',serial='/dev/serial/by-id/fake-if01-port0')
        self.state.update(active='FTX-1 HF',enabled=['FTX-1 HF'],pins={'FTX-1 HF':['fake']},services={'6':3})
        self.state['station']['sysop']='W1ABC'
        self.files={**self.certs,USERS:self.login,r.RADIO:encode(self.state),
                    r.SAF+'allowed.map':b'AB12 1;\n',r.SAF+'devices.json':b'{"test":"AB12"}',
                    r.WG+'wg0.conf':tunnel('vpn.sh','wg0.conf'),
                    r.WG+'wg44.conf':tunnel('activate44.sh','wg44.conf'),
                    r.BPQ:(SRC/'bpq32.cfg').read_bytes().replace(b'SECURETELNET=1',b'SECURETELNET=1\n USER=W1ABC,Example1,W1ABC'),
                    r.USAGE:encode(r.meter.DEFAULT),
                    r.HISTORY:encode(dict(since=1,days={'2026-01-01':dict(all=3,cell=2,apps={'ssh':1})},
                                          recent={'300':dict(all=3,cell=2)}))}
    def snapshot(self):
        return {p.relative_to(self.root):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}

    def test_restore_disarms_retired_beacon(self):
        ui=self.root/'var/lib/linbpq/UIUtil.cfg'
        ui.write_bytes(b'main :\n{\n  UIUtil :\n  {\n    Port9 :\n    {\n      Interval = 5;\n    };\n  };\n};\n')
        r.recover(archive(self.files),self.root,'restore',True)
        self.assertEqual(ui.read_bytes().count(b'Interval = 0;'),9)

    def test_selective_restore(self):
        self.files[STARTER]=b'FakeBackup1234\n'
        before={n:(self.root/n).stat().st_ino for n in r.CREDENTIALS}
        r.recover(archive(self.files),self.root,'restore',True)
        self.assertEqual(before,{n:(self.root/n).stat().st_ino for n in r.CREDENTIALS})
        self.assertEqual((self.root/USERS).read_bytes(),self.current)
        self.assertEqual((self.root/STARTER).read_bytes(),b'FakeCurrent1234\n')
        self.assertFalse(list((self.root/'var/backups').rglob('users')))
        state=json.loads((self.root/r.RADIO).read_bytes())
        self.assertEqual((state['active'],state['enabled']),('Network only',[]))
        self.assertNotIn('pins',state)
        self.assertEqual(state['services'],{'6':3})
        self.assertEqual(state['profiles']['FTX-1 VHF']['rx_channel'],'left')
        self.assertIn(b'USER=W1ABC,Example1,W1ABC',(self.root/r.BPQ).read_bytes())
        self.assertIn('SYSOPCall = "W1ABC"',(self.root/'var/lib/linbpq/linmail.cfg').read_text())
        self.assertEqual((self.root/r.PUBLIC_CA).read_bytes(),self.files[r.WEB+'local-ca.der'])
        self.assertIn(('systemctl','enable','--now','wg-quick@wg44'),self.commands)

    def test_no_starter_or_archived_login(self):
        (self.root/STARTER).unlink()
        del self.files[USERS]
        for action in ('check','restore'):
            stdin=types.SimpleNamespace(buffer=io.BytesIO(base64.encodebytes(archive(self.files))))
            with patch.object(sys,'stdin',stdin):
                r.main([action,'--keep-dashboard-password'],self.root)
        self.assertFalse((self.root/STARTER).exists())
        self.assertEqual((self.root/USERS).read_bytes(),self.current)

    def test_full_restore(self):
        history=json.loads(self.files[r.HISTORY])
        self.files[r.HISTORY]=encode(dict(history,cursor={'boot':'previous'}))
        r.recover(archive(self.files),self.root,'restore')
        self.assertEqual(json.loads((self.root/r.HISTORY).read_bytes()),history)
        self.assertEqual((self.root/USERS).read_bytes(),self.login)
        self.assertFalse((self.root/STARTER).exists())

    def test_check_only(self):
        self.files[STARTER]=b'FakeBackup1234\n'
        before=self.snapshot()
        r.recover(archive(self.files),self.root,'check')
        self.assertEqual(before,self.snapshot())
        self.assertEqual([cmd[0] for cmd in self.commands],['nginx','nginx'])

    def test_phone_pair(self):
        self.files[r.WG+'coto-phone.conf']=tunnel('vpn.sh','coto-phone.conf')
        with patch.object(subprocess,'check_output',return_value=base64.b64encode(bytes(range(32)))+b'\n') as wg:
            r.validate_tunnels(self.files,self.root/r.LIB)
            self.assertEqual(wg.call_count,2)
            self.assertEqual(wg.call_args.args[0],['wg','pubkey'])
            wg.return_value=b'unrelated\n'
            self.reject(archive(self.files))

    def test_selective_still_validates_other_state(self):
        del self.files[USERS]
        self.files[r.RADIO]=encode({**self.state,'services':{'5':9}})
        before=self.snapshot()
        with self.assertRaises(ValueError):
            r.recover(archive(self.files),self.root,'restore',True)
        self.assertFalse(self.commands)
        self.assertEqual(before,self.snapshot())

    def test_full_restore_with_starter(self):
        self.files[STARTER]=b'FakeBackup1234\n'
        r.recover(archive(self.files),self.root,'restore')
        self.assertEqual((self.root/STARTER).read_bytes(),self.files[STARTER])
        self.assertEqual((self.root/USERS).read_bytes(),self.login)

    def test_fresh_install_guards(self):
        (self.root/'var/lib/coto-done').unlink()
        self.reject(archive(self.files))
        (self.root/'var/lib/coto-done').touch()
        (self.root/r.WG/'wg44.conf').touch()
        self.reject(archive(self.files))
        self.assertFalse(self.commands)

    def reject(self,raw):
        before=self.snapshot()
        with self.assertRaises((ValueError,KeyError,TypeError,subprocess.CalledProcessError,tarfile.TarError)):
            r.recover(raw,self.root,'restore')
        self.assertEqual(before,self.snapshot())
        self.assertFalse(list((self.root/'var/backups').iterdir()))
        self.assertFalse(any(cmd[0]=='systemctl' for cmd in self.commands))

    def test_malformed(self):
        for key,bad in [(USERS,b'coto:$6$'),(USERS,self.login+self.login),(STARTER,b'WrongPassword123\n'),
                        (r.USAGE,b'{}'),(r.HISTORY,b'{"since":1,"days":{},"recent":{"300":{"all":-1,"cell":0}}}'),
                        (r.HISTORY,b'{"since":1,"days":{"2026-01-01":{"all":3,"cell":1,"apps":{"ssh":true}}},"recent":{}}'),
                        (r.RADIO,b'{"active":1,"active":2}'),(r.BPQ,self.files[r.BPQ].replace(b'Example1',b'')),
                        (r.BPQ,self.files[r.BPQ].replace(b'SECURETELNET=1',b'SECURETELNET=0')),
                        (r.SAF+'allowed.map',b'ABCD 1;\n'),(r.WEB+'key.pem',self.files[r.SAF+'server/ca.key']),
                        (r.WG+'wg44.conf',b'broken'),(r.WG+'wg0.conf',b'')]:
            with self.subTest(key=key):
                self.reject(archive({**self.files,key:bad}))
        self.reject(archive(self.files,r.RADIO))
        self.reject(archive({k:v for k,v in self.files.items() if k!=USERS}))
        self.reject(b'not a tarball')

    def test_invalid_profiles(self):
        for change in [dict(services={'1':True}),dict(services={'1':8}),dict(services={'99':3}),
                       dict(assigned={'5':'unknown'}),dict(enabled=['unknown']),dict(active='unknown')]:
            self.reject(archive({**self.files,r.RADIO:encode({**self.state,**change})}))
        self.state['profiles']['FTX-1 HF']['serial']='invalid'
        self.reject(archive({**self.files,r.RADIO:encode(self.state)}))

    def test_legacy(self):
        state=self.state
        state['station'].pop('extra_ports')
        state['station']['port_order']=[1,2,3,4,5,6]
        state['profiles']={n:state['profiles'][n] for n in ['Network only','FTX-1 HF']}
        state['profiles']['FTX-1 HF']['rf_port']=4
        state['assigned']={'4':'FTX-1 HF'}
        data=r.read(archive({**self.files,r.RADIO:encode(state)}))
        self.assertEqual(json.loads(data[r.RADIO])['assigned'],{'5':'FTX-1 HF'})

    def test_application_failure_before_stop(self):
        (self.root/'var/lib/linbpq/chatconfig.cfg').write_bytes(b'invalid')
        self.reject(archive(self.files))

    def test_staged_nginx_failure(self):
        r.run.side_effect=subprocess.CalledProcessError(1,'nginx')
        self.reject(archive(self.files))
        self.assertEqual(r.run.call_args.args[0],'nginx')

    def test_partial_stop(self):
        before=self.snapshot()
        for fail_start in (False,True):
            def fail(*args):
                self.commands.append(args)
                if args[:2]==('systemctl','stop'):raise OSError('partial stop')
                if fail_start and args[:2]==('systemctl','start'):raise OSError('restart')
            r.run.side_effect=fail
            with self.assertRaisesRegex(OSError,'partial stop') as error:
                r.recover(archive(self.files),self.root,'restore')
            self.assertEqual(self.commands[-1],('systemctl','start','coto-web','coto-password.socket'))
            self.assertEqual(bool(getattr(error.exception,'__notes__',[])),fail_start)
            self.assertEqual(before,self.snapshot())

    def test_tunnel_failure_rolls_back(self):
        before=self.snapshot()
        def fail(*args):
            self.commands.append(args)
            if args[:2]==('systemctl','enable'):raise OSError('tunnel failed')
        r.run.side_effect=fail
        with self.assertRaisesRegex(OSError,'tunnel failed'):
            r.recover(archive(self.files),self.root,'restore',True)
        self.assertEqual(self.commands[-4],('systemctl','disable','--now','wg-quick@wg44'))
        self.assertEqual(before,{k:v for k,v in self.snapshot().items() if 'backups' not in k.parts})

    def test_restart_failure_rolls_back(self):
        before=self.snapshot()
        def fail(*args):
            self.commands.append(args)
            if args[:2]==('systemctl','start') and 'linbpq' in args:raise OSError('start failed')
        r.run.side_effect=fail
        with self.assertRaisesRegex(OSError,'start failed'):
            r.recover(archive(self.files),self.root,'restore')
        self.assertEqual(self.commands[-3][:2],('systemctl','stop'))
        self.assertEqual(self.commands[-1],('systemctl','start','coto-web','coto-password.socket'))
        self.assertEqual(before,{k:v for k,v in self.snapshot().items() if 'backups' not in k.parts})

    def test_backup_failure_restarts_without_writing(self):
        before=self.snapshot()
        with patch.object(shutil,'copy2',side_effect=OSError('simulated backup failure')):
            with self.assertRaises(OSError):
                r.recover(archive(self.files),self.root,'restore')
        self.assertEqual(before,self.snapshot())
        self.assertEqual(self.commands[-1][:2],('systemctl','start'))

    def test_rollback_excludes_credentials(self):
        def fail(*args):
            if args[0]=='nginx' and '-p' not in args:raise OSError('simulated failure')
        r.run.side_effect=fail
        before=self.snapshot()
        with self.assertRaises(OSError):
            r.recover(archive(self.files),self.root,'restore',True)
        self.assertEqual(before,{k:v for k,v in self.snapshot().items() if 'backups' not in k.parts})
        self.assertFalse(list((self.root/'var/backups').rglob('users')))

if __name__=='__main__':
    unittest.main()
