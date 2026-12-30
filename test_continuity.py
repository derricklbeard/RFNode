"""Offline station and relay tests. Only synthetic state and ephemeral loopback sockets."""
import asyncio
import copy
from email.message import Message
import io
import json
import os
from pathlib import Path
import socketserver
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

SRC=Path(__file__).resolve().parent/'private'
sys.path.insert(0,str(SRC))
if os.name=='nt':
    for module in ('pwd','fcntl','termios'):
        sys.modules[module]=types.ModuleType(module)
    socketserver.UnixStreamServer=object
import radios,station,telnet_users,network
with patch.dict(sys.modules,status_colors=types.SimpleNamespace(PALETTES={'dead-air':('Test','')})):
    import community

if os.name=='nt':
    # The image uses Linux directory locks. Windows tests use a disposable handle.
    radios.radio_tests.radio_lock=lambda:os.open(os.devnull,os.O_RDONLY)

@unittest.skipIf(os.name=='nt','Linux directory flock')
class UpdateLock(unittest.TestCase):
    def test_radio_lock(self):
        import fcntl
        fd=os.open(SRC,os.O_RDONLY)
        self.addCleanup(os.close,fd)
        other=radios.radio_tests.radio_lock()
        try:
            with self.assertRaises(BlockingIOError):fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        finally:os.close(other)
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with self.assertRaises(ValueError):radios.radio_tests.radio_lock()
        h=object.__new__(radios.Handler)
        h.reply=Mock()
        h.do_POST()
        self.assertEqual(h.reply.call_args.args[0],409)

def fixture():
    state=json.loads((SRC/'profiles.json').read_bytes())
    state['station']['call']='W1XYZ'
    profiles=state['profiles']
    profiles['Example Xara']=dict(profiles['FTX-1 HF'],name='Example Xara',rf_port=1,
                                  modem='xara500',drive_db=-12,bandwidth=500)
    profiles['Example Xara'].pop('baud')
    for key,p in profiles.items():
        if p['mode']=='off' or 'DigiRig' in key:continue
        p.pop('setup',None)
        p.update(audio='Fake'+str(p['rf_port']),serial='/dev/serial/by-id/fake'+str(p['rf_port']))
        state['enabled'].append(key)
    state['active']='FTX-1 HF'
    return station.migrate(state)

class ModemLaunch(unittest.TestCase):
    serial='/dev/serial/by-id/fixture-radio'
    device='plughw:CARD=Fixture,DEV=0'
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(radios,'RUN',root))
        self.enterContext(patch.object(radios,'ALSA_CONFIG',root/'alsa.conf'))
        self.st=fixture()['station']
        self.st['xara_registered_call']=''

    def profile(self,modem,num,band,bw,ptt,rx):
        return dict(name='Fixture',mode='audio',modem=modem,band=band,rf_port=num,
                    bandwidth=bw,drive_db=-12,ptt=ptt,rx_only=rx,audio='Fixture',serial=self.serial)

    def test_native_launches(self):
        for modem,num,band,widths in [
            ('direwolf',5,'HF',[300]),('direwolf',6,'VHF',[1200]),
            ('xara500',1,'HF',[500,2300,2750]),('xarafm',4,'VHF',['narrow','wide']),
            ('xarafm',4,'UHF',['narrow','wide']),('mercury',7,'HF',[500,2300,2750]),
            ('ardop',8,'HF',[200,500,1000,2000])]:
            for bw in widths:
                for ptt in ('RTS','DTR','VOX','CM108'):
                    for rx in (True,False):
                        p=self.profile(modem,num,band,bw,ptt,rx)
                        with self.subTest(modem=modem,band=band,bw=bw,ptt=ptt,rx=rx):
                            if (modem=='ardop' and ptt!='RTS') or (modem!='direwolf' and ptt=='CM108'):
                                with self.assertRaises(ValueError):radios.command(p,True,self.st)
                            else:self.check_launch(p)

    def check_launch(self,p):
        num,modem,rx,ptt,bw=(p[k] for k in ('rf_port','modem','rx_only','ptt','bandwidth'))
        folder=radios.folder(num)
        folder.mkdir(exist_ok=True)
        args=radios.command(p,True,self.st)
        alsa=radios.ALSA_CONFIG.read_text()
        self.assertIn('hw:CARD=Fixture,DEV=0',alsa)
        self.assertIn('type dsnoop',alsa)
        endpoint=str(station.endpoint(num))
        serial=not rx and ptt in ('RTS','DTR')
        playback='null' if rx else self.device
        native=' '.join(args)
        if modem=='direwolf':
            native=(folder/'direwolf.conf').read_text()
            if not rx and bw==300:playback='coto_packet_tx'
            for row in ('ADEVICE coto_rx '+playback,'MODEM '+str(bw),'KISSPORT '+endpoint,
                        'MYCALL '+station.address(self.st)):
                self.assertIn(row,native.splitlines())
            key=[line for line in native.splitlines() if line.startswith('PTT ')]
            self.assertEqual(key,['PTT '+self.serial+' '+ptt] if serial else
                             ['PTT CM108'] if not rx and ptt=='CM108' else [])
        elif modem=='ardop':
            self.assertEqual(args,[radios.ARDOP]+(['--ptt',self.serial] if serial else [])+
                ['--nologfile','--hostcommands',f'ARQBW {bw}MAX',endpoint,'plug:coto_rx',
                 'null' if rx else 'plug:coto_ardop_tx'])
        elif modem=='mercury':
            native=(folder/'mercury.ini').read_text()
            self.assertEqual(args[-8:],['-p',endpoint,'-i','coto_rx','-k','left','-o',playback])
            self.assertIn('tx_gain_db=-12',native)
            self.assertIn('max_keydown_s=30',native)
            self.assertIn('method=serial\ndevice='+self.serial+'\nline='+ptt.lower() if serial else 'method=none',native)
        else:
            for flag,value in [('--hf' if modem=='xara500' else '--fm',str(bw)),('--port',endpoint),
                               ('--drive-db','-12'),('--capture','coto_rx'),('--playback',playback),
                               ('--call',station.address(self.st)),('--ui-port',str(8600+num))]:
                self.assertEqual(args[args.index(flag)+1],value)
            self.assertNotIn('--registered',args)
            self.assertEqual('--radio' in args,not rx)
            self.assertEqual('--ptt' in args,not rx)
            if not rx:self.assertEqual(args[-4:],['--ptt',ptt.lower()+(':'+self.serial if serial else ''),'--ptt-max-s','30'])
        self.assertEqual(self.serial in native,serial)
        self.assertEqual(alsa.count('ttable.0.0 0.251188643'),int(not rx and num in (5,8)))
        block=station.radio_block(num,station.kinds(self.st)[num],self.st,{'slots':{str(num):p}})
        self.assertIn(endpoint,block)
        if modem!='direwolf':
            mode={'narrow':'FM1200','wide':'FM9600'}.get(bw,'BW'+str(bw))
            self.assertIn(f'ARQBW {bw}MAX' if modem=='ardop' else mode,block)
            self.assertNotIn('TXDELAY',block)

    def test_registered_and_direct_capture(self):
        for modem,num,band,bw in [('xara500',1,'HF',500),('xarafm',4,'VHF','wide')]:
            p=self.profile(modem,num,band,bw,'RTS',True)
            for owner in ('','W1ABC',self.st['call']):
                args=radios.command(p,False,dict(self.st,xara_registered_call=owner))
                self.assertEqual('--registered' in args,owner==self.st['call'])
                self.assertNotIn('dsnoop',radios.ALSA_CONFIG.read_text())

    def test_modem_specific_limits(self):
        for modem,port,bw in [('ardop',8,2300),('mercury',7,1000),('xara500',1,200)]:
            with self.assertRaises(ValueError):radios.clean(self.profile(modem,port,'HF',bw,'RTS',True))
        p=self.profile('mercury',7,'HF',2300,'DTR',True)
        self.assertEqual(station.modem_drive(p,-20),-20)
        with self.assertRaises(ValueError):station.modem_drive(p,-21)
        with self.assertRaises(ValueError):radios.clean(dict(p,drive_db=-21))
        self.assertEqual(station.modem_drive(dict(p,modem='xara500'),-30),-30)

    def test_tune_centers_and_bench_eligibility(self):
        import struct
        rt=radios.radio_tests
        for blocks,cycles in [(rt.PACKET_BLOCKS,17),(rt.BLOCKS,15)]:
            pcm=struct.unpack('<480h',blocks[-12])
            self.assertEqual(sum(a<=0<b for a,b in zip(pcm,pcm[1:])),cycles)
        p=self.profile('direwolf',5,'HF',300,'RTS',True)
        rt.validate(radios.clean(p),'tune')
        for changes in [dict(rx_only=False),dict(ptt='VOX'),dict(ptt='CM108')]:
            with self.assertRaises(ValueError):rt.validate(radios.clean(dict(p,**changes)),'tune')

    def test_data_bridges(self):
        self.assertEqual(radios.command(radios.DEFAULT),[])
        for mode,fields,bridge in [('serial',dict(serial=self.serial,rate=19200),'FILE:'+self.serial+',rawer,b19200,echo=0'),
                                   ('tcp',dict(host='192.0.2.1',port=9000),'TCP4:192.0.2.1:9000,connect-timeout=8')]:
            args=radios.command(dict(mode=mode,name='KISS',rf_port=6,**fields),True,self.st)
            self.assertEqual(args,['socat','TCP4-LISTEN:8310,bind=127.0.0.1,reuseaddr',bridge])
        self.assertFalse(radios.ALSA_CONFIG.exists())

class Station(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state=fixture()
        self.st=self.state['station']
        self.pauses=[]
        self.restarts=[]
        self.saved=[]
        self.enterContext(patch.object(station,'PAUSE',self.root/'pause'))
        self.enterContext(patch.object(station,'ACK',self.root/'ack'))
        self.enterContext(patch.object(radios.Handler,'test_token','example'))
        self.enterContext(patch.object(radios,'read_state',side_effect=lambda:copy.deepcopy(self.state)))
        self.enterContext(patch.object(radios,'save',side_effect=self.saved.append))
        self.enterContext(patch.object(radios,'POLICY',self.root/'services'))
        def tick(_):
            if station.PAUSE.exists():
                self.pauses.append(json.loads(station.PAUSE.read_bytes()))
                station.ACK.touch()
            else:station.ACK.unlink(missing_ok=True)
        self.enterContext(patch.object(radios.time,'sleep',side_effect=tick))
        self.enterContext(patch.object(telnet_users,'CONFIG',self.root/'bpq32.cfg'))
        self.enterContext(patch.object(telnet_users,'restart',side_effect=self.restarts.append))
        self.enterContext(patch.object(telnet_users,'replace_config',side_effect=lambda raw,path:path.write_bytes(raw)))
        self.apply=self.enterContext(patch.object(station,'apply',side_effect=telnet_users.reconcile))
        self.render()

    def render(self):
        settings=station.settings(self.state)
        telnet_users.CONFIG.write_bytes(station.render((SRC/'bpq32.cfg').read_bytes(),settings))
        (self.root/'UIUtil.cfg').write_bytes(station.render_ui(None,settings))
        for name,body in [('linmail.cfg',b'main :\n{\n  BBSApplNum = 1;\n  BBSName = "TEST";\n  SYSOPCall = "TEST";\n};\n'),
                          ('chatconfig.cfg',b'Chat :\n{\n  ApplNum = 2;\n};\n')]:
            (self.root/name).write_bytes(station.render_app(name,body,self.st))

    def request(self,action,**fields):
        data=json.dumps(dict({'token':radios.Handler.test_token,'action':action},**fields)).encode()
        h=object.__new__(radios.Handler)
        h.headers=Message()
        h.headers['Content-Type']='application/json'
        h.headers['Content-Length']=str(len(data))
        h.headers['X-COTO-Action']='radio'
        h.rfile=io.BytesIO(data)
        h.do_GET=Mock(return_value=200)
        h.reply=Mock()
        h.do_POST()
        self.last_reply=h.reply.call_args
        return 200 if h.do_GET.called else h.reply.call_args.args[0]

    def test_tune_contact_and_save_after_disconnect(self):
        profile=self.state['profiles']['FTX-1 HF']
        profile.update(rx_only=True,drive_db=-12)
        self.enterContext(patch.multiple(radios.Handler,pending=profile,tune_error='',
            tune_result=None,next_contact=0,tune_start_token='previous'))
        self.enterContext(patch.multiple(radios.radio_tests,SOCKET=None,TUNE=None))
        send=self.enterContext(patch.object(radios.radio_tests,'request_test'))
        status=self.enterContext(patch.object(radios.radio_tests,'tune_status',
            return_value=dict(active=True,remaining=18,drive_db=-10,error='')))
        self.assertEqual(self.request('test',name=profile['name'],test='tune',drive_db=-12),400)
        self.request('tune_status',token='previous')
        self.request('tune_stop',token='unrelated')
        send.assert_not_called()
        self.request('tune_status')
        self.request('tune_status')
        send.assert_called_once_with({},'contact')
        self.assertFalse(self.saved)
        status.return_value=dict(active=False,remaining=0,drive_db=-10,error='')
        radios.ProfileServer.service_actions(None)
        self.assertIsNone(radios.Handler.pending)
        self.assertEqual(self.request('tune_status'),200)
        self.assertEqual(self.last_reply.args[1]['drive_db'],-10)
        self.assertEqual(len(self.saved),1)
        self.assertEqual(self.saved[0]['profiles'][profile['name']]['drive_db'],-10)
        self.assertFalse(self.restarts)

    def edit(self,**fields):
        self.assertEqual(self.request('station',station=dict(self.st,**fields)),200)

    def test_identical_submissions_do_nothing(self):
        self.edit(call=self.st['call'].lower())
        self.assertEqual(self.request('network',network=self.state['network']),200)
        self.assertFalse(self.pauses or self.saved or self.restarts)
        self.apply.assert_not_called()
        self.assertEqual(radios.Handler.test_token,'example')

    def test_comment_round_trip(self):
        network=copy.deepcopy(self.state['network'])
        for value in ('Base camp','New site',''):
            self.assertEqual(self.request('map_comment',comment=value),200,self.last_reply)
            self.state.update(self.saved[-1])
            restored=station.migrate(json.loads(json.dumps(self.state)))
            self.assertEqual(restored['station']['map_comment'],value)
            self.assertEqual(restored['network'],network)
            self.assertEqual(b'MAPCOMMENT=' in telnet_users.CONFIG.read_bytes(),bool(value))
        self.assertEqual(self.request('map_comment',comment='Bad\\nNODECALL=test'),400)

    def test_display_only_change(self):
        self.edit(map_precision=4)
        self.assertEqual(self.saved[0]['station']['map_precision'],4)
        self.assertEqual((self.pauses,self.restarts),([],[]))

    def test_sysop_updates_mail_only(self):
        self.edit(sysop='W1ABC')
        self.assertEqual(self.pauses,[])
        self.assertEqual(self.restarts,['stop','start'])
        self.assertIn('SYSOPCall = "W1ABC"',(self.root/'linmail.cfg').read_text())

    def test_label_changes_bpq_only(self):
        self.edit(port_name_6='Example FM')
        self.assertEqual(self.pauses,[])
        self.assertEqual(self.restarts,['stop','start'])
        self.assertIn(b'Example FM',telnet_users.CONFIG.read_bytes())

    def test_call_changes_only_xara_and_direwolf(self):
        self.edit(call='W1ABC')
        self.assertEqual(self.pauses,[[1,5,6]])
        self.assertEqual(self.restarts,['stop','start'])
        self.assertIn(b'NODECALL=W1ABC-7',telnet_users.CONFIG.read_bytes())

    def test_registration_restarts_only_xara(self):
        self.edit(xara_registered_call=self.st['call'])
        self.assertEqual(self.pauses,[[1]])
        self.assertEqual(self.restarts,[])

    def test_beacons(self):
        self.state['profiles']['FTX-1 HF']['rx_only']=False
        self.render()
        self.assertEqual(self.request('beacon',name='FTX-1 HF',beacon=dict(station.BEACON,beacon_enabled='yes')),200)
        self.assertEqual(self.pauses,[])
        self.assertEqual(self.restarts,['stop','start'])
        self.assertIn('Interval = 30;', (self.root/'UIUtil.cfg').read_text())

    def test_fresh_install_has_only_unpaired_templates(self):
        state=station.migrate(json.loads((SRC/'profiles.json').read_bytes()))
        self.assertEqual(state['assigned'],{})
        self.assertEqual(state['enabled'],[])
        for p in state['profiles'].values():
            if p['mode']=='audio':
                self.assertTrue(p['setup'] and p['rx_only'])
                self.assertFalse(p['audio'] or p['serial'] or p['frequency'])
        state['network']['report']=True
        with self.assertRaisesRegex(ValueError,'callsign'):station.settings(state)
        state['network']['report']=False
        state['enabled']=['FTX-1 VHF']
        with self.assertRaisesRegex(ValueError,'callsign'):station.settings(state)

    def test_fresh_beacons(self):
        state=json.loads((SRC/'profiles.json').read_bytes())
        raw=station.initial_ui(state)
        self.assertEqual(raw.count(b'Interval = 0;'),8)
        self.assertEqual(station.render_ui(raw,station.settings(state)),raw)
        with self.assertRaises(ValueError):station.initial_ui(self.state)
        state['profiles']['FTX-1 HF']['beacon_enabled']='yes'
        with self.assertRaises(ValueError):station.initial_ui(state)

    def test_retired_and_duplicate_beacon_slots(self):
        data=station.settings(self.state)
        tail=b'  Other :\n  {\n    Value = 1;\n  };\n};\n'
        raw=station.render_ui(None,data).replace(b'    Port5',b'\tPort5')
        old=b'    Port9 :\n    {\n      Interval = 5;\n      Message = "retired";\n    };\n'
        raw=raw.replace(b'  };\n};\n',old+b'  };\n'+tail)
        clean=station.render_ui(raw.replace(b'\n',b'\r\n'),data)
        self.assertTrue(clean.endswith(tail.replace(b'\n',b'\r\n')))
        self.assertEqual(clean.count(b'Port5 :'),1)
        self.assertEqual(clean.count(b'Interval = 0;'),9)
        self.assertNotIn(b'retired',clean)
        self.assertEqual(station.render_ui(clean,data),clean)
        for bad in (old+old,old.replace(b'Port9',b'Port09')):
            with self.assertRaises(ValueError):station.render_ui(raw.replace(old,bad),data)

    def test_beacon_reload_and_disable(self):
        p=self.state['profiles']['FTX-1 HF']
        p.update(rx_only=False,beacon_enabled='yes',beacon_override='Field {grid}')
        self.st.update(grid='FN31pr',map_source='gps',latitude='41.234',longitude='-72.345')
        path=self.root/'UIUtil.cfg'
        for _ in range(2):telnet_users.reconcile(station.settings(self.state))
        self.assertEqual(self.restarts,['stop','start'])
        self.assertIn('Field FN31pr',path.read_text())
        self.assertNotIn('41.234',path.read_text())
        for field in ('rx_only','setup'):
            data=station.settings(self.state)
            data['slots']['5'][field]=True
            self.assertNotIn(b'Field',station.render_ui(None,data))
        self.state['enabled'].remove('FTX-1 HF')
        telnet_users.reconcile(station.settings(self.state))
        self.assertEqual(path.read_text().count('Interval = 0;'),8)
        self.assertEqual(p['beacon_override'],'Field {grid}')

    def test_explicit_restart_is_preserved(self):
        self.assertEqual(self.request('restart',name='FTX-1 HF'),200)
        self.assertEqual(self.pauses,[[5]])
        self.assertEqual(self.restarts,[])

    def test_public_listener_does_not_restart_bpq(self):
        self.assertEqual(self.request('network',network=dict(self.state['network'],public=True)),200)
        self.assertTrue(self.saved[0]['network']['public'])
        self.assertFalse(self.pauses or self.restarts)

    def test_rename_preserves_assignment_and_usb_identity(self):
        old='FTX-1 HF'
        new='Field HF'
        self.state['pins']={old:['fake-audio','fake-serial']}
        self.assertEqual(self.request('rename',name=old,new_name=new),200)
        saved,=self.saved
        self.assertEqual(saved['active'],new)
        self.assertEqual(saved['assigned']['5'],new)
        self.assertIn(new,saved['enabled'])
        self.assertNotIn(old,saved['profiles'])
        self.assertIn(old,saved['retired_profile_names'])
        self.assertEqual(saved['pins'],{new:self.state['pins'][old]})
        self.assertEqual(saved['profiles'][new],dict(self.state['profiles'][old],name=new))
        self.assertEqual(self.restarts,[])

    def test_profile_collisions_and_live_deletion(self):
        name='FTX-1 HF'
        profile=self.state['profiles'][name]
        self.assertEqual(self.request('delete',name=name),400)
        self.assertEqual(self.request('rename',name=name,new_name='FTX-1 VHF'),400)
        self.assertEqual(self.request('save',profile=profile,from_name=''),400)
        self.assertIn('unique name',self.last_reply.args[1]['error'])
        missing=dict(profile,name='Deleted')
        self.assertEqual(self.request('save',profile=missing,from_name='Deleted'),400)
        self.assertEqual(self.request('save',profile=dict(name='Invalid',mode='off'),from_name=''),400)
        self.assertFalse(self.saved or self.pauses or self.restarts)

    def test_create_and_delete_offline_serial_profile(self):
        profile=dict(name='Spare TNC',mode='serial',rf_port=6,rate=9600,
                     serial='/dev/serial/by-id/example')
        with patch.object(radios,'identify',side_effect=OSError):
            self.assertEqual(self.request('save',profile=profile,from_name=''),200)
        self.state=self.saved[-1]
        self.assertEqual(self.state['profiles']['Spare TNC']['serial'],profile['serial'])
        self.assertEqual(self.request('delete',name='Spare TNC'),200)
        self.assertNotIn('Spare TNC',self.saved[-1]['profiles'])
        self.assertEqual(self.saved[-1]['assigned']['6'],'FTX-1 VHF')
        self.assertFalse(self.pauses or self.restarts)

    def test_audio_save_requires_explicit_operation(self):
        original='FTX-1 VHF'
        base=self.state['profiles'][original]
        self.state['profiles']['Idle']=dict(base,name='Idle')
        self.state['pins']={'Idle':['pin']}
        for old,name in [('', 'New'),('Idle','Idle'),('Idle','Renamed'),(original,original)]:
            for bad in [None,0,1,'true','false','omitted']:
                p=dict(base,name=name,rx_only=bad)
                if bad=='omitted':del p['rx_only']
                self.assertEqual(self.request('save',profile=p,from_name=old),400)
                self.assertIn('receive only',self.last_reply.args[1]['error'])
        self.assertFalse(self.saved or self.pauses or self.restarts)
        for flag in (True,False):
            with patch.object(radios,'identify',return_value=['fixture']):
                self.assertEqual(self.request('save',profile=dict(base,name='New',rx_only=flag),from_name=''),200)
            p=self.saved[-1]['profiles']['New']
            with patch.object(radios,'receive_device',return_value='fake'):
                _,out,key,_=radios.modem_audio(p,False)
            self.assertEqual(out=='null',flag)
            self.assertEqual(key,None if flag else base['ptt'])

    def test_inactive_pinned_profile_can_be_edited_offline(self):
        name='Offline HF'
        profile=radios.clean(dict(self.state['profiles']['FTX-1 HF'],name=name,rx_only=True,
                                  audio='Missing',serial='/dev/serial/by-id/missing'))
        self.state['profiles'][name]=profile
        self.state['pins']={name:['saved-audio','saved-ptt']}
        edited=dict(profile,model='Field radio')
        with patch.object(radios,'identify',side_effect=OSError('unplugged')):
            self.assertEqual(self.request('save',profile=edited,from_name=name),200)
            self.state=self.saved[-1]
            self.assertEqual(self.state['pins'][name],['saved-audio','saved-ptt'])
            self.assertEqual(self.state['profiles'][name]['model'],'Field radio')
            for change in (dict(audio='Other'),dict(serial='/dev/serial/by-path/other'),dict(rx_only=False)):
                self.assertEqual(self.request('save',profile=dict(edited,**change),from_name=name),400)
        with patch.object(radios,'inventory',return_value={'audio':[],'serial':[]}):
            self.assertEqual(self.request('activate',name=name,replace=['FTX-1 HF']),400)
        with patch.object(radios,'identify',return_value=['wrong','saved-ptt']):
            with self.assertRaises(ValueError):radios.activate(self.state,name,['FTX-1 HF'])
        self.assertEqual(len(self.saved),1)
        self.assertFalse(self.restarts or self.pauses)

    def test_serial_aliases_resolve_to_one_tty(self):
        first=dict(mode='serial',rf_port=5,serial='/dev/serial/by-id/example')
        second=dict(mode='serial',rf_port=6,serial='/dev/serial/by-path/example')
        with patch.object(Path,'resolve',return_value=Path('/dev/ttyUSB0')):
            self.assertTrue(radios.conflict(first,second))

    def test_shared_usb_alias_and_independent_ports(self):
        send=self.enterContext(patch.object(radios.radio_tests,'request_test'))
        hf,vhf='FTX-1 HF','FTX-1 VHF'
        p=self.state['profiles'][hf]
        self.state['enabled']=[vhf]
        pins=self.state['pins']={vhf:['audio6','serial6']}
        with patch.object(radios,'identify',return_value=['audio5','serial6']):
            with self.assertRaises(ValueError):radios.activate(self.state,hf,[])
        self.assertEqual(self.state['enabled'],[vhf])
        with patch.object(radios,'identify',return_value=['audio5','serial5']):
            radios.activate(self.state,hf,[])
            self.assertEqual(self.state['enabled'],[vhf,hf])
            radios.verify_test_device(p)
            pins[vhf]=['audio6','serial5']
            with self.assertRaises(ValueError):radios.verify_test_device(p)
            self.assertEqual(self.request('test',name=hf,test='ptt'),400)
            send.assert_not_called()
            self.state['enabled'].remove(vhf)
            radios.verify_test_device(p)
            self.state['enabled'].remove(hf)
            with self.assertRaises(ValueError):radios.verify_test_device(p)
        self.assertFalse(self.pauses or self.restarts or self.saved)

    def test_unrelated_profile_switch_keeps_bpq(self):
        current=self.state['profiles']['FTX-1 HF']
        replacement=dict(current,name='Spare',audio='Spare',serial='/dev/serial/by-id/spare')
        self.state['profiles']['Spare']=replacement
        with patch.object(radios,'inventory',return_value=dict(audio=['Spare'],serial=[replacement['serial']])), \
             patch.object(radios,'identify',return_value=['spare']):
            self.assertEqual(self.request('activate',name='Spare',replace=['FTX-1 HF']),200)
        self.assertEqual(self.pauses,[[5]])
        self.assertEqual(self.restarts,[])
        self.assertIn('FTX-1 VHF',self.saved[0]['enabled'])

    def test_service_masks_are_live(self):
        masks=radios.service_masks(self.state)
        masks['6']=1
        self.assertEqual(self.request('services',services=masks),200)
        self.assertEqual(radios.POLICY.read_bytes()[5:6],b'1')
        self.assertFalse(self.pauses or self.restarts)
        self.apply.assert_not_called()

    def test_service_policy_all_ports_and_masks(self):
        self.state.pop('services',None)
        radios.publish_services(self.state)
        self.assertEqual(radios.POLICY.read_bytes(),b'7'*32)
        self.st['extra_ports'].extend(dict(kind='hf',name=str(n),format='exact') for n in range(9,33))
        for offset in range(8):
            masks={str(n): (n+offset)%8 for n in range(1,33)}
            self.assertEqual(self.request('services',services=masks),200)
            self.assertEqual(radios.POLICY.read_bytes(),bytes(48+x for x in masks.values()))
        self.assertFalse(self.pauses or self.restarts)

    def test_service_policy_rejects_invalid_and_rolls_back(self):
        self.state['services']={'2':0,'6':2}
        radios.publish_services(self.state)
        before=radios.POLICY.read_bytes()
        for bad in ({'2':True},{'2':8},{'2':-1},{'02':0},{'9':1}):
            with self.assertRaises(ValueError):radios.publish_services(dict(self.state,services=bad))
        masks=radios.service_masks(self.state)
        masks['2']=7
        with patch.object(Path,'replace',side_effect=OSError('policy unavailable')):
            self.assertEqual(self.request('services',services=masks),503)
        self.assertEqual(self.saved[-1]['services'],self.state['services'])
        self.assertEqual(radios.POLICY.read_bytes(),before)

    @unittest.skipUnless(sys.platform=='linux','Linux systemd notification socket')
    def test_profile_readiness(self):
        import socket
        with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as receiver:
            receiver.bind(b'')
            receiver.settimeout(2)
            address='@'+receiver.getsockname()[1:].decode()
            with patch.dict(os.environ,NOTIFY_SOCKET=address):radios.profiles_ready()
            self.assertEqual(receiver.recv(64),b'READY=1')

    def test_save_failure_restores_files(self):
        before=telnet_users.CONFIG.read_bytes()
        with patch.object(radios,'save',side_effect=OSError('simulated write failure')):
            self.assertEqual(self.request('station',station=dict(self.st,call='W1ABC')),503)
        self.assertEqual(before,telnet_users.CONFIG.read_bytes())
        self.assertFalse(station.PAUSE.exists() or station.ACK.exists())
        self.assertEqual(self.pauses,[[1,5,6]])

    def test_stale_and_invalid_edits(self):
        self.assertEqual(self.request('station',station=self.st,token='stale'),400)
        self.assertEqual(self.request('station',station=dict(self.st,extra_ports=[])),400)
        self.assertFalse(self.pauses or self.saved or self.restarts)

    def test_kiss_and_modem_changes(self):
        ports={5:dict(mode='tcp'),6:dict(mode='serial'),9:dict(mode='audio',modem='xarafm')}
        self.assertEqual(radios.affected_ports(ports,ports,self.st,dict(self.st,node_ssid=12)),{9})
        p=self.state['profiles']['FTX-1 HF']
        self.assertFalse(radios.modem_changed(p,dict(p,frequency='7.1',txdelay=400,model='New')))
        for key,value in [('audio','Other'),('ptt','DTR'),('rx_only',False),('rx_channel','right')]:
            self.assertTrue(radios.modem_changed(p,dict(p,**{key:value})))

class Tune(unittest.TestCase):
    """No device calls. Simulate the serial lines and nonblocking playback."""
    def setUp(self):
        rt=self.rt=radios.radio_tests
        self.now=0
        self.mask=0
        self.events=[]
        self.profile=dict(ptt='RTS',serial='fake',audio='fake',band='HF',mode='audio',
                          baud=300,rx_only=True,drive_db=-12)
        self.player=Mock()
        self.player.poll.return_value=None
        self.player.kill.side_effect=lambda:self.events.append('kill')
        self.port=Mock()
        self.port.open.return_value=42
        self.verify=Mock()
        self.port.path.samestat.return_value=True
        self.port.close.side_effect=lambda fd:self.events.append('close')
        self.port.O_RDWR=self.port.O_NOCTTY=self.port.O_NONBLOCK=0
        self.port.write.side_effect=self.write
        term=Mock(TIOCM_RTS=4,TIOCM_DTR=2,TIOCMBIC=10,TIOCMBIS=11,TIOCMGET=12,
                  TIOCEXCL=13,CRTSCTS=1,HUPCL=2)
        term.tcgetattr.return_value=[0,0,0]
        clock=types.SimpleNamespace(monotonic=lambda:self.now,sleep=self.advance)
        import threading
        self.enterContext(patch.multiple(rt,os=self.port,termios=term,time=clock,
            fcntl=Mock(ioctl=self.ioctl),subprocess=Mock(Popen=Mock(return_value=self.player)),
            runner=None,target_db=-12,played_db=None,started=threading.Event(),
            cancel=threading.Event(),contact_until=5,tune_state=Mock()))

    def ioctl(self,fd,op,arg=None):
        if op==10:
            self.mask&=~arg[0]
            self.events.append('clear')
        if op==11:
            self.mask|=arg[0]
            self.events.append('key')
        if op==12:arg[0]=self.mask

    def advance(self,seconds):
        self.now+=seconds

    def write(self,fd,block):
        self.advance(.01)
        return len(block)

    def test_changed_before_open(self):
        self.verify.side_effect=ValueError('USB changed')
        with self.assertRaises(ValueError):self.rt.pulse(self.profile,None,self.verify)
        self.port.open.assert_not_called()

    def test_reassigned_serial_and_failed_exclusive_leave_lines_alone(self):
        self.port.path.samestat.return_value=False
        with self.assertRaises(ValueError):self.rt.pulse(self.profile,None,self.verify)
        self.port.path.samestat.return_value=True
        self.rt.fcntl.ioctl=Mock(side_effect=OSError('exclusive failed'))
        with self.assertRaises(OSError):self.rt.pulse(self.profile,None,self.verify)
        self.rt.fcntl.ioctl.assert_called_once_with(42,13)
        self.assertEqual(self.events,['close','close'])

    def test_device_loss_before_playback_releases_dtr(self):
        self.verify.side_effect=[None,None,ValueError('audio changed')]
        with self.assertRaises(ValueError):
            self.rt.pulse(dict(self.profile,ptt='DTR'),None,self.verify,True)
        self.assertEqual(self.events,['clear','key','clear','close'])
        self.assertEqual(self.mask,0)
        self.rt.subprocess.Popen.assert_not_called()

    def test_lost_browser(self):
        self.rt.pulse(self.profile,None,self.verify,True)
        self.assertAlmostEqual(self.now,5,delta=.011)
        self.assertEqual(self.mask,0)
        self.assertEqual(self.events,['clear','key','clear','close','kill'])

    def test_live_browser_cannot_extend_limit(self):
        self.profile['ptt']='DTR'
        def connected(fd,block):
            self.rt.contact_until=self.now+5
            return self.write(fd,block)
        self.port.write.side_effect=connected
        self.rt.pulse(self.profile,None,self.verify,True)
        self.assertAlmostEqual(self.now,24.85,delta=.011)
        self.assertLess(self.now,25)
        self.assertEqual(self.mask,0)

    def test_contact_cannot_restart_expired_tune(self):
        self.rt.runner=Mock()
        listener=Mock()
        client=Mock()
        client.__enter__=Mock()
        client.__exit__=Mock(return_value=False)
        listener.accept.return_value=(client,None)
        for now,requested,expected in [(2,2,7),(6,4,7),(7,7,7)]:
            self.now=now
            client.recv.return_value=json.dumps([{},'contact',requested]).encode()
            self.rt.wait_for_test(listener,self.profile,True,{},self.verify)
            self.assertEqual(self.rt.contact_until,expected)

    def test_audio_error_and_cancellation(self):
        self.port.write.side_effect=BrokenPipeError()
        with self.assertRaises(BrokenPipeError):self.rt.pulse(self.profile,None,self.verify,True)
        self.assertEqual(self.mask,0)
        self.assertEqual(self.events[-3:],['clear','close','kill'])
        self.rt.cancel.set()
        self.rt.pulse(self.profile,None,self.verify,True)
        self.assertEqual(self.events.count('key'),1)
        self.assertEqual(self.mask,0)

    def test_start_status_error_stops_thread(self):
        def pulse(*args):
            self.rt.started.set()
            self.rt.cancel.wait(2)
        with patch.object(self.rt,'pulse',side_effect=pulse),patch.object(self.rt,'tune_status',side_effect=OSError):
            with self.assertRaises(OSError):self.rt.start_tune(self.profile,self.verify)
        self.assertTrue(self.rt.cancel.is_set())
        self.assertFalse(self.rt.runner.is_alive())

class ProfilePolling(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db=self.root/'profiles.json'
        self.enterContext(patch.multiple(radios,DB=self.db,RUN=self.root,XARA=str(self.root/'xara')))
        self.state=fixture()
        self.migrate=self.enterContext(patch.object(station,'migrate',wraps=station.migrate))

    def replace(self,state):
        tmp=self.root/'next'
        tmp.write_text(json.dumps(state))
        tmp.replace(self.db)

    def test_unchanged_profiles_and_editor_isolation(self):
        self.replace(self.state)
        read=radios.profile_reader()
        first=read()
        for _ in range(100):self.assertIs(read(),first)
        self.assertEqual(self.migrate.call_count,1)
        editor=radios.read_state()
        self.assertEqual(first,editor)
        editor['enabled'].clear()
        editor['profiles']['FTX-1 HF']['frequency']='7.123'
        self.assertEqual(read()['enabled'],self.state['enabled'])
        self.assertNotEqual(read()['profiles']['FTX-1 HF']['frequency'],'7.123')

    def test_replacement_in_place_edit_and_invalid_state(self):
        self.replace(self.state)
        read=radios.profile_reader()
        old=read()
        stamp=self.db.stat().st_mtime_ns
        self.state['profiles']['Example Xara']['drive_db']=-10
        self.replace(self.state)
        os.utime(self.db,ns=(stamp,stamp))
        self.assertEqual(read()['profiles']['Example Xara']['drive_db'],-10)
        self.assertEqual(old['profiles']['Example Xara']['drive_db'],-12)
        self.state['enabled']=[]
        self.db.write_text(json.dumps(self.state))
        self.assertEqual(read()['enabled'],[])
        self.db.write_text('{')
        for _ in range(2):
            with self.assertRaises(json.JSONDecodeError):read()
        self.replace(dict(self.state,enabled=['Network only']))
        with self.assertRaises(ValueError):read()
        self.replace(self.state)
        self.assertEqual(read(),radios.read_state())

    def test_save_during_migration(self):
        self.replace(self.state)
        read=radios.profile_reader()
        original=radios.read_state
        def racing_save():
            old=original()
            if old['enabled']:self.replace(dict(self.state,enabled=[]))
            return old
        with patch.object(radios,'read_state',side_effect=racing_save):
            self.assertEqual(read()['enabled'],[])
        self.assertEqual(read()['enabled'],[])
        self.assertEqual(read()['enabled'],[])
        self.assertEqual(self.migrate.call_count,3)

    def test_first_boot_legacy_and_xara_availability(self):
        read=radios.profile_reader()
        with patch.object(radios.os,'access',return_value=False) as access:
            self.assertNotIn(radios.XPROFILE,read()['profiles'])
            access.return_value=True
            self.assertIn(radios.XPROFILE,read()['profiles'])
            self.assertFalse(self.db.exists())
            legacy={'active':'Network only','profiles':{'Network only':radios.DEFAULT},
                    'retired_profile_names':[radios.XPROFILE,'FTX-1 HF']}
            self.replace(legacy)
            self.assertNotIn(radios.XPROFILE,read()['profiles'])
            self.assertNotIn('FTX-1 HF',read()['profiles'])
            self.assertEqual(read(),radios.read_state())
            self.db.unlink()
            self.assertIn('FTX-1 HF',read()['profiles'])

    def test_supervisor_idle(self):
        self.replace(dict(self.state,enabled=[]))
        self.enterContext(patch.multiple(station,PAUSE=self.root/'pause',ACK=self.root/'ack'))
        self.enterContext(patch.object(radios.signal,'signal'))
        self.enterContext(patch('multiprocessing.get_context'))
        self.enterContext(patch.object(radios.time,'sleep',side_effect=[None]*9+[SystemExit]))
        with self.assertRaises(SystemExit):radios.supervise()
        self.assertEqual(self.migrate.call_count,1)
        self.assertEqual((self.root/'interface').read_text(),'Network only')

    def test_worker_keeps_xara_running(self):
        self.run_xara(False)

    def test_worker_stops_tune_on_usb_loss_and_reconnects(self):
        self.run_xara(True)

    def test_ardop_retries_shared_capture_and_recreates_scope(self):
        import rx_meter,packet_monitor
        name='FTX-1 ARDOP HF'
        self.state['enabled']=[name]
        self.replace(self.state)
        (self.root/'p8').mkdir()
        self.enterContext(patch.multiple(radios,DRIVE_ACK=None,DRIVE_PATH=None,ALSA_CONFIG=None))
        self.enterContext(patch.multiple(radios.radio_tests,TUNE=None,SOCKET=None))
        self.enterContext(patch.object(rx_meter,'OUT',None))
        self.enterContext(patch.object(radios.os,'setsid',create=True))
        self.enterContext(patch.object(radios.signal,'signal'))
        self.enterContext(patch.object(radios,'safe',side_effect=[True,False,True,True]))
        self.enterContext(patch.object(radios,'linked',return_value=False))
        self.enterContext(patch.object(radios.radio_tests,'listen'))
        self.enterContext(patch.object(radios.radio_tests,'stop_tune'))
        self.enterContext(patch.object(packet_monitor,'ModemEvents'))
        monitor=self.enterContext(patch.object(rx_meter,'Monitor'))
        processes=[Mock(),Mock(),Mock()]
        for p in processes:p.poll.return_value=None
        self.enterContext(patch.object(radios.subprocess,'Popen',side_effect=processes))
        command=self.enterContext(patch.object(radios,'command',return_value=['fixture']))
        ticks=[]
        def tick(listener,profile,running,*args):
            ticks.append(running)
            self.assertEqual((self.root/'ardop-8').exists(),running)
            if len(ticks)==3:processes[1].poll.return_value=1
            if len(ticks)==4:self.replace(dict(self.state,enabled=[]))
        self.enterContext(patch.object(radios.radio_tests,'wait_for_test',side_effect=tick))
        radios.worker(8,name)
        self.assertEqual(ticks,[True,False,True,True])
        self.assertEqual([c.args[1] for c in command.call_args_list],[True]*3)
        self.assertEqual(monitor.call_count,3)
        self.assertFalse((self.root/'ardop-8').exists())

    def run_xara(self,disconnect):
        import rx_meter
        # Feed the real worker loop a metadata edit, a live drive edit, then shutdown.
        name='Example Xara'
        metadata=copy.deepcopy(self.state)
        metadata['profiles'][name]['frequency']='7.1'
        drive=copy.deepcopy(metadata)
        drive['profiles'][name]['drive_db']=-10
        self.replace(self.state)
        states=iter([None,metadata,drive]+([None,None] if disconnect else [])+[dict(self.state,enabled=[])])
        running=[]
        def tick(*args):
            running.append(args[2])
            state=next(states)
            if state is not None:self.replace(state)
        (self.root/'p1').mkdir()
        self.enterContext(patch.multiple(radios,RUN=self.root,DRIVE_ACK=None,DRIVE_PATH=None,ALSA_CONFIG=None))
        self.enterContext(patch.multiple(radios.radio_tests,TUNE=None,SOCKET=None))
        self.enterContext(patch.object(rx_meter,'OUT',None))
        self.enterContext(patch.object(radios.os,'setsid',create=True))
        self.enterContext(patch.object(radios.signal,'signal'))
        safe=self.enterContext(patch.object(radios,'safe',return_value=True))
        if disconnect:safe.side_effect=[True,True,True,True,False,True]
        events=[]
        self.enterContext(patch.object(radios.radio_tests,'stop_tune',side_effect=lambda:events.append('release')))
        self.enterContext(patch.object(radios,'linked',return_value=True))
        self.enterContext(patch.object(radios.radio_tests,'listen'))
        self.enterContext(patch.object(radios.radio_tests,'wait_for_test',side_effect=tick))
        self.enterContext(patch.object(rx_meter,'Monitor'))
        process=self.enterContext(patch.object(radios.subprocess,'Popen'))
        process.return_value.poll.return_value=None
        process.return_value.pid=123
        process.return_value.terminate.side_effect=lambda:events.append('stop')
        control=self.enterContext(patch.object(radios,'control_drive'))
        radios.worker(1,name)
        self.assertEqual(self.migrate.call_count,4)
        if disconnect:
            self.assertEqual(running,[True,True,True,True,False,True])
            self.assertEqual(events,['release','stop','release','stop'])
            self.assertEqual(process.call_count,2)
            return
        self.assertEqual(safe.call_count,4)
        process.assert_called_once()
        self.assertEqual([c.args[0] for c in control.call_args_list],[-12,-10])
        process.return_value.terminate.assert_called_once()

class Accounts(unittest.TestCase):
    def test_ordinary_telnet_accounts(self):
        config=Path(self.enterContext(tempfile.TemporaryDirectory()))/'bpq32.cfg'
        original=(SRC/'bpq32.cfg').read_bytes()
        config.write_bytes(original)
        self.enterContext(patch.object(telnet_users,'CONFIG',config))
        self.enterContext(patch.object(telnet_users,'replace_config',side_effect=config.write_bytes))
        restart=self.enterContext(patch.object(telnet_users,'restart'))
        def request(action,password='Fixture1'):
            telnet_users.update(dict(call='w1abc',action=action,password=password))
        request('add')
        approved=config.read_bytes()
        self.assertIn(b'USER=W1ABC,Fixture1,W1ABC',approved)
        self.assertIn(b'SECURETELNET=1',approved)
        self.assertEqual(list(telnet_users.read_accounts(approved)[1]),['W1ABC'])
        with self.assertRaises(ValueError):request('add')
        with self.assertRaises(ValueError):request('reset','invalid,password')
        restart.side_effect=[OSError('restart'),None]
        with self.assertRaises(ValueError):request('reset','Fixture2')
        self.assertEqual(config.read_bytes(),approved)
        restart.side_effect=None
        request('reset','Fixture2')
        self.assertNotIn(b'Fixture1',config.read_bytes())
        request('remove')
        self.assertEqual(config.read_bytes(),original)

class Relay(unittest.IsolatedAsyncioTestCase):
    async def test_live_reconfiguration(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(network,'REPORT',root/'report'))
        self.enterContext(patch.object(network,'STATE',root/'profiles'))
        self.enterContext(patch.object(community,'STATUS',root/'status'))
        state=fixture()
        state['network'].update(public=True,telnet=True)
        network.STATE.write_bytes(json.dumps(state).encode())
        listen,connect,sleep=asyncio.start_server,asyncio.open_connection,asyncio.sleep
        ready,advance=asyncio.Event(),asyncio.Event()
        servers={}
        handlers={}
        unavailable=set()
        connections=[]
        async def echo(reader,writer):
            try:
                while buf:=await reader.read(128):
                    writer.write(buf)
                    await writer.drain()
            finally:
                writer.close()
        async def bind(handler,host,port,**kw):
            self.assertEqual(host,network.IP)
            if port in unavailable:raise OSError('simulated bind failure')
            srv=await listen(handler,'127.0.0.1',0,**kw)
            handlers[port]=handler
            servers[port]=srv
            return srv
        async def open_local(server):
            return await connect('127.0.0.1',server.sockets[0].getsockname()[1])
        async def backend(host,port,**kw):
            self.assertEqual((host,port),('127.0.0.1',8010))
            self.assertEqual(kw['local_addr'],('127.0.0.5',0))
            connections.append(port)
            return await open_local(bpq)
        async def wait(delay):
            if delay!=2:return await sleep(0)
            ready.set()
            await advance.wait()
            advance.clear()
        async def change():
            network.STATE.write_bytes(json.dumps(state).encode())
            ready.clear()
            advance.set()
            await asyncio.wait_for(ready.wait(),3)
        async def page(request=b'GET /'):
            r,w=await open_local(servers[18080])
            try:
                w.write(request+b' HTTP/1.0\r\n\r\n')
                return await asyncio.wait_for(r.read(),3)
            finally:
                w.close()
                await w.wait_closed()
        async def ping():
            writer.write(b'live')
            self.assertEqual(await asyncio.wait_for(reader.readexactly(4),3),b'live')
            self.assertEqual(connections,[8010])
        self.enterContext(patch.object(asyncio,'start_server',bind))
        self.enterContext(patch.object(asyncio,'open_connection',backend))
        self.enterContext(patch.object(asyncio,'sleep',wait))
        # AXUDP traffic uses fake transports and never leaves the test.
        transports=[]
        async def datagram(factory,**kwargs):
            if kwargs['local_addr'][1] in unavailable:raise OSError('simulated UDP failure')
            sock=Mock()
            transports.append(sock)
            sock.protocol=factory()
            return sock,sock.protocol
        async def resolve(*args,**kwargs):
            return [(None,None,None,None,('192.0.2.1',81)),(None,None,None,None,('8.8.4.4',81))]
        self.enterContext(patch.object(asyncio.get_running_loop(),'getaddrinfo',resolve))
        self.enterContext(patch.object(asyncio.get_running_loop(),'create_datagram_endpoint',datagram))
        async with await listen(echo,'127.0.0.1',0) as bpq:
            relay=asyncio.create_task(community.run(*community.snapshot()))
            try:
                await asyncio.wait_for(ready.wait(),3)
                original=servers.copy()
                for path in (b'/radio-api',b'/telnet-api',b'/Node/Ports.html',b'/enroll/',b'/status.json'):
                    self.assertIn(b'404 Not Found',await page(b'GET '+path))
                self.assertIn(b'404 Not Found',await page(b'POST /'))
                header,body=(await page(b'HEAD /')).split(b'\r\n\r\n')
                self.assertIn(b'200 OK',header)
                self.assertFalse(body)
                self.assertEqual(connections,[])
                # Hold all 11 public slots while a Telnet connection opens.
                public=handlers[18080]
                held=[asyncio.create_task(public(asyncio.StreamReader(),Mock())) for _ in range(11)]
                try:
                    await sleep(0)
                    self.assertTrue(all(not task.done() for task in held))
                    extra=Mock()
                    await asyncio.wait_for(public(asyncio.StreamReader(),extra),1)
                    extra.close.assert_called_once()
                    reader,writer=await open_local(servers[18010])
                    await ping()
                finally:
                    for task in held:task.cancel()
                    await asyncio.gather(*held,return_exceptions=True)
                try:
                    await ping()
                    state['station']['map_precision']=4
                    await change()
                    await ping()
                    state['station']['node_alias']='TEST'
                    await change()
                    self.assertEqual(servers,original)
                    self.assertIn(b'TEST / ',await page())
                    state['network']['public']=False
                    await change()
                    self.assertFalse(original[18080].is_serving())
                    await ping()
                    state['network']['peers']=[dict(node='W1ABC',ip='8.8.8.8',port=10093,enabled=True)]
                    unavailable.add(12000)
                    await change()
                    self.assertIn('AXUDP',json.loads(network.REPORT.read_bytes())['error'])
                    transports.pop().close.assert_called_once()
                    await ping()
                    unavailable.clear()
                    await change()
                    self.assertEqual(len(transports),2)
                    state['network']['public']=True
                    unavailable.add(18080)
                    await change()
                    self.assertIn('public',json.loads(network.REPORT.read_bytes())['error'])
                    await ping()
                    unavailable.clear()
                    await change()
                    self.assertFalse(json.loads(network.REPORT.read_bytes())['error'])
                    self.assertEqual(len(transports),2)
                    self.assertIn(b'200 OK',await page())
                    await ping()
                    external,local=transports
                    incoming=external.protocol.datagram_received
                    outgoing=local.protocol.datagram_received
                    peer=('8.8.8.8',10093)
                    host=('127.0.0.1',11093)
                    for addr in [('8.8.8.8',10094),('8.8.4.4',10093)]:
                        incoming(b'packet',addr)
                    incoming(b'',peer)
                    incoming(b'x'*1501,peer)
                    outgoing(b'packet',('127.0.0.1',11094))
                    local.sendto.assert_not_called()
                    external.sendto.assert_not_called()
                    state['network']['report']=True
                    unavailable.add(81)
                    await change()
                    self.assertIn('map sockets',json.loads(network.REPORT.read_bytes())['error'])
                    external.close.assert_not_called()
                    local.close.assert_not_called()
                    incoming(b'in',peer)
                    outgoing(b'out',host)
                    local.sendto.assert_called_once_with(b'in',host)
                    external.sendto.assert_called_once_with(b'out',peer)
                    unavailable.clear()
                    await change()
                    sender,report=transports[-2:]
                    state['network']['peers'][0]['enabled']=False
                    await change()
                    incoming(b'old',peer)
                    outgoing(b'old',host)
                    self.assertEqual((local.sendto.call_count,external.sendto.call_count),(1,1))
                    report.protocol.datagram_received(b'map',host)
                    sender.sendto.assert_called_once_with(b'map',('8.8.4.4',81))
                    state['network']['report']=False
                    await change()
                    report.protocol.datagram_received(b'old',host)
                    self.assertEqual(sender.sendto.call_count,1)
                    await ping()
                    state['network']['telnet']=False
                    await change()
                    self.assertFalse(original[18010].is_serving())
                    self.assertEqual(await asyncio.wait_for(reader.read(),3),b'')
                    self.assertIn(b'200 OK',await page())
                    community.STATUS.write_bytes(json.dumps(dict(node=True,stamp=community.now())).encode())
                    state['network']['telnet']=True
                    unavailable.add(18010)
                    await change()
                    self.assertIn(b'Public Telnet unavailable.',await page())
                    unavailable.clear()
                    await change()
                    self.assertIn(b'Telnet for approved users',await page())
                finally:
                    writer.close()
                    await writer.wait_closed()
            finally:
                relay.cancel()
                with self.assertRaises(asyncio.CancelledError):await relay
        for sock in transports:sock.close.assert_called_once()

if __name__=='__main__':
    unittest.main()
