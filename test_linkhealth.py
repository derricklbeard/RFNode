"""Offline network health checks. All commands, including reboot, are simulated."""
import json
import io
from urllib.parse import urlencode
import os
from pathlib import Path
import sys
import tempfile
import subprocess
import unittest
from unittest.mock import patch,Mock

sys.path.insert(0,str(Path(__file__).resolve().parent))
import linkhealth as link
import portal
from coto import build,packages
import runtime_manifest as manifest

WIFI=dict(dst='default',dev='wlan0',flags=[])
WG=dict(dst='default',dev='wg44',table='44077',flags=[])
UUID='00000000-0000-0000-0000-000000000001'
REBOOT=('systemctl','--no-block','reboot')
RESTART=('systemctl','--no-block','restart','NetworkManager.service')

class PackageSetup(unittest.TestCase):
    def test_base_retry(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        target=root/'opt'/'bench1'
        for name in ('pilinbpq64','probe.py','bpq32.cfg'):(root/name).write_bytes(name.encode())
        installed=False
        def read(*args):
            return 'install ok installed' if installed and args[0]=='dpkg-query' else ''
        def simulate(*args):
            nonlocal installed
            if 'install' in args and '--simulate' not in args and not installed:
                installed=True
                raise OSError('power loss')
        self.enterContext(patch.multiple(build,HERE=root,ROOT=target,check=lambda:True,
            read=read,run=simulate,validate=lambda data:self.assertEqual(data,b'pilinbpq64')))
        self.enterContext(patch.object(os,'geteuid',return_value=0,create=True))
        self.enterContext(patch.object(os,'sync',create=True))
        self.enterContext(patch.object(Path,'glob',return_value=[]))
        if os.name=='nt':self.enterContext(patch.object(Path,'symlink_to'))
        installed=True
        with self.assertRaisesRegex(SystemExit,'Existing Dire Wolf'):build.install()
        installed=False
        with self.assertRaisesRegex(OSError,'power loss'):build.install()
        self.assertFalse(target.exists())
        import shutil
        copy=shutil.copyfile
        for filename in ('bpq32.cfg','probe.py'):
            def interrupt(src,dst):
                if src.name==filename:raise OSError('copy failed')
                return copy(src,dst)
            with patch.object(shutil,'copyfile',side_effect=interrupt):
                with self.assertRaisesRegex(OSError,'copy failed'):build.install()
            self.assertFalse(target.exists())
        build.install()
        with patch.object(build,'run',side_effect=AssertionError('unexpected APT')):
            build.install()
            (target/'probe.py').write_bytes(b'wrong')
            with self.assertRaises(ValueError):build.install()
            (root/'.coto-base-owner').unlink()
            with self.assertRaisesRegex(SystemExit,'No overwrite'):build.install()

    def test_inventory(self):
        rows=['installed\t'+n+'\tarm64\t1' for n in sorted(packages.REQUIRED)]
        current=packages.inventory('\n'.join(reversed(rows)))
        self.assertEqual(current,packages.inventory('\n'.join(rows)))
        with self.assertRaises(ValueError):packages.inventory('\n'.join(rows[1:]))
        self.assertFalse(packages.drift(current,current))
        self.assertEqual(packages.drift(current,current.replace('nginx\tarm64\t1','nginx\tarm64\t2')),
                         {'nginx:arm64':('1','2')})
        path=Path(self.enterContext(tempfile.TemporaryDirectory()))/'packages.tsv'
        with patch.object(subprocess,'check_output',return_value='\n'.join(rows)):
            packages.record(path)
        self.assertEqual(path.read_text(),current)

    def test_private_manifest(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in manifest.DIRECT|{manifest.ARCHIVE,'scope_math.c'}:(root/name).touch()
        manifest.check_inputs(root,generated=True)
        for extra in ('fixture.bak','stale.service'):
            (root/extra).touch()
            with self.assertRaises(ValueError):manifest.check_inputs(root,generated=False)
            (root/extra).unlink()
        (root/'scope_math.so').unlink()
        with self.assertRaises(ValueError):manifest.check_inputs(root,generated=True)

    def test_runtime_install(self):
        setup=(Path(__file__).resolve().parent/'private/setup.sh').read_text()
        start=setup.index('install_runtime()')
        self.assertLess(setup.index('guard-install.sh'),start)
        self.assertEqual(setup.count('apt-get '),1)
        script=setup[start:setup.index('\ninstall_runtime\n',start)]
        # Run only the package function. No host commands are on its PATH.
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        def stub(name,body):
            path=root/name
            path.write_bytes(('#!/bin/sh\n'+body+'\n').encode())
            path.chmod(0o755)
        stub('systemctl','echo systemctl "$@"')
        stub('apt-get','echo apt-get "$@"; exit "$RESULT"')
        stub('dpkg-query','case " $LIBS " in *" $3 "*) echo installed;; *) exit 1;; esac')
        def run(libs='',result=0):
            p=subprocess.run(['sh','-c','set -eu\nPATH=$PWD\n'+script+'\ninstall_runtime\necho done'],
                             cwd=root,env=dict(os.environ,LIBS=libs,RESULT=str(result)),
                             capture_output=True,text=True,timeout=10)
            self.assertEqual(p.returncode,result,p.stderr)
            return p.stdout.splitlines()
        apt='apt-get -y --no-install-recommends --no-remove install '
        fresh=['systemctl mask nginx.service',apt+'nginx libfftw3-single3 libpulse0 avahi-utils socat iw']
        self.assertEqual(run(result=100),fresh)
        self.assertEqual(run(),fresh+['done'])
        for name in ('nginx','iw'):stub(name,'exit 0')
        self.assertEqual(run('libpulse0'),[apt+'libfftw3-single3 avahi-utils socat','done'])
        stub('socat','exit 0')
        self.assertEqual(run('libpulse0 libfftw3-single3 avahi-utils'),['done'])

class Onboarding(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(portal,DONE=self.root/'done',STAGE=self.root/'stage',
            CONNECTIONS=self.root,networks=[],new=None,password='fixture-key'))
        self.enterContext(patch.object(portal,'cmd',side_effect=AssertionError('unexpected command')))

    def request(self,host=portal.ip,client='192.168.50.8',**fields):
        h=object.__new__(portal.Handler)
        data=urlencode(fields).encode()
        h.headers={'Host':host,'Content-Length':str(len(data))}
        h.path='/join'
        h.client_address=(client,1234)
        h.rfile,h.wfile=io.BytesIO(data),io.BytesIO()
        h.send_error,h.send_response,h.send_header,h.end_headers=Mock(),Mock(),Mock(),Mock()
        if fields:h.do_POST()
        else:h.do_GET()
        return h

    def test_scan_and_portal(self):
        portal.networks=portal.network_options('Cafe:WPA2:33\nCafe:WPA2:98\nA&B:West:WPA2:85\n'
            'Open:--:99\nWork:WPA2 802.1X:70\nCOTO-SETUP:WPA2:100\n')
        self.assertEqual(portal.networks,['Cafe','A&B:West'])
        form=self.request()
        self.assertIn(b'A&amp;B:West',form.wfile.getvalue())
        self.assertNotIn(b'fixture-key',form.wfile.getvalue())
        self.request(host='captive.apple.com').send_response.assert_called_once_with(302)
        self.request(client='192.168.4.2').send_error.assert_called_once_with(403)
        fields=dict(t=portal.token,pw='Fixture 123',selected='Cafe')
        self.request(**dict(fields,t='expired')).send_error.assert_called_once_with(400)
        self.request(**fields,hostname='bad.name').send_error.assert_called_once_with(400)
        self.request(**fields,hidden='yes').send_error.assert_called_once_with(400)
        self.request(**fields,ssid='é'*17).send_error.assert_called_once_with(400)
        self.assertIsNone(portal.new)
        self.request(**fields,hostname='Radio-7')
        self.assertEqual(portal.requested,'radio-7')
        self.assertEqual(portal.new,('Cafe','Fixture 123',False))
        self.request(**fields,ssid='Hidden : WiFi',hidden='yes')
        self.assertEqual(portal.new,('Hidden : WiFi','Fixture 123',True))

    def test_join_waits_for_address_without_resubmitting(self):
        with patch('uuid.uuid4',return_value=UUID),patch.object(portal,'connected',side_effect=[False,True]), \
                patch.object(portal,'nm',return_value=UUID) as nm,patch.object(portal.time,'sleep') as wait:
            self.assertTrue(portal.join('New WiFi','Fixture 123'))
            wait.assert_called_once_with(1)
            self.assertEqual(sum('up' in call.args for call in nm.call_args_list),1)

    def test_join_checks_active_uuid(self):
        profile=self.root/(UUID+'.nmconnection')
        with patch('uuid.uuid4',return_value=UUID),patch.object(portal,'connected',return_value=True), \
                patch.object(portal,'nm',return_value='old-profile') as nm:
            self.assertFalse(portal.join('New WiFi','Fixture 123'))
            self.assertFalse(profile.exists())
            nm.assert_called_with('connection','delete','uuid',UUID)
            nm.return_value=UUID
            self.assertTrue(portal.join('New WiFi','Fixture 123',True))
            self.assertIn('hidden=true',profile.read_text())
            self.assertIn(r'ssid=New\sWiFi',profile.read_text())
            self.assertNotIn('Fixture',str(nm.call_args_list))
            if os.name!='nt':self.assertEqual(profile.stat().st_mode&0o777,0o600)

    def test_install_display(self):
        self.assertEqual(portal.install_page(),'bench')
        for stage in ('clock','installing','retry'):
            portal.STAGE.write_text(stage+'\n')
            self.assertEqual(portal.install_page(),stage)
        portal.STAGE.write_text('ready')
        self.assertEqual(portal.install_page(),'bench')
        portal.DONE.touch()
        self.assertEqual(portal.install_page(),'ready')

class HealthTests(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        if not hasattr(os,'fchmod'):self.enterContext(patch.object(os,'fchmod',create=True))
        self.enterContext(patch.object(os,'sync',create=True))
        self.enterContext(patch('builtins.print'))
        self.enterContext(patch.object(link.time,'monotonic',side_effect=lambda:self.now))
        self.wg=self.enterContext(patch.object(link,'tunnel',return_value=('Recent',15)))
        self.commands=[]
        self.routes=json.dumps([WIFI,WG])
        self.state='30 (disconnected)'
        self.enterContext(patch.object(link,'run',side_effect=self.run_command))
        self.health=link.Health(root,root/'status.json')

    def run_command(self,*args):
        self.commands.append(args)
        if args[:2]==('ip','-j'):return self.routes
        if args[:2]==('nmcli','-g'):
            return {'GENERAL.STATE':self.state,'GENERAL.CON-UUID':UUID,
                    'connection.type':'802-11-wireless'}[args[2]]
        return ''

    def tick(self,now,online=True,installed=True,down=lambda:True):
        self.now=now
        if online:self.health.online(now)
        else:self.health.offline(now,installed,down)
        return json.loads(self.health.status.read_text())

    def test_tables_and_interfaces(self):
        for rows,expected in [
            ([],('Missing','Missing')),
            ([dict(WIFI,table='main'),dict(WG,table=44077)],('Present','Present')),
            ([dict(WIFI,table=254),dict(WG,table='main')],('Present','Missing')),
            ([dict(WIFI,dev='eth0'),WG],('Missing','Present')),
            ([dict(WIFI,flags=['linkdown']),dict(WG,flags=['dead'])],('Missing','Missing')),
            ([dict(WIFI,type='unreachable'),dict(WG,type='blackhole')],('Missing','Missing'))]:
            self.routes=json.dumps(rows)
            self.assertEqual(link.default_routes(),expected)
        for bad in (None,'','not json','{}','[{}]'):
            self.routes=bad
            self.assertEqual(link.default_routes(),('Unknown','Unknown'))

    def test_route_loss_and_stale_handshake_are_independent(self):
        self.tick(0)
        self.commands.clear()
        self.routes=json.dumps([WG])
        self.tick(29)
        self.assertFalse(self.commands)
        s=self.tick(30)
        self.assertEqual((s['wifi'],s['route'],s['wg_route'],s['tunnel']),
                         ('Connected','Missing','Present','Recent'))
        self.assertEqual(self.tick(660)['events'],s['events'])
        self.routes=json.dumps([WIFI])
        self.wg.return_value=('Stale',360)
        s=self.tick(690)
        self.assertEqual((s['route'],s['wg_route'],s['tunnel'],s['age']),
                         ('Present','Missing','Stale',360))
        self.assertIn('Wi-Fi IPv4 default route / Present',[e['detail'] for e in s['events']])
        self.wg.return_value=('Unconfigured',None)
        self.assertIsNone(self.tick(720)['wg_route'])
        self.assertEqual(self.commands,[('ip','-j','-N','-4','route','show','table','all','exact','default')]*4)
        self.assertFalse(self.health.lock.exists())

    def test_brief_outage(self):
        self.tick(0)
        self.commands.clear()
        s=self.tick(5,False)
        self.assertEqual((s['wifi'],s['route'],s['wg_route']),('Offline',None,None))
        self.tick(32,False)
        self.assertFalse(self.commands)
        s=self.tick(33)
        self.assertEqual(s['route'],'Present')
        self.assertEqual(s['events'][0]['detail'],'Wi-Fi restored after 28s')

    def test_stages_and_reboot_guard(self):
        self.tick(0)
        self.commands.clear()
        self.tick(10,False)
        self.tick(39,False)
        self.assertFalse(self.commands)
        self.tick(40,False)
        self.assertIn(('nmcli','-w','0','connection','up','uuid',UUID,'ifname','wlan0'),self.commands)
        self.tick(130,False)
        self.assertIn(('nmcli','device','wifi','rescan','ifname','wlan0'),self.commands)
        self.tick(309,False)
        self.assertNotIn(RESTART,self.commands)
        self.tick(310,False)
        self.assertEqual(self.commands.count(RESTART),1)
        self.tick(609,False)
        self.assertNotIn(REBOOT,self.commands)
        self.assertTrue(self.tick(610,False)['guard'])
        self.tick(620)
        self.tick(621,False)
        self.tick(1221,False)
        self.assertEqual(self.commands.count(REBOOT),1)
        self.tick(1230)
        self.assertTrue(self.tick(2129)['guard'])
        self.assertFalse(self.tick(2130)['guard'])

    def test_associating_fallback_and_recovery_before_restart(self):
        self.tick(0,False)
        self.state='70 (connecting)'
        self.tick(30,False)
        self.assertEqual(len(self.commands),1)
        self.state='30 (disconnected)'
        self.tick(60,False)
        self.assertIn(('nmcli','-w','0','device','connect','wlan0'),self.commands)
        self.tick(300,False,down=lambda:False)
        self.assertNotIn(RESTART,self.commands)
        self.tick(600,False,installed=False)
        self.assertNotIn(REBOOT,self.commands)
        self.assertFalse(self.health.lock.exists())

if __name__=='__main__':unittest.main()
