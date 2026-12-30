"""Radio profiles for the localhost KISS port. No radio driver runs by default."""
import ipaddress
from contextlib import contextmanager
import json
import os
import re
import signal
import secrets
import radio_tests
import station, http.client, network
import socketserver, socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from http.server import BaseHTTPRequestHandler

STATE = Path('/var/lib/coto-profiles')
DB = STATE / 'profiles.json'
DEFAULT = {'name':'Network only','mode':'off'}
MODES = {'off','audio','serial','tcp'}
SERIAL_PTT=('RTS','DTR')
BANDS = {'VHF':1200, 'UHF':1200, 'HF':300}
ALSA_CONFIG = Path('/run/coto-radio/alsa.conf')
PRESETS = {
    'FTX-1 VHF': ('VHF', 'RTS'),
    'FTX-1 HF': ('HF', 'RTS'),
    'FTM-500 VHF DigiRig': ('VHF', 'RTS'),
    'FT-891 HF DigiRig': ('HF', 'RTS'),
    'DR-138 VHF USB-RIM Lite': ('VHF', 'CM108'),
}

def interface_for(profile):
    if 'interface' in profile:
        return profile['interface']
    if 'digirig' in profile['name'].lower():
        return 'digirig'
    if 'usb-rim' in profile['name'].lower() or profile.get('ptt') == 'CM108':
        return 'rim'
    return 'internal'

def usb_device(path):
    return next((p for p in path.resolve().parents if (p/'idVendor').is_file()), None)

def usb_choices(serial):
    """Match composite interfaces by USB hub, ignoring HDMI and duplicate tty aliases."""
    ports = {}
    for alias in serial:
        tty = Path(alias).resolve().name
        device = usb_device(Path('/sys/class/tty',tty,'device'))
        if device:
            ports.setdefault(tty, (alias,device))
    cards = {}
    for card in Path('/sys/class/sound').glob('card[0-9]*'):
        device = usb_device(card/'device')
        if device and any(card.glob('pcm*D0c')):
            cards[(card/'id').read_text().strip()] = device
    matches = {'internal':[], 'digirig':[], 'rim':[]}
    for audio,device in cards.items():
        hub = device.parent
        nearby = [(path,port) for path,port in ports.values() if port.parent == hub]
        yaesu = any((port/'idVendor').read_text().strip() == '26aa' for _,port in nearby)
        standard = [path for path,port in nearby if '-if01-' in path and
                    (port/'idProduct').read_text().strip() == 'ea70']
        if yaesu or standard:
            if len(standard)==1:
                matches['internal'].append(dict(audio=audio,serial=standard[0],rx_channel='left'))
            continue
        if len(nearby)==1:
            path,port = nearby[0]
            product = (port/'product').read_text().lower() if (port/'product').exists() else ''
            kind = 'digirig' if 'digirig' in product or 'cp2102' in product else 'internal'
            matches[kind].append(dict(audio=audio,serial=path,rx_channel='mono'))
        elif not nearby and (device/'idVendor').read_text().strip()=='0d8c':
            if any(usb_device(h/'device')==device for h in Path('/sys/class/hidraw').glob('hidraw*')):
                matches['rim'].append(dict(audio=audio,serial='',rx_channel='mono'))
    return {key:items[0] for key,items in matches.items() if len(items)==1}

def inventory():
    serial = sorted(str(p) for d in ('by-id','by-path') for p in Path('/dev/serial',d).glob('*') if p.exists())
    audio = []
    for card in sorted(Path('/sys/class/sound').glob('card[0-9]*')):
        if (card/'id').exists():
            audio.append((card/'id').read_text().strip())
    return {'serial':serial,'audio':audio}

ARDOP='/usr/local/lib/coto/ardopcf'
MERCURY='/usr/local/lib/coto/mercury'
XARA='/usr/local/bin/xara'
XPROFILE='FTX-1 HF TPRFN 500'
def xara(p):
    return station.is_xara(p)

def linked(num,pair=False):
    # Observe established sockets without connecting to the single-client modem.
    try:
        ports={int(r[1].split(':')[1],16) for row in Path('/proc/net/tcp').read_text().splitlines()[1:]
               if (r:=row.split())[3]=='01' and r[1].startswith('0100007F:') and r[2].startswith('0100007F:')}
        addr=station.endpoint(num)
        return addr in ports and (not pair or addr+1 in ports)
    except (OSError,IndexError,ValueError):return False

def clean(p):
    name = str(p.get('name','')).strip()
    mode = p.get('mode')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 ._+-]{0,39}',name) or mode not in MODES:
        raise ValueError('Supply a profile name and an interface type.')
    v = {'name':name,'mode':mode}
    if mode!='off':
        v['rf_port']=station.rf_port(p)
    if name == DEFAULT['name'] and mode != 'off':
        raise ValueError('Network only is reserved.')
    if mode == 'tcp':
        addr = ipaddress.IPv4Address(p['host'])
        if addr.is_loopback or addr.is_multicast or addr.is_unspecified or addr.is_reserved:
            raise ValueError('Choose the IPv4 address of the network TNC.')
        port = int(p['port'])
        if not 1 <= port <= 65535: raise ValueError('Invalid TCP port.')
        v.update(host=str(addr),port=port)
    if mode == 'audio':
        v['interface'] = interface_for(p)
        if v['interface'] not in ('internal','digirig','rim'):
            raise ValueError('Select a supported audio interface.')
        if not re.fullmatch(r'[A-Za-z0-9_]{1,31}',p['audio']): raise ValueError('Invalid ALSA card ID.')
        if p['ptt'] not in (*SERIAL_PTT,'VOX','CM108'): raise ValueError('Unsupported PTT method.')
        if 'band' in p:
            if p['band']=='UHF' and p.get('modem')=='xarafm':
                v.update(band='UHF')
            elif p['band'] not in BANDS:
                raise ValueError('Select VHF or HF.')
            else:v.update(band=p['band'], baud=BANDS[p['band']])
        else:
            # Existing profiles and older dashboard clients used only baud.
            baud = int(p['baud'])
            if baud not in (300,1200,9600):
                raise ValueError('Invalid modem speed.')
            v['baud'] = baud
            if baud != 9600:
                v['band'] = 'HF' if baud == 300 else 'VHF'
        v.update(audio=p['audio'],ptt=p['ptt'])
        channel = p.get('rx_channel', 'mono')
        if channel not in ('mono', 'left', 'right'):
            raise ValueError('Select Mono, Left or Right for receive audio.')
        v['rx_channel'] = channel
        v.update(station.options(dict(p,band=v.get('band'))))
        if p.get('rx_only') is True:
            v['rx_only'] = True
    if mode == 'serial' or v.get('ptt') in SERIAL_PTT:
        if not re.fullmatch(r'/dev/serial/by-(?:id|path)/[A-Za-z0-9:._+%-]+',p['serial']):
            raise ValueError('Choose a stable serial device path.')
        v['serial']=p['serial']
    if mode == 'serial':
        rate=int(p['rate'])
        if rate not in (1200,2400,4800,9600,19200,38400,57600,115200): raise ValueError('Invalid serial line speed.')
        v['rate']=rate
    if mode in ('tcp','serial'):
        v.update(station.packet_timing(p))
    if mode!='off':v.update(station.beacon(p))
    if p.get('modem','direwolf') not in ('direwolf','xara500','xarafm','mercury','ardop'):
        raise ValueError('Select a supported modem.')
    if station.is_arq(p):
        bands=('VHF','UHF') if p['modem']=='xarafm' else ('HF',)
        if mode!='audio' or p.get('band') not in bands:
            raise ValueError('Use HF audio for Mercury or VARA HF or VHF/UHF audio for VARA FM.')
        if v['ptt'] not in (*SERIAL_PTT,'VOX'):
            raise ValueError('Use RTS, DTR or VOX for this modem.')
        if p.get('modem')=='ardop' and v['ptt']!='RTS':raise ValueError('ARDOP requires serial RTS for this profile.')
        if v['beacon_enabled']!='no':
            raise ValueError('Disable AX.25 beacons for this modem.')
        v.update(station.xara_settings(p))
        v['modem']=p['modem']
        v.pop('baud',None)
        if p.get('rx_only') is not False:v['rx_only']=True
        else:v['rx_only']=False
    return v

def rename_profile(state,old,new):
    profiles=state['profiles']
    if old not in profiles or profiles[old]['mode']=='off':
        raise ValueError('The original radio profile is unavailable. Reload Radio Profiles.')
    pins=state.get('pins',{})
    original=profiles[old]
    renamed=dict(original,name=new)
    if new in profiles:
        # Previous releases could create a second copy instead of renaming.
        if new in state['enabled'] or profiles[new]!=renamed or pins.get(new)!=pins.get(old):
            raise ValueError('That name belongs to a different radio profile.')
    profiles[new]=renamed
    del profiles[old]
    if old in pins:pins[new]=pins.pop(old)
    state['enabled']=[new if name==old else name for name in state['enabled']]
    if state['active']==old:state['active']=new
    for port,name in state['assigned'].items():
        if name==old:state['assigned'][port]=new
    retired=state.setdefault('retired_profile_names',[])
    if old not in retired:retired.append(old)
    if new in retired:retired.remove(new)

def read_state():
    state = json.loads(DB.read_text()) if DB.exists() else {'active':DEFAULT['name'],'profiles':{DEFAULT['name']:DEFAULT.copy()}}
    profiles = state['profiles']
    retired=set(state.get('retired_profile_names',[]))
    for name, (band, ptt) in PRESETS.items():
        if name in retired:continue
        profiles.setdefault(name, dict(name=name, mode='audio', band=band,
                                       baud=BANDS[band], ptt=ptt, audio='', serial='', setup=True))
    if XPROFILE not in profiles and XPROFILE not in retired and os.access(XARA,os.X_OK):
        base=profiles.get('FTX-1 HF',dict(audio='',serial='',setup=True,interface='internal',ptt='RTS'))
        clone=dict(base,name=XPROFILE,rf_port=1,modem='xara500',band='HF',mode='audio',rx_only=True,
                   frequency='')
        clone.update(station.BEACON)
        clone.pop('baud',None)
        profiles[XPROFILE]=clone
    for width in ('narrow','wide'):
        name='FTM-500 DigiRig FM '+width.title()
        if name in retired:continue
        profiles.setdefault(name,dict(name=name,model='FTM-500',mode='audio',band='VHF',
            modem='xarafm',bandwidth=width,interface='digirig',audio='',serial='',
            ptt='RTS',frequency='',setup=True,rx_only=True,drive_db=-12))
    for profile in profiles.values():
        if station.is_arq(profile):profile.update(station.xara_settings(profile))
        if profile['mode']=='audio':
            profile.setdefault('rx_channel', 'mono')
            profile.setdefault('interface', interface_for(profile))
        if profile['mode']=='audio' and 'band' not in profile and profile['baud'] in (1200,300):
            profile['band']='HF' if profile['baud']==300 else 'VHF'
    return station.migrate(state)

def profile_version():
    # Saves replace the file. Also detect in-place edits and first-time setup.
    try:
        s=DB.stat()
        version=(s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
    except FileNotFoundError:
        version=None
    return version,os.access(XARA,os.X_OK)

def generation():
    try:return str(DB.stat().st_mtime_ns)
    except FileNotFoundError:return '0'

def profile_reader():
    """One read-only snapshot per polling loop. Editors always use read_state()."""
    version=state=None
    def read():
        nonlocal version,state
        current=profile_version()
        if current!=version:
            fresh=read_state()
            # If a save raced migration, retry once without caching the result.
            if current!=profile_version():
                # Do not confirm a racing activation from an unversioned sample.
                read.generation=''
                return read_state()
            version,state=current,fresh
            read.generation=str(version[0][3]) if version[0] else '0'
        return state
    read.generation=''
    return read

# Service masks are station-wide port settings, independent of radio profiles.
# LinBPQ reads only the public 32-byte projection, never the profile database.
POLICY=Path('/run/coto-profiles/services')

def service_masks(state):
    settings=state.get('services',{})
    keys=[str(n) for n in range(1,7+len(state['station']['extra_ports']))]
    if not isinstance(settings,dict) or not settings.keys()<=set(keys):
        raise ValueError('Invalid service port.')
    return {k:settings.get(k,7) for k in keys}

def validated_masks(state):
    masks=service_masks(state)
    if any(type(v)!=int or not 0<=v<=7 for v in masks.values()):
        raise ValueError('Invalid port service settings.')
    return masks

def publish_services(state):
    masks=validated_masks(state)
    payload=bytes(48+masks.get(str(i),7) for i in range(1,33))
    tmp=POLICY.with_suffix('.next')
    tmp.write_bytes(payload)
    tmp.chmod(0o644)
    tmp.replace(POLICY)

def profiles_ready():
    # Release LinBPQ startup only after the policy and the API socket are ready.
    address=os.environ.get('NOTIFY_SOCKET')
    if address:
        if address.startswith('@'):address='\0'+address[1:]
        with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as notify:
            notify.sendto(b'READY=1',address)

def update_services(state,masks):
    previous=service_masks(state)
    if (not isinstance(masks,dict) or masks.keys()!=previous.keys() or
        any(type(v)!=int or not 0<=v<=7 for v in masks.values())):
        raise ValueError('Check service selections for all configured ports.')
    if masks==previous:return
    updated=dict(state,services=masks)
    save(updated)
    try:publish_services(updated)
    except OSError:
        save(state)
        raise
    state.update(updated)

def save(data):
    with tempfile.NamedTemporaryFile(mode='w',dir=STATE,delete=False) as f:
        json.dump(data,f)
        f.flush()
        os.fchmod(f.fileno(),0o640)
        os.fsync(f.fileno())
    os.replace(f.name,DB)

def receive_device(device, channel, share):
    import rx_meter
    config="</usr/share/alsa/alsa.conf>\n"
    if share:
        config+=rx_meter.shared_input(device)
        device="coto_source"
    if channel=='mono':
        config+=f'pcm.coto_rx {{ type plug slave.pcm "{device}" }}\n'
    else:
        source = 0 if channel == 'left' else 1
        config+=f"""pcm.coto_rx {{
    type route
    slave.pcm "{device}"
    slave.channels 2
    ttable.0.{source} 1
}}
"""
    ALSA_CONFIG.write_text(config)
    return 'coto_rx'

def modem_audio(p,share):
    """Resolve a validated software modem's audio and automatic keying at startup."""
    device=f"plughw:CARD={p['audio']},DEV=0"
    capture=receive_device(device,p['rx_channel'],share)
    # Keep the saved PTT selection for independently authorized bench tests.
    if p.get('rx_only'):return capture,'null',None,None
    ptt=p['ptt']
    serial=p['serial'] if ptt in SERIAL_PTT else None
    playback=device
    ardop=p.get('modem')=='ardop'
    if ardop or station.packet_hf(p):
        # Per-process gain only. ARDOP needs a plug PCM for resampling.
        route='coto_ardop_tx' if ardop else 'coto_packet_tx'
        gain=10**(p['drive_db']/20)
        with ALSA_CONFIG.open('a') as f:
            f.write(f'pcm.{route} {{ type route slave.pcm "{device}" slave.channels 1 ttable.0.0 {gain:.9f} }}\n')
        playback='plug:'+route if ardop else route
    return capture,playback,ptt,serial

def command(p,share=True,st=station.DEFAULT):
    p=clean(p)
    station.check_assignment(p,st)
    num=p.get('rf_port',1)
    endpoint=station.endpoint(num)
    listen=f'TCP4-LISTEN:{endpoint},bind=127.0.0.1,reuseaddr'
    if p['mode']=='off': return []
    if p['mode']=='tcp': return ['socat',listen,f"TCP4:{p['host']}:{p['port']},connect-timeout=8"]
    if p['mode']=='serial': return ['socat',listen,f"FILE:{p['serial']},rawer,b{p['rate']},echo=0"]
    capture,playback,ptt,serial=modem_audio(p,share)
    if p.get('modem')=='ardop':
        # A plug PCM resamples the shared 48 kHz input to ARDOP's 12 kHz.
        args=[ARDOP,'--nologfile','--hostcommands',f"ARQBW {p['bandwidth']}MAX",
              str(endpoint),'plug:'+capture,playback]
        if serial:args[1:1]=['--ptt',serial]
        return args
    if p.get('modem')=='mercury':
        # Local two-socket TNC. The optional upstream UI stays off.
        ini=folder(num)/'mercury.ini'
        keying=('method=serial\ndevice='+serial+'\nline='+ptt.lower()) if serial else 'method=none'
        ini.write_text('[main]\nui_enabled=false\nwaterfall_enabled=false\n'
                       f'broadcast_tcp_port={8700+num}\n[ptt]\n{keying}\n'
                       f"[audio]\ntx_gain_db={p['drive_db']}\n[arq]\nmax_keydown_s=30\n")
        return [MERCURY,'-C',str(ini),'-x','alsa','-p',str(endpoint),
                '-i',capture,'-k','left','-o',playback]
    if xara(p):
        args=[XARA,'--call',station.address(st),'--fm' if p['modem']=='xarafm' else '--hf',str(p['bandwidth']),'--drive-db',str(p['drive_db']),
              '--ui-addr','127.0.0.1','--ui-port',str(8600+num),'--audio','alsa','--capture',capture,
              '--playback',playback,'--addr','127.0.0.1','--port',str(endpoint),'--kiss-port','off']
        if station.xara_registered(st):args.append('--registered')
        if ptt:
            method=ptt.lower()
            if serial:method+=':'+serial
            args+=['--radio','--ptt',method,'--ptt-max-s','30']
        return args
    config=folder(num)/'direwolf.conf'
    lines=[f"ADEVICE {capture} {playback}",'ACHANNELS 1','ARATE 48000','CHANNEL 0',
           'MYCALL '+station.address(st),f"MODEM {p['baud']}",'KISSPORT 0',f'KISSPORT {endpoint}','AGWPORT 0']
    if ptt=='CM108':lines.append('PTT CM108')
    elif serial:lines.append(f'PTT {serial} {ptt}')
    config.write_text('\n'.join(lines)+'\n')
    return ['direwolf','-t','0','-c',str(config)]

DRIVE_PATH=Path('/run/coto-radio/drive.sock')
DRIVE_ACK=DRIVE_PATH.with_suffix('.json')

def control_drive(db):
    path=DRIVE_PATH.with_suffix('.client')
    path.unlink(missing_ok=True)
    try:
        with socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as control:
            control.settimeout(.4)
            control.bind(str(path))
            control.connect(str(DRIVE_PATH))
            value=bytes([-db])
            control.send(value)
            if control.recv(2)!=value:raise OSError('Drive mismatch')
    finally:path.unlink(missing_ok=True)

def drive_only(previous,p):
    return previous and (xara(p) or (p.get('band')=='HF' and p.get('rx_only'))) and previous!=p and dict(previous,drive_db=p['drive_db'])==p

def save_drive(state,previous,p):
    if station.packet_hf(p) or p.get('modem') in ('mercury','ardop'):
        # The active receiver has no playback device. Apply the saved gain
        # when the user enables TX. No LinBPQ or listening modem restart.
        save(state)
        return
    db=p['drive_db']
    old=previous['drive_db']
    num=p['rf_port']
    ackfile=folder(num)/'drive.json'
    station.apply({'drive_only':db,'num':num})
    try:
        started=time.monotonic()
        save(state)
        for _ in range(50):
            time.sleep(.1)
            try:
                ack=json.loads(ackfile.read_bytes())
                if ack['time']>=started and ack['db']==db:return
            except FileNotFoundError:pass
        raise ValueError('Xara did not confirm the drive. Previous setting restored. Reload profiles.')
    except Exception:
        state['profiles'][p['name']]=previous
        try:save(state)
        finally:station.apply({'drive_only':old,'num':num})
        raise

RUN=Path('/run/coto-radio')

def folder(num):
    return RUN/('p'+str(num))

def use_test_port(num):
    radio_tests.SOCKET=folder(num)/'test.sock'
    radio_tests.TUNE=folder(num)/'tune.json'

def require_devices(p):
    if p['mode'] not in ('serial','audio'):return
    devices=inventory()
    if 'audio' in p and p['audio'] not in devices['audio']:raise ValueError('Audio device is absent.')
    if 'serial' in p and p['serial'] not in devices['serial']:raise ValueError('Serial device is absent.')

def same_hardware(p,q):
    return all(p.get(k)==q.get(k) for k in ('mode','audio','interface','ptt','serial'))

def identify(p):
    # Include the physical plug, VID/PID and serial where available. ALSA
    # names alone can silently move between identical USB codecs on reboot.
    import hashlib
    ids=[]
    if p['mode']=='tcp':return ['tcp:'+p['host']+':'+str(p['port'])]
    for k in ('audio','serial'):
        if k not in p:continue
        if k=='audio':
            item=next((c for c in Path('/sys/class/sound').glob('card[0-9]*') if (c/'id').read_text().strip()==p[k]),None)
            if not item:raise ValueError('Audio device is absent.')
        else:
            item=Path('/sys/class/tty')/Path(p[k]).resolve(strict=True).name
        device=usb_device(item/'device')
        if device is None:raise ValueError('A persistent USB interface is required.')
        parts=[str(device)]+[(device/f).read_text().strip() if (device/f).exists() else '' for f in ('idVendor','idProduct','serial')]
        ids.append(hashlib.sha256('|'.join(parts).encode()).hexdigest())
    return ids

def conflict(p,q):
    return (p['rf_port']==q['rf_port'] or
            ('audio' in p and p['audio']==q.get('audio')) or
            ('serial' in p and 'serial' in q and Path(p['serial']).resolve()==Path(q['serial']).resolve()) or
            (p['mode']==q['mode']=='tcp' and (p['host'],p['port'])==(q['host'],q['port'])))

def activate(state,name,replace):
    p=state['profiles'][name]
    if p['mode']=='off':
        if name!=DEFAULT['name']:raise ValueError('Choose Network only to stop all radios.')
        state['enabled']=[]
        state['active']=name
        return
    pin=identify(p)
    pins=state.setdefault('pins',{})
    if name in pins and pins[name]!=pin:raise ValueError('USB connection changed. Verify the interface and save the inactive profile again.')
    prior=[k for k in state['enabled'] if k!=name and
           (conflict(p,state['profiles'][k]) or set(pin).intersection(pins.get(k,[])))]
    if set(prior)!=set(replace):raise ValueError('Port or USB interface already in use. Deactivate the conflicting radio first.')
    pins[name]=pin
    state['enabled']=[k for k in state['enabled'] if k not in prior and k!=name]+[name]
    state['active']=name

def by_port(state):
    return {state['profiles'][name]['rf_port']:state['profiles'][name] for name in state['enabled']}

# These settings belong to the dashboard or LinBPQ, not the modem command.
METADATA={'frequency','model',*station.TIMES,*station.BEACON}

def modem_changed(before,after):
    if before==after:return False
    if before is None or after is None:return True
    return any(before.get(k)!=after.get(k) for k in (before.keys()|after.keys())-METADATA)

def affected_ports(old,new,prior,updated):
    changed={i for i in old.keys()|new.keys() if modem_changed(old.get(i),new.get(i))}
    address_changed=station.address(prior)!=station.address(updated)
    registration_changed=station.xara_registered(prior)!=station.xara_registered(updated)
    for num,p in new.items():
        # Only Xara and Dire Wolf receive a node address at startup.
        if p['mode']!='audio':continue
        if address_changed and (xara(p) or not station.is_arq(p)):changed.add(num)
        if registration_changed and xara(p):changed.add(num)
    return changed

def safe(state,p):
    try:
        pins=state.get('pins',{})
        own=pins.get(p['name'])
        if not own or own!=identify(p):return False
        # Recheck saved ownership at runtime, including aliases of a USB device.
        return all(other==p['name'] or not any(pin in own for pin in pins.get(other,()))
                   for other in state['enabled'])
    except (OSError,ValueError):return False

def verify_test_device(profile):
    # Test audio generation and socket waits can outlive a USB or profile change.
    state=read_state()
    name=profile['name']
    if (name not in state['enabled'] or state['profiles'].get(name)!=profile
            or not safe(state,profile)):
        raise ValueError('Radio or USB interface changed. Check the selected radio.')

def supervise():
    import multiprocessing as mp
    profiles=profile_reader()
    pool={}
    backoff={}
    def halt(num):
        child=pool.pop(num)[0]
        if child.is_alive():child.terminate()
        child.join(5)
        try:os.killpg(child.pid,signal.SIGKILL)
        except ProcessLookupError:pass
        if child.is_alive():child.kill()
        child.join()
        child.close()
        (RUN/f'port-{num}').unlink(missing_ok=True)
        (RUN/f'ardop-{num}').unlink(missing_ok=True)
        for name in ('interface','drive.json','rx.json','tune.json','tx-spectrum.json'):
            (folder(num)/name).unlink(missing_ok=True)
    last_link=None
    def shutdown(*_):raise SystemExit()
    signal.signal(signal.SIGTERM,shutdown)
    station.ACK.unlink(missing_ok=True)
    try:
        while True:
            if station.PAUSE.exists():
                try:paused=json.loads(station.PAUSE.read_bytes())
                except (ValueError,OSError):time.sleep(.05);continue
                for num in list(pool):
                    if num in paused:halt(num)
                station.ACK.touch()
                while station.PAUSE.exists():time.sleep(.05)
                station.ACK.unlink(missing_ok=True)
            state=profiles()
            revision=profiles.generation
            wanted=by_port(state)
            for num,(child,name) in list(pool.items()):
                if not child.is_alive() or wanted.get(num,{}).get('name')!=name:
                    if not child.is_alive():backoff[num]=time.monotonic()+4
                    halt(num)
            lines={}
            for num,p in wanted.items():
                work=folder(num)
                work.mkdir(mode=0o750,exist_ok=True)
                if num not in pool and time.monotonic()>=backoff.get(num,0):
                    child=mp.get_context('fork').Process(target=worker,args=(num,p['name']))
                    child.start()
                    pool[num]=(child,p['name'])
                try:lines[num]=(work/'interface').read_text()
                except OSError:lines[num]=p['name']+' / Starting'
            # Publish a compact startup snapshot only when something changes.
            if last_link!=(revision,lines):
                for name,body in [('interface',' | '.join(lines.values()) or 'Network only'),
                                  ('ports.json',json.dumps(lines)),
                                  ('link.json',json.dumps(dict(generation=revision,ports=lines)))]:
                    dest=RUN/name
                    tmp=dest.with_suffix('.next')
                    tmp.write_text(body)
                    tmp.replace(dest)
                last_link=revision,lines
            time.sleep(.65)
    finally:
        for num in list(pool):halt(num)

def worker(num,name):
    global ALSA_CONFIG,DRIVE_ACK,DRIVE_PATH
    os.setsid()
    profiles=profile_reader()
    import rx_meter
    work=folder(num)
    use_test_port(num)
    rx_meter.OUT=work/'rx.json'
    ALSA_CONFIG=work/'alsa.conf'
    DRIVE_PATH=work/'drive.sock'
    DRIVE_ACK=work/'drive.json'

    meter=None
    shared=True
    retries=0
    rx_meter.put("off")
    listener = radio_tests.listen()
    live_db=None
    child=None
    previous=None
    def stop():
        nonlocal meter
        if child is not None:(RUN/f'ardop-{num}').unlink(missing_ok=True)
        if meter:
            meter.stop()
            meter=None
        if child and child.poll() is None:
            child.terminate()
            try: child.wait(4)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
    signal.signal(signal.SIGTERM,lambda *_: sys.exit(0))
    try:
        while True:
            state=profiles()
            p=state['profiles'].get(name)
            if name not in state['enabled'] or not p or p['rf_port']!=num:return
            missing=not safe(state,p)
            changed=modem_changed(previous,p)
            if missing:
                if previous is not None:radio_tests.stop_tune()
                stop()
                child=None
                rx_meter.put("offline")
            elif drive_only(previous,p) and child and child.poll() is None:
                # A drive-only edit never closes BPQ's command or data socket.
                live_db=None
            elif changed or (child and child.poll() is not None):
                stop()
                if changed:
                    shared=True
                    retries=0
                elif p.get('modem')=='ardop':
                    # USB enumeration can precede ALSA readiness. A direct retry
                    # loses the shared PCM and scope socket for the entire session.
                    retries=min(4,retries+1)
                    if retries>1:
                        time.sleep(.25*2**retries)
                        if profiles()!=state or not safe(state,p):continue
                    shared=True
                elif shared and p['mode']=='audio':
                    shared=False
                    print('Retrying with direct capture, RX display disabled',flush=True)
                cmd=command(p,shared,state['station'])
                env = os.environ.copy()
                if p['mode']=='audio':
                    env['ALSA_CONFIG_PATH'] = str(ALSA_CONFIG)
                live_db=None
                DRIVE_ACK.unlink(missing_ok=True)
                if xara(p):
                    DRIVE_PATH.unlink(missing_ok=True)
                    env['COTO_DRIVE_SOCKET']=str(DRIVE_PATH)
                watch=cmd and p['mode']=='audio' and not xara(p)
                child=subprocess.Popen(cmd,env=env,stdout=subprocess.PIPE if watch else None,
                                       stderr=subprocess.STDOUT if watch else None) if cmd else None
                events=None
                if watch:
                    from packet_monitor import ModemEvents
                    events=ModemEvents(child.stdout,p.get('modem')=='mercury')
                if p['mode']=='audio' and shared:
                    rx_meter.put('starting')
                    meter=rx_meter.Monitor(env,child,None if xara(p) else (work,station.endpoint(num),p,events))
                else:
                    rx_meter.put('offline' if p['mode']=='audio' else 'off')
            previous=p if not missing else None
            if xara(p) and child and live_db!=p['drive_db']:
                try:
                    control_drive(p['drive_db'])
                    tmp=DRIVE_ACK.with_suffix('.tmp')
                    tmp.write_text(json.dumps(dict(db=p['drive_db'],time=time.monotonic(),pid=child.pid)))
                    tmp.replace(DRIVE_ACK)
                    live_db=p['drive_db']
                except OSError:pass
            # PORTS uses the real BPQ link plus a short-lived mode flag.
            # Only publish the mode and monotonic time, never profile details.
            running=not missing and child is not None and child.poll() is None
            connected=running and linked(num,station.is_arq(p))
            # Hint only. Actual link status still requires both established sockets.
            if running and p.get('modem')=='ardop' and not connected:
                hint=RUN/f'ardop-{num}'
                if not hint.exists():hint.touch()
            if connected:retries=0
            if meter and meter.scope:meter.scope.linked=connected
            mode='-'
            if connected and (not xara(p) or live_db is not None):
                mode='R' if p.get('rx_only') else 'T'
            marker=RUN/f'port-{num}'
            tmp=marker.with_suffix('.next')
            tmp.write_text(f'{int(time.monotonic())} {mode}\n')
            tmp.chmod(0o644)
            tmp.replace(marker)
            detail='Network only' if p['mode']=='off' else p['name']+' / '+('device absent' if missing else 'adapter running' if child and child.poll() is None else 'reconnecting')
            if p['mode']!='off':detail+=f" / Port {station.rf_port(p)}"
            if p.get('band'):
                if p.get("frequency"):detail+=" / "+p["frequency"]+" MHz"
                if xara(p):
                    if live_db is None:detail+=' / Drive pending'
                    detail+=' / Registered' if station.xara_registered(state['station']) else ' / Standard'
                    detail+=f" / {station.xara_label(p)} / {p['drive_db']} dB / "+('BPQ linked' if connected else 'Waiting for BPQ')
                elif p.get('modem')=='ardop':
                    detail+=f" / ARDOP HF {p['bandwidth']} Hz max / {p['drive_db']} dB"
                elif p.get('modem')=='mercury':
                    detail+=f" / Mercury HF {p['bandwidth']} Hz / {p['drive_db']} dB"
                else:
                    detail+=f" / {p['band']} {BANDS[p['band']]} baud AFSK"
                    if station.packet_hf(p):detail+=f" / {p['drive_db']} dB" 
            if not xara(p) and child:detail+=' / '+('BPQ linked' if connected else 'Waiting for BPQ')
            if p['mode']=='audio':
                detail += ' / RX ' + p['rx_channel'].title()
            if p['mode']=='audio':
                detail += ' / Receive only' if p.get('rx_only') else ' / Receive and transmit'
            report=work/'interface'
            if not report.exists() or report.read_text()!=detail:
                stage=report.with_suffix('.tmp')
                stage.write_text(detail)
                stage.replace(report)
            radio_tests.wait_for_test(listener,p,running and (not xara(p) or live_db is not None),
                                      state['station'],verify_test_device)
    finally:
        (RUN/f'port-{num}').unlink(missing_ok=True)
        (RUN/f'ardop-{num}').unlink(missing_ok=True)
        radio_tests.stop_tune()
        listener.close()
        stop()

@contextmanager
def pause_ports(changed):
    # Stop the old KISS endpoint before changing BPQ's identity or modem settings.
    # Only the worker can create the paused acknowledgement in its runtime directory.
    if station.PAUSE.exists() or station.ACK.exists():
        raise ValueError('Radio is switching. Retry in a moment.')
    if not changed:
        yield
        return
    tmp=station.PAUSE.with_suffix('.new')
    tmp.write_text(json.dumps(sorted(changed)))
    tmp.replace(station.PAUSE)
    try:
        for _ in range(150):
            if station.ACK.exists():break
            time.sleep(.1)
        else:raise ValueError('Could not pause radio. Settings unchanged.')
        yield
    finally:
        station.PAUSE.unlink(missing_ok=True)
        for _ in range(20):
            if not station.ACK.exists():break
            time.sleep(.05)

def commit(state,prior,updated,changed):
    with pause_ports(changed):
        if updated!=prior:station.apply(dict(updated,previous=prior['network']))
        try:save(state)
        except OSError:
            if updated!=prior:station.apply(dict(prior,previous=updated['network']))
            raise

class ProfileServer(socketserver.UnixStreamServer):
    # Run in the API service's single request loop, including after a browser
    # has disappeared. Only write the final level once PTT has been released.
    def service_actions(self):
        if Handler.pending is not None:Handler.finish_tune()

class Handler(BaseHTTPRequestHandler):
    pending=None
    tune_error=''
    tune_start_token=None
    tune_result=None
    next_contact=0

    @classmethod
    def finish_tune(cls):
        if cls.pending is None:return dict(active=False,remaining=0,error=cls.tune_error)
        use_test_port(cls.pending['rf_port'])
        result=radio_tests.tune_status()
        if result['active']:return result
        if cls.pending is not None:
            before=cls.pending
            cls.pending=None
            try:
                if result['error'] or result.get('drive_db') is None:
                    raise ValueError('No confirmed drive')
                state=read_state()
                if before['name'] not in state['enabled'] or state['profiles'][before['name']]!=before:
                    raise ValueError('Profile changed')
                after=dict(before,drive_db=result['drive_db'])
                station.drive_db(after['drive_db'])
                if station.is_arq(after):station.xara_settings(after)
                if drive_only(before,after):
                    state['profiles'][before['name']]=after
                    save_drive(state,before,after)
            except Exception as exc:
                print('Tune save failed:',exc,flush=True)
                cls.tune_error='Drive not saved. Refresh radio profiles.'
        if cls.tune_error:
            result['error']=result['error'] or cls.tune_error
        # The service loop can finish and save before the next browser poll.
        cls.tune_result=(cls.test_token,result)
        return result

    test_token = secrets.token_hex(16)
    def log_message(self,*a): pass
    def reply(self,code,value):
        b=json.dumps(value).encode()
        self.send_response(code)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(b)))
        self.end_headers()
        self.wfile.write(b)
    def do_GET(self):
        devices = inventory()
        try:
            devices['suggested'] = usb_choices(devices['serial'])
        except OSError:
            devices['suggested'] = {}
        try:
            report=json.loads(network.REPORT.read_bytes())
            if abs(time.time()-report['stamp'])>12:raise ValueError()
        except (OSError,ValueError,KeyError):report={'error':'Service unavailable'}
        state=read_state()
        active=state['profiles'][state['active']]
        # Prefer a proven, connected FTX-1 pairing. Fall back only to the
        # unambiguous Yaesu-style left-channel pairing from USB discovery.
        pairs={(p['audio'],p['serial']) for p in state['profiles'].values()
               if p.get('model','').casefold()=='ftx-1' and p.get('interface')=='internal'
               and p.get('audio') in devices['audio'] and p.get('serial') in devices['serial']
               and safe(state,p)}
        ftx1={}
        if len(pairs)==1:
            audio,serial=next(iter(pairs))
            ftx1=dict(audio=audio,serial=serial)
        elif not pairs:
            match=devices['suggested'].get('internal',{})
            if match.get('rx_channel')=='left':
                ftx1=dict(audio=match['audio'],serial=match['serial'])
        public={k:v for k,v in state.items() if k!='pins'}
        st=state['station']
        names={i:st['port_name_'+str(i)] for i in range(1,7)}
        names.update({i:row['name'] for i,row in enumerate(st['extra_ports'],7)})
        public.update(generation=generation(),kinds=station.kinds(st),names=names,services=service_masks(state))
        self.reply(200,dict(public,rf_port=station.rf_port(active),devices=devices,hardware_templates={'ftx1':ftx1},bands=BANDS,test_token=Handler.test_token,network_status=report))
    def do_POST(self):
        try:fd=radio_tests.radio_lock()
        except ValueError as e:return self.reply(409,dict(error=str(e)))
        try:return self._post()
        finally:os.close(fd)
    def _post(self):
        try:
            if self.headers.get('X-COTO-Action')!='radio' or self.headers.get_content_type()!='application/json':
                raise ValueError('Submit using the COTO dashboard.')
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=32768: raise ValueError('Invalid request size.')
            data=json.loads(self.rfile.read(n))
            if data['action'] in ('tune_stop','tune_status'):
                token=data.get('token')
                stopping=data['action']=='tune_stop'
                # A stop can race the start reply, before the UI has the new token.
                if token!=Handler.test_token and not (stopping and token in (None,Handler.tune_start_token)):
                    return self.reply(200,dict(active=False,remaining=0,error='Tune selection expired. Check PTT.'))
                if Handler.pending:
                    use_test_port(Handler.pending['rf_port'])
                    if stopping:
                        radio_tests.request_test({},'stop')
                    elif time.monotonic()>=Handler.next_contact:
                        radio_tests.request_test({},'contact')
                        Handler.tune_start_token=None
                        Handler.next_contact=time.monotonic()+1
                elif Handler.tune_result and Handler.tune_result[0]==token:
                    return self.reply(200,Handler.tune_result[1])
                return self.reply(200,Handler.finish_tune())
            if data['action']=='tune_level':
                if (Handler.pending is None or data.get('token')!=Handler.test_token or
                    data.get('name')!=Handler.pending['name']):
                    raise ValueError('Tune selection expired.')
                level=station.modem_drive(Handler.pending,data.get('drive_db'))
                radio_tests.request_test(level,'level')
                return self.reply(200,{'ok':True})
            if Handler.finish_tune()['active']:
                raise ValueError('Stop Tune before changing other settings.')
            state=read_state()
            prior=station.settings(state)
            if data.get('token')!=Handler.test_token:raise ValueError('Settings changed. Reload first.')
            # Beacon and migration edits can mutate a profile in place.
            old={num:p.copy() for num,p in by_port(state).items()}
            name=data.get('name') or data.get('profile',{}).get('name')
            previous=state['profiles'][name].copy() if name in state['profiles'] else None
            if data['action']=='services':
                update_services(state,data.get('services'))
                Handler.test_token=secrets.token_hex(16)
                return self.do_GET()
            if data['action']=='test':
                if name not in state['enabled'] or not safe(state,previous):raise ValueError('Check the selected USB radio.')
                use_test_port(previous['rf_port'])
                Handler.test_token = secrets.token_hex(16)
                if data['test'] not in ('ptt','tone','packet','tune'):raise ValueError('Invalid test.')
                if data['test']=='tune' and data.get('drive_db')!=previous.get('drive_db'):
                    raise ValueError('Reload the saved drive before tuning.')
                radio_tests.request_test(clean(previous), data['test'])
                if data['test']=='tune':
                    Handler.tune_error=''
                    Handler.tune_start_token=data['token']
                    Handler.next_contact=0
                    Handler.pending=previous
                    try:
                        return self.reply(200,dict(Handler.finish_tune(),test_token=Handler.test_token))
                    except OSError:
                        radio_tests.request_test({},'stop')
                        raise
                return self.do_GET()
            if data['action']=='delete':
                if previous is None or previous['mode']=='off':
                    raise ValueError('Select a saved radio profile to delete.')
                if name in state['enabled']:
                    raise ValueError('Deactivate this profile in Communication Ports before deleting it.')
                del state['profiles'][name]
                state.get('pins',{}).pop(name,None)
                state['assigned']={port:n for port,n in state['assigned'].items() if n!=name}
                retired=state.setdefault('retired_profile_names',[])
                if name not in retired:retired.append(name)
            elif data['action']=='rename':
                new_name=str(data.get('new_name','')).strip()
                if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 ._+-]{0,39}',new_name) or new_name==DEFAULT['name']:
                    raise ValueError('Supply a valid profile name.')
                if new_name!=name:rename_profile(state,name,new_name)
            elif data['action']=='map_comment':
                # A comment edit must never change reporting, ports or identity.
                new=station.identity(dict(state['station'],map_comment=data['comment']))
                if new==state['station']:return self.do_GET()
                state['station']=new
            elif data['action']=='station':
                if data.get('token')!=Handler.test_token:raise ValueError('Settings changed. Reload first.')
                if not (station.PORT_DEFAULTS.keys()|station.PORT_FORMATS.keys())<=data['station'].keys() or not {'sysop','xara_registered_call'}<=data['station'].keys() or not station.MAP_DEFAULTS.keys()<=data['station'].keys():raise ValueError('Reload Station settings before saving.')
                if 'extra_ports' not in data['station']:raise ValueError('Refresh Station settings.')
                new=station.identity(data['station'])
                if new==state['station']:return self.do_GET()
                old_kinds=station.kinds(state['station'])
                if any(station.kinds(new).get(n)!=k for n,k in old_kinds.items()):
                    raise ValueError('Existing port numbers and services are permanent.')
                state['station']=new
            elif data['action']=='network':
                if data.get('token')!=Handler.test_token:raise ValueError('Settings changed. Reload first.')
                state['network']=network.clean(data['network'],state['station']['call'])
                if state['network']==prior['network']:return self.do_GET()
            elif data['action']=='beacon':
                if data.get('token')!=Handler.test_token:raise ValueError('Settings changed. Reload first.')
                p=state['profiles'][data['name']]
                if p['mode']=='off':raise ValueError('Choose a radio first.')
                if station.is_arq(p):raise ValueError('AX.25 beacons are unavailable with ARQ modems.')
                p.update(station.beacon(data['beacon']))
            elif data['action']=='save':
                if data.get('token')!=Handler.test_token:raise ValueError('Settings changed. Reload first.')
                # Legacy packet profiles on disk omit false. New submissions
                # must choose explicitly, even when the profile is inactive.
                if data['profile'].get('mode')=='audio' and type(data['profile'].get('rx_only')) is not bool:
                    raise ValueError('Choose receive only or receive and transmit before saving.')
                if station.is_arq(data['profile']) and not {'bandwidth','drive_db','rx_only'}<=data['profile'].keys():
                    raise ValueError('Reload Radio Profiles before saving modem settings.')
                if data['profile'].get('mode')!='off' and 'rf_port' not in data['profile']:
                    raise ValueError('Refresh Radio Profiles before selecting a port.')
                if station.packet_hf(data['profile']) and 'drive_db' not in data['profile']:
                    raise ValueError('Refresh Radio profiles before saving HF drive.')
                p=clean(data['profile'])
                old_name=data.get('from_name')
                if p['mode']=='off':
                    raise ValueError('Network only is reserved.')
                if old_name=='' and p['name'] in state['profiles']:
                    raise ValueError('Choose a unique name or select the saved profile to edit it.')
                if old_name and old_name not in state['profiles']:
                    raise ValueError('The original radio profile is unavailable. Reload Radio Profiles.')
                renamed=bool(old_name and old_name!=p['name'])
                if renamed:rename_profile(state,old_name,p['name'])
                existing=state['profiles'].get(p['name'],{})
                if station.is_arq(existing) and 'modem' not in data['profile']:
                    raise ValueError('Refresh this page before editing an ARQ profile.')
                current=existing
                if existing and existing.get('rf_port')!=p.get('rf_port') and p['mode']=='audio' and not p.get('rx_only'):
                    raise ValueError('Save the new port in receive-only mode first.')
                if p['name'] in state['enabled'] and p.get('rf_port')!=current.get('rf_port'):
                    if p['mode']!='audio' or not same_hardware(p,current):
                        raise ValueError('Activate Network only before changing active hardware.')
                elif p['name'] in state['enabled']:
                    if current['mode']!='off':current=dict(current,**station.beacon(p))
                    if current['mode']==p['mode'] and p['mode'] in ('tcp','serial'):
                        current.update(station.packet_timing(p))
                    if current['mode']=='audio' and p['mode']=='audio':
                        if bool(current.get('rx_only')) != bool(p.get('rx_only')):
                            if data.get('token') != Handler.test_token or type(data['profile'].get('rx_only')) is not bool:
                                raise ValueError('Refresh before changing operation.')
                            if not p.get('rx_only'):require_devices(p)
                        current = dict(current, rx_channel=p['rx_channel'], **station.options(p))
                        current.pop('rx_only', None)
                        if station.is_arq(p):
                            if current.get('modem')!=p.get('modem'):
                                raise ValueError('Select Network only before changing modems.')
                            current.update(station.xara_settings(p))
                            current['rx_only']=p['rx_only']
                        if p.get('rx_only'):
                            current['rx_only'] = True
                    if p!=current:
                        raise ValueError('Select Network only before changing the active band or hardware.')
                if p['name'] in state['enabled']:
                    if not safe(state,p):raise ValueError('Verify the physical USB interface before editing an active radio.')
                    if any(conflict(p,state['profiles'][k]) for k in state['enabled'] if k!=p['name']):
                        raise ValueError('Deactivate the other profile on that port first.')
                elif p['mode']!='off' and not (renamed and p==existing):
                    try:state.setdefault('pins',{})[p['name']]=identify(p)
                    except (OSError,ValueError):
                        # Editing a disconnected inactive profile must not discard its pins.
                        enabling_tx=existing.get('rx_only') and not p.get('rx_only')
                        if p['name'] in state.get('pins',{}) and (not same_hardware(p,existing) or enabling_tx):
                            raise ValueError('Reconnect the saved USB interface before changing hardware or enabling transmit.')
                state['profiles'][p['name']]=p
            elif data['action']=='activate':
                p=state['profiles'][data['name']]
                if p.get('setup'):
                    raise ValueError('Complete and save the device settings before activation.')
                if p.get('modem')=='ardop' and not os.access(ARDOP,os.X_OK):
                    raise ValueError('Install ARDOP before activating this profile.')
                if p.get('modem')=='mercury' and not os.access(MERCURY,os.X_OK):
                    raise ValueError('Install Mercury before activating this profile.')
                if xara(p) and not os.access(XARA,os.X_OK):
                    raise ValueError('Install Xara before activating this profile.')
                clean(p)
                require_devices(p)
                activate(state,p['name'],data.get('replace',[]))
            elif data['action'] in ('restart','deactivate'):
                if name not in state['enabled']:raise ValueError('Select an enabled radio.')
                if data['action']=='deactivate':state['enabled'].remove(name)
            else:raise ValueError('Unknown action.')
            station.migrate(state)
            updated=station.settings(state)
            new=by_port(state)
            changed=affected_ports(old,new,prior['station'],updated['station'])
            if data['action']=='restart':changed.add(previous['rf_port'])
            if data['action']=='save' and name in state['enabled'] and not renamed and drive_only(previous,p):
                save_drive(state,previous,p)
            elif changed or updated!=prior:commit(state,prior,updated,changed)
            else:save(state)
            Handler.test_token = secrets.token_hex(16)
            self.do_GET()
        except (OSError,http.client.HTTPException):
            self.reply(503,{'error':'Check radio status and refresh the page.'})
        except (KeyError,TypeError,ValueError,AttributeError) as e:
            self.reply(400,{'error':str(e)})

if __name__=='__main__':
    if sys.argv[1]=='worker': supervise()
    else:
        station.PAUSE.unlink(missing_ok=True)
        publish_services(read_state())
        path=Path('/run/coto-profiles/api.sock')
        path.unlink(missing_ok=True)
        with ProfileServer(str(path),Handler) as server:
            os.chmod(path,0o660)
            profiles_ready()
            server.serve_forever(poll_interval=.25)
