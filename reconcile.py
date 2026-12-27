import subprocess as sp, hashlib,io,tarfile,json,re,yaml,sys
from pathlib import Path as P
import runtime_manifest as manifest,shlex
from coto import packages
from pyfatfs.PyFatFS import PyFatFS
if sys.argv[1:] not in ([],['--live']):
 sys.exit('Usage: python work/reconcile.py [--live]')
live_requested=sys.argv[1:]==['--live']
def pi(cmd,data=None):
 if not live_requested:raise RuntimeError('Offline verification cannot access the node')
 return sp.check_output(['ssh.exe','-o','BatchMode=yes','-o','ConnectTimeout=6','-o','StrictHostKeyChecking=yes','-o','HostKeyAlias=coto.local','-o','UserKnownHostsFile=outputs/COTO-current-hosts','-i','outputs/COTO-login','coto@192.168.4.33',cmd],input=data)
def unpack(b):
 with tarfile.open(fileobj=io.BytesIO(b)) as t:
  entries=t.getmembers()
  assert all(m.isfile() for m in entries) and len(entries)==len({m.name for m in entries})
  return {m.name:t.extractfile(m).read() for m in entries}
if not __debug__:raise RuntimeError('Release checks require assertions')
build=P('work/BUILD').read_text().strip()
assert build.isascii() and build.isdecimal() and int(build)>0
img=P(f'outputs/COTO-ARM64-{build}.img')
def digest(p,start=0):
 with p.open('rb') as f:
  f.seek(start)
  return hashlib.file_digest(f,'sha256').hexdigest()
sha=digest(img)
assert sha==img.with_suffix('.sha256').read_text().split()[0]
assert digest(img,545259520)==digest(P('work/raw.img'),545259520)
with PyFatFS(str(img),offset=8388608,read_only=True) as fs:
 config=fs.readtext('config.txt').splitlines()
 assert 'dtparam=spi=on' in config and 'arm_64bit=1' in config
 assert 'dtoverlay=dwc2,dr_mode=host' in config[config.index('[all]')+1:]
 assert fs.exists('bcm2710-rpi-zero-2-w.dtb')
 b=fs.readbytes('coto.tgz')
 init=yaml.safe_load(fs.readtext('user-data'))['write_files'][0]['content'].encode()
 assert hashlib.sha256(b).hexdigest().encode() in init
 outer=unpack(b)
inner=unpack(outer['private.tgz'])
assert inner.keys()==manifest.PAYLOAD
assert outer['packages.py']==P('work/coto/packages.py').read_bytes()
assert b"run(*install_cmd,'-y')" in outer['build.py']
assert b'APT::Update::Error-Mode=any' in outer['build.py']
assert b'.coto-base-owner' in outer['build.py']
assert b'python3 -B packages.py' in outer['install.sh']
pages=('starting','setup','url','joining','joinfailed','offline','bench','clock','installing','retry','ready','failed')
assert outer.keys()==set(('build.py probe.py packages.py screen.py portal.py linkhealth.py link-logging.sh '
    'pilinbpq64 bpq32.cfg UIUtil.cfg BUILD private.tgz pass install.sh coto-portal.service coto-install.service').split()) | {
    page+'.raw' for page in pages} | {'glyph'+str(ord(c)) for c in '0123456789.'}
for page in pages:
 assert len(outer[page+'.raw'])==240*240*2,page
for char in '0123456789.':
 assert len(outer['glyph'+str(ord(char))])==15*26*2,char
assert hashlib.sha256(outer['pilinbpq64']).hexdigest().encode() in outer['build.py']
# The port switches require the COTO host hooks and matching application numbers.
for hook in (b'/run/coto-profiles/services',b'CotoReadServices',b'CotoPermits',b'CotoInput'):
 assert hook+b'\0' in outer['pilinbpq64'],hook
assert b'APPLICATION 1,BBS,' in inner['bpq32.cfg'] and b'APPLICATION 2,CHAT,' in inner['bpq32.cfg']
assert b'Type=notify' in inner['coto-profiles.service']
assert b'After=coto-guard.service coto-profiles.service' in inner['linbpq.service']
assert b'ExecStartPre=/usr/bin/test -r /run/coto-profiles/services' in inner['linbpq.service']
assert not {'station.ini','direwolf.conf.sample','wg44.conf.sample'} & outer.keys()
assert not {'scope_math.c','xara-arm64.tgz','xara-monitor','xcheck.py'} & inner.keys()
assert inner['scope_math.so']==P('work/private/scope_math.so').read_bytes()
for name in ('mercury','ardopcf','xara'):
 assert hashlib.sha256(inner[name]).hexdigest().encode()+b'  '+name.encode() in inner['setup.sh'],name
# Match the ARM64 executable verified against Cargo's ALSA + registered build.
xara=inner['xara']
assert inner['xara-LICENSE'] and inner['xara-README.md']
assert hashlib.sha256(xara).hexdigest()=='34f1c378b8720efc4e5f676209cd82cb7021eb53860b1f7a212933be0ab0956b'
assert b'COTO_DRIVE_SOCKET' in xara and b'not built with registered features' not in xara
del xara
for name in ('setup.sh','guard-install.sh','guard.nft','coto-guard.service','nginx.conf','safari-nginx.conf',
             'community.py','network.py','telnet_users.py','coto-network.service',
             'radios.py','coto-profiles.service','linbpq.service','safari.py','device.py','login.py',
             'recovery.py','meter.py','radio_tests.py','packet_monitor.py','rx_meter.py','scope.js','coto-stream.js'):
 assert inner[name]==P('work/private',name).read_bytes(),name
assert outer['BUILD'].strip()==build.encode()
assert b"['Node','BBS','Chat']" in inner['ports.html'] and b'mask&(1<<i)' in inner['ports.html']
assert outer['bpq32.cfg']==inner['bpq32.cfg']
assert not re.search(rb'(?im)^\s*USER\s*=',inner['bpq32.cfg'])
assert all(field in inner['bpq32.cfg'].splitlines() for field in
           (b' TCPPORT=8010',b' MAXSESSIONS=5',b' SECURETELNET=1',b' UDP 11093'))
assert json.loads(inner['profiles.json'])['active']=='Network only'
dash=inner['dashboard.html']
assert b'cpu_percent' in inner['status.py'] and b'cpu_percent' in dash
assert b'height:22px' in dash and b'background:transparent;color:white' in dash and b'9/5+32' in dash
assert b'href="/telnet-users"' not in dash and b'href="/network"' in dash
assert b'href="/telnet-users"' in inner['network.html'] and b'updateStatusLink' in inner['network.html']
assert b'PUBLIC_PATHS' in inner['community.py'] and b'cyberpunk-signal' in inner['status_colors.py']
files={**outer,**inner,'init.sh':init}
for n,v in files.items():
 assert not re.search(rb'-----BEGIN [^-]*PRIVATE KEY-----',v),n
 if n.endswith('.py'):compile(v,n,'exec')
paths={}
for n in inner:
 if n in ('setup.sh','profiles.json','bpq32.cfg','local-cert.sh'):continue
 paths[n]=('/etc/systemd/system/' if n.endswith(('.service','.socket')) else '/usr/local/lib/coto/')+n
for unit in inner['ip-services'].decode().split():
 assert re.fullmatch(r'[a-zA-Z0-9_-]+',unit)
 key='accounting-'+unit
 paths[key]=f'/etc/systemd/system/{unit}.service.d/70-coto-traffic.conf'
 files[key]=inner['ip-accounting.conf']
paths['coto-telnet.sudoers']='/etc/sudoers.d/coto-telnet'
paths['pilinbpq64']='/opt/k6spx-coto/bench1/linbpq'
paths['linkhealth.py']='/opt/coto/linkhealth.py'
paths['link-logging.sh']='/opt/coto/link-logging.sh'
paths['portal.py']='/opt/coto/portal.py'
paths['screen.py']='/opt/coto/screen.py'
assert b'coto-release.json' in outer['install.sh'] and b'software-build' in dash
assert outer['install.sh']==P('work/install.sh').read_bytes()
paths['xara']='/usr/local/bin/xara'
assert inner['xara'][18:20]==bytes([183,0])
assert b'ln -sfn /usr/local/lib/coto/xara /usr/local/bin/xara' in inner['setup.sh']
for n in ['coto-install.service','coto-portal.service']:paths[n]='/etc/systemd/system/'+n
assert b'24.85' in inner['radio_tests.py'] and b'25 seconds' in inner['radio.html']
assert b'tune_level' in inner['radios.py'] and b'DRIVELEVEL' in inner['station.py']
assert b'--registered' in inner['radios.py'] and not json.loads(inner['profiles.json'])['station'].get('xara_registered_call')
print('Image hash',sha)
assert b'sh /opt/coto/link-logging.sh' in init
assert b'link-events' in dash and b'15 minutes of stable Wi-Fi' in dash and b'now-self.since>=900' in files['linkhealth.py']
for n in ['portal.py','screen.py','linkhealth.py','link-logging.sh']:assert files[n]==P('work',n).read_bytes()
for n in ['status.py','nginx.conf','safari-nginx.conf']:assert files[n]==P('work/private',n).read_bytes()
fresh=json.loads(inner['profiles.json'])
sys.path.insert(0,'work/private')
import station
assert outer['UIUtil.cfg']==station.initial_ui(fresh)
assert station.render_ui(outer['UIUtil.cfg'],station.settings(fresh))==outer['UIUtil.cfg']
assert fresh['station']['call']=='N0CALL' and not fresh['enabled'] and not fresh['assigned']
assert all(p['setup'] and p['rx_only'] and not (p['audio'] or p['serial'] or p['frequency'])
           for p in fresh['profiles'].values() if p['mode']=='audio')
assert fresh['station']['latitude']==fresh['station']['longitude']==''
assert fresh['station']['map_source']=='grid' and b'LOCATOR=AA00aa' in inner['bpq32.cfg']
assert b'Use My Location' in dash and b'map_precision' in dash
import themes
assert inner['coto-relay.ttf']==themes.font_path.read_bytes()
for k in ('station.py','radios.py','profiles.json',*themes.pages):
 assert files[k]==(themes.render(P('work/private')/k).encode() if k.endswith('.html') else P('work/private',k).read_bytes()),k
for file in ['nginx.conf','safari-nginx.conf']:
 assert b'location = /logout {' in inner[file] and b'location = /session.js' in inner[file]
 assert b'sub_filter ' in inner[file] and b'data-xara src="/coto-bpq.js?' in inner[file]
 assert all(n in inner[file] for n in (b'/coto-xara.css',b'/coto-bpq.css',b'/coto-relay.ttf'))
assert inner['session.js']==P('work/private/session.js').read_bytes()
assert inner['coto-bpq.js'].startswith(inner['session.js'])
assert b'id="sign-out"' in dash and b'/session.js' in dash
if not live_requested:
 print('Offline image verified',sha,len(paths),'runtime files')
 sys.exit()
installed=pi('sudo cat '+str(packages.PATH))
current=packages.inventory(pi(shlex.join(packages.QUERY)).decode())
changes=packages.drift(installed.decode(),current)
if changes:print('Package changes since installation',changes)
img.with_name(img.stem+'-packages.tsv').write_bytes(current.encode())
pi('sh -n',b'\n'.join(v for n,v in files.items() if n.endswith('.sh')))
live={line.split()[1]:line.split()[0] for line in pi('sudo sha256sum '+' '.join(paths.values())).decode().splitlines()}
diff=[n for n,p in paths.items() if live.get(p)!=hashlib.sha256(files[n]).hexdigest()]
print('Runtime differences',diff)
profile_bytes=pi('sudo cat /var/lib/coto-profiles/profiles.json')
state=json.loads(profile_bytes)
assert state['station']==station.identity(state['station'])
assert b'coto.bpq.appearance' in inner['dashboard.html'] and b'coto.bpq.appearance' in inner['coto-bpq.js']
assert dash.count(b'id="coto-theme"')==1 and b'id="coto-theme"' in dash.split(b'</header>')[0]
assert state['station']['sysop']==''
assert pi("sudo grep -E '^  (BBSName|SYSOPCall) =' /var/lib/linbpq/linmail.cfg").count(b'N0CALL')==2
assert b'ApplNum = 2;' in pi("sudo grep ApplNum /var/lib/linbpq/chatconfig.cfg")
ui=pi('sudo cat /var/lib/linbpq/UIUtil.cfg')
assert station.render_ui(ui,station.settings(state))==ui
assert state['active'] in state['profiles']
assert not diff,'Runtime changes pending. Release number left unchanged.'
bpq=pi('sudo cat /var/lib/linbpq/bpq32.cfg')
filtered=[l for l in bpq.splitlines() if not re.match(rb'(?i)^\s*USER\s*=',l)]
assert filtered==station.render(inner['bpq32.cfg'],station.settings(state)).splitlines()
manifest=''.join(live[p]+'  '+p+'\n' for p in sorted(paths.values()))
expected=dict(live)
expected[str(packages.PATH)]=hashlib.sha256(installed).hexdigest()
for p,content in [('/var/lib/coto-profiles/profiles.json',profile_bytes),('/var/lib/linbpq/bpq32.cfg',bpq),('/var/lib/linbpq/UIUtil.cfg',ui)]:
 expected[p]=hashlib.sha256(content).hexdigest()
program=P('work/record_release.py').read_text()
pi('sudo python3 -IB -',('build='+str(int(build))+'\nexpected='+repr(expected)+'\n'+program).encode())
P(f'work/build{build}-matches.txt').write_text(manifest)
img.with_name(img.stem+'-runtime.sha256').write_text(manifest)
print(len(paths),'matches. Recorded software build',build)
