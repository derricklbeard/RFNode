"""On-demand Build 29 updates. Only fixed destinations and commands."""
import urllib.error
import base64, contextlib, hashlib, http.server, json, os, platform, re, select
import shutil, socket, socketserver, subprocess, sys, tempfile, time, urllib.request, zipfile
from pathlib import Path

LIB=Path(__file__).resolve().parent
ROOT=Path('/')
STORE=Path('/var/lib/coto-software')
FEED='https://github.com/derricklbeard/RFNode/releases/download/coto-updates/'
TARGET='pi-zero-2-w/arm64/trixie/29'
MIB=1024*1024
LABELS={'coto':'COTO','firewall':'COTO firewall rules','nftables':'nftables',
        'wireguard-tools':'WireGuard tools','kernel':'WireGuard kernel support',
        'linbpq':'LinBPQ','direwolf':'Dire Wolf','mercury':'Mercury','ardop':'ARDOP','xara':'Xara'}
DEBS={'direwolf','nftables','wireguard-tools'}
MODEMS={'mercury':'mercury','ardop':'ardopcf','xara':'xara'}
# Exclude the updater, trust anchor, service units and operator settings.
WEB=set('dashboard.html ports.html telnet.html network.html radio.html session.js coto-stream.js scope.js scope.css direwolf.html mercury.html ardop.html xara-select.html coto-bpq.js coto-bpq.css coto-xara.css coto-relay.ttf'.split())
SERVICES={'radios.py':'coto-profiles','station.py':'coto-profiles','network.py':'coto-profiles',
          'radio_tests.py':'coto-radio','rx_meter.py':'coto-radio','packet_monitor.py':'coto-radio',
          'status.py':'coto-status','community.py':'coto-network','status_colors.py':'coto-network',
          'meter.py':'coto-meter'}
FILES={'coto':WEB|set(SERVICES),'linbpq':{'linbpq'},'firewall':{'guard.nft'},
       **{k:{v} for k,v in MODEMS.items()}}
SETTINGS=('etc/coto-web','etc/coto-safari','etc/wireguard','etc/coto-address','etc/coto-remote-admin',
          'etc/hostname','etc/coto-trusted-wifi','var/lib/coto-profiles','var/lib/coto-usage',
          'var/lib/linbpq/bpq32.cfg','var/lib/linbpq/UIUtil.cfg','var/lib/linbpq/linmail.cfg',
          'var/lib/linbpq/chatconfig.cfg','var/lib/coto-release.json')
class Rejected(Exception):pass
class Deferred(Rejected):pass

def require(ok,msg='Invalid update catalog'):
    if not ok:raise Rejected(msg)

def command(*args,timeout=30):
    return subprocess.run(args,capture_output=True,check=True,timeout=timeout,text=True,
                          env=dict(os.environ,LC_ALL='C',DEBIAN_FRONTEND='noninteractive')).stdout.strip()

def read(path,default=None):
    try:return json.loads(path.read_bytes())
    except FileNotFoundError:return default

def syncdir(folder):
    if os.name=='nt':return
    fd=os.open(folder,os.O_RDONLY)
    try:os.fsync(fd)
    finally:os.close(fd)

def put(path,body,mode=0o600):
    if not isinstance(body,bytes):body=json.dumps(body,allow_nan=False).encode()
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        tmp=Path(f.name)
        try:
            f.write(body)
            if os.name!='nt':os.fchmod(f.fileno(),mode)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            os.replace(tmp,path)
            syncdir(path.parent)
        finally:tmp.unlink(missing_ok=True)

def progress(message,busy=True):
    put(STORE/'status',dict(message=message,busy=busy,stamp=int(time.time())))

def destination(name):
    return ROOT/'opt/coto-node/bench1/linbpq' if name=='linbpq' else LIB/name

def digest(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()

def revision(component):
    names=sorted(FILES[component])
    if len(names)==1:return digest(destination(names[0]))
    d=hashlib.sha256()
    for name in names:d.update((name+'\0'+digest(destination(name))+'\n').encode())
    return d.hexdigest()

def packages():
    raw=command('dpkg-query','-W',r'-f=${db:Status-Status}\t${Package}\t${Version}\n')
    return {n:v for status,n,v in (line.split('\t') for line in raw.splitlines()) if status=='installed' and n in DEBS}

def inventory():
    try:versions=packages()
    except (OSError,subprocess.SubprocessError,ValueError):versions={}
    recorded=read(STORE/'installed',{})
    rows={}
    for k,title in LABELS.items():
        rev=version=''
        if k in DEBS:rev=version=versions.get(k,'')
        elif k=='kernel':
            rev=platform.release()
            support='Unknown'
            if (ROOT/'sys/module/wireguard').exists():support='loaded'
            elif any((ROOT/'lib/modules'/rev/'kernel/drivers/net/wireguard').glob('wireguard.ko*')):
                support='available, unloaded'
            version=rev+' · '+support
        else:
            try:rev=revision(k)
            except OSError:pass
            if rev:
                saved=recorded.get(k,{})
                version=saved.get('version') if saved.get('revision')==rev else None
                if not version:
                    version={'coto':'Build 29','firewall':'Build 29'}.get(k,'Custom')
                    if k=='linbpq' and rev.startswith('9774ac1278fd'):version='Build 29 pinned'
                    if rev.startswith('4344eefabe43'):version='1.9.29'
                    if rev.startswith('f1f3fde5ae75'):version='1.0.4.1.3'
                    if rev.startswith('34f1c378b872'):version='d4c1ef7'
                version+=' · '+rev[:12]
        rows[k]=dict(label=title,installed=version or 'Unknown',revision=rev)
    return rows

def compatible():
    model=(ROOT/'proc/device-tree/model').read_text().strip('\0')
    release=(ROOT/'etc/os-release').read_text()
    return (model.startswith('Raspberry Pi Zero 2 W') and platform.machine()=='aarch64'
            and re.search(r'(?m)^VERSION_CODENAME="?trixie"?$',release) is not None
            and read(ROOT/'var/lib/coto-release.json',{}).get('installed')==29)

class SecureRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,url):
        require(url.startswith('https://'),'Insecure release redirect')
        return super().redirect_request(req,fp,code,msg,headers,url)

def fetch(filename,out,limit):
    opener=urllib.request.build_opener(SecureRedirect())
    with opener.open(FEED+filename,timeout=20) as response,out.open('wb') as target:
        size=0
        while block:=response.read(65536):
            size+=len(block)
            require(size<=limit,'Download exceeds approved size')
            target.write(block)
        if response.headers.get('Content-Length'):
            require(size==int(response.headers['Content-Length']),'Interrupted download')

def verify(path,signature):
    try:
        raw=base64.b64decode(signature,validate=True)
        require(len(raw)==384,'Invalid signature')
        with tempfile.TemporaryDirectory(dir=STORE) as tmp:
            sig=Path(tmp)/'signature'
            sig.write_bytes(raw)
            command('openssl','dgst','-sha256','-verify',str(LIB/'release.pub'),'-signature',str(sig),str(path))
    except (TypeError,ValueError,subprocess.SubprocessError) as error:
        raise Rejected('Signature verification failed') from error

def catalog(envelope):
    raw=base64.b64decode(envelope['data'],validate=True)
    with tempfile.TemporaryDirectory(dir=STORE) as tmp:
        path=Path(tmp)/'catalog'
        path.write_bytes(raw)
        verify(path,envelope['signature'])
    data=json.loads(raw)
    require(data['target']==TARGET and compatible(),'Incompatible model, OS, architecture or build')
    now=int(time.time())
    require(type(data['expires']) is int and now<data['expires']<=now+90*86400,'Expired or invalid release window')
    seq=data['sequence']
    last=read(STORE/'accepted',{})
    fingerprint=hashlib.sha256(raw).hexdigest()
    require(type(seq) is int and seq>0 and (seq>last.get('sequence',0) or
            (seq==last.get('sequence') and fingerprint==last.get('fingerprint'))),'Older or conflicting release')
    updates={}
    for row in data['updates']:
        k=row['component']
        require(k in FILES.keys()|DEBS and k not in updates)
        require(set(row)=={'component','from','version','size','sha256','signature','notes','reboot'})
        require(type(row['size']) is int and 0<row['size']<=32*MIB)
        require(re.fullmatch('[0-9a-f]{64}',row['sha256']) and type(row['reboot']) is bool)
        require(all(isinstance(row[f],str) and 0<len(row[f])<=128 for f in ('from','version')))
        require(isinstance(row['notes'],str) and len(row['notes'])<=2000)
        updates[k]=row
    upstream=data.get('upstream',{})
    require(isinstance(upstream,dict) and all(k in LABELS and isinstance(v,str) and len(v)<=128 for k,v in upstream.items()))
    return dict(sequence=seq,fingerprint=fingerprint,updates=updates,upstream=upstream,expires=data['expires'])

def check():
    put(STORE/'attempt',int(time.time()))
    progress('Checking signed catalog')
    with tempfile.TemporaryDirectory(dir=STORE) as tmp:
        path=Path(tmp)/'catalog.json'
        fetch('catalog.json',path,256*1024)
        envelope=read(path)
        data=catalog(envelope)
    put(STORE/'accepted',dict(sequence=data['sequence'],fingerprint=data['fingerprint']))
    put(STORE/'catalog',dict(envelope=envelope,checked=int(time.time()),data=data))
    (STORE/'failed').unlink(missing_ok=True)
    progress('Catalog verified',False)

def boot_id():
    return (ROOT/'proc/sys/kernel/random/boot_id').read_text().strip()

def available(rows,data):
    return {k:r for k,r in data['updates'].items() if rows[k]['revision']==r['from']}

def summary():
    status=read(STORE/'status',dict(busy=False,message='No checks yet'))
    cached=read(STORE/'catalog',{})
    data=cached.get('data',{})
    valid=not (STORE/'failed').exists() and data.get('expires',0)>time.time()
    rows=inventory()
    choices=available(rows,data) if valid else {}
    for k,item in rows.items():
        item['upstream']=data['upstream'].get(k,'') if valid else ''
        item['offer']=choices.get(k)
    return dict(rows=rows,attempt=read(STORE/'attempt',cached.get('checked')),checked=cached.get('checked'),valid=valid,status=status,
                fingerprint=data.get('fingerprint',''),reboot=read(STORE/'reboot')==boot_id())

def room(needed):
    for base in (STORE,LIB,ROOT/'opt'):
        require(shutil.disk_usage(base).free>=needed+64*MIB,'Insufficient storage. Free space and retry.')

def idle():
    state=read(ROOT/'var/lib/coto-profiles/profiles.json')
    if not state or (ROOT/'run/coto-profiles/applying').exists():
        raise Deferred('Radio state unavailable')
    for name in state['enabled']:
        p=state['profiles'][name]
        if p.get('mode')!='audio' or p.get('rx_only') is not True:
            raise Deferred('Switch transmit-capable ports to receive only or deactivate them')
    for file in (ROOT/'run/coto-radio').glob('p*/*.json'):
        if file.name in ('tune.json','tx-test.json') and read(file,{}).get('deadline',0)>time.monotonic():
            raise Deferred('Wait for Tune or radio test to finish')

@contextlib.contextmanager
def maintenance():
    import fcntl
    # Profile changes and bench tests take a shared lock on this same directory.
    fd=os.open(LIB,os.O_RDONLY)
    try:
        try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise Deferred('Wait for the radio operation to finish')
        with (ROOT/'run/coto-provision.lock').open('a') as lock:
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise Deferred('Network configuration in progress')
            idle()
            yield
    finally:os.close(fd)

def guard_check():
    for chain in ('private_input','private_forward'):
        text=command('nft','-n','list','chain','inet','coto',chain)
        require('policy drop;' in text,'Default-deny firewall health check failed')
        if chain=='private_input':
            require('iifname "wg44" drop' in text and 'iifname "wg0" drop' in text,'VPN isolation check failed')

            require('iifname "wlan0" ip saddr @lan ip daddr @node tcp dport { 22, 443 } accept' in text,
                    'Trusted Wi-Fi access check failed')

def network_state():
    result={}
    for name in ('node','lan','provider','remote'):
        data=json.loads(command('nft','-j','list','set','inet','coto',name))
        result[name]=next(item['set'].get('elem',[]) for item in data['nftables'] if 'set' in item)
    result['interfaces']=sorted(command('wg','show','interfaces').split())
    return result

def deb_check(path,name,version):
    for field,value in [('Package',name),('Version',version),('Architecture','arm64')]:
        require(command('dpkg-deb','-f',str(path),field)==value,'Wrong Debian package, version or architecture')
    require(0<int(command('dpkg-deb','-f',str(path),'Installed-Size'))<=65536,'Package too large')

def stage(component,row,folder):
    path=folder/(component+'.zip')
    fetch(row['sha256']+'.zip',path,row['size'])
    require(path.stat().st_size==row['size'] and digest(path)==row['sha256'],'Incomplete or damaged package')
    verify(path,row['signature'])
    names=[]
    with zipfile.ZipFile(path) as archive:
        require(0<len(archive.infolist())<=len(FILES['coto']),'Invalid package')
        require(sum(info.file_size for info in archive.infolist())<=64*MIB,'Package too large')
        for info in archive.infolist():
            name=info.filename
            allowed={'new.deb','old.deb'} if component in DEBS else FILES[component]
            require(name in allowed and name not in names and info.file_size>0,'Unexpected or duplicate package file')
            names.append(name)
            out=folder/(component+'-'+name)
            with archive.open(info) as src,out.open('wb') as dst:
                shutil.copyfileobj(src,dst,128*1024)
            if component in DEBS:
                deb_check(out,component,row['from'] if name=='old.deb' else row['version'])
            elif component=='firewall':
                command('nft','-c','-f',str(out))
                text=out.read_text()
                require(text.count('policy drop;')==2 and 'flush ruleset' not in text and
                        all('set '+s+' ' in text for s in ['node','lan','provider','remote']),'Incompatible firewall policy')
            elif component!='coto':
                with out.open('rb') as f:head=f.read(20)
                require(head[:6]==b'\x7fELF\x02\x01' and head[18:20]==b'\xb7\0','Expected ARM64 executable')
            elif name.endswith('.py'):
                compile(out.read_bytes(),name,'exec')
    if component in DEBS:
        require(len(names)==2,'Both current and new Debian packages are required')
        command('dpkg','--compare-versions',row['version'],'gt',row['from'])
        command('dpkg','--no-act','--install',str(folder/(component+'-new.deb')))
    return names

def services(plan,state):
    units=set()
    active={state['profiles'][name].get('modem','direwolf') for name in state['enabled']}
    for component,names in plan.items():
        if component=='linbpq':units.add('linbpq')
        if component in active and component in ('direwolf','mercury','ardop'):units.add('coto-radio')
        if component=='xara' and active.intersection(('xara500','xarafm')):units.add('coto-radio')
        for name in names:
            if name in SERVICES:units.add(SERVICES[name])
            if name in ('station.py','network.py'):units.add('coto-network')
    if 'coto-profiles' in units:units.update(('coto-radio','linbpq'))
    return sorted(units)

def dashboard_check():
    import http.client, ssl
    context=ssl.create_default_context(cadata=(ROOT/'etc/coto-web/local-ca.der').read_bytes())
    conn=http.client.HTTPSConnection('127.0.0.1',timeout=5,context=context)
    try:
        conn.request('GET','/')
        require(conn.getresponse().status==401,'Private dashboard authentication check failed')
    finally:conn.close()

def activate(journal):
    if journal['firewall']:
        command('systemctl','reload','coto-guard')
    units=journal['units']
    if units:command('systemctl','restart',*units,timeout=150)
    if units:time.sleep(2)
    for unit in ('coto-web','coto-safari','coto-guard',*units):
        command('systemctl','is-active','--quiet',unit)
    guard_check()
    command('nginx','-t','-c',str(LIB/'nginx.conf'))
    command('nginx','-t','-c',str(LIB/'safari-nginx.conf'))
    dashboard_check()
    if 'network' in journal:
        require(network_state()==journal['network'],'Network or firewall scope changed')
    if 'coto-radio' in units or 'linbpq' in units:
        for _ in range(30):
            links=read(ROOT/'run/coto-radio/ports.json',{})
            if all(' / adapter running / ' in links.get(port,'') and ' / BPQ linked' in links[port]
                   for port in journal['ports']):break
            time.sleep(1)
        else:raise Rejected('Active radio failed to reconnect')
        for unit in units:command('systemctl','is-active','--quiet',unit)

def backup(folder,plan):
    prior=folder/'previous'
    prior.mkdir()
    for name in SETTINGS:
        path=ROOT/name
        if not path.exists():continue
        out=prior/name
        out.parent.mkdir(parents=True,exist_ok=True)
        if path.is_dir():shutil.copytree(path,out,symlinks=True)
        else:shutil.copy2(path,out,follow_symlinks=False)
    state=read(ROOT/'var/lib/coto-profiles/profiles.json')
    journal=dict(files={},debs=[],units=services(plan,state),ports=[],
                 firewall=bool({'firewall','nftables'}&plan.keys()),
                 installed=read(STORE/'installed',{}),reboot=read(STORE/'reboot'))
    if journal['firewall'] or 'wireguard-tools' in plan:journal['network']=network_state()
    for name in state['enabled']:
        journal['ports'].append(str(state['profiles'][name]['rf_port']))
    for k,names in plan.items():
        if k in DEBS:
            shutil.copyfile(folder/(k+'-old.deb'),prior/(k+'.deb'))
            journal['debs'].append(k)
            continue
        for name in names:
            target=destination(name)
            require(target.is_file() and not target.is_symlink(),'Managed file missing or changed')
            journal['files'][name]=target.stat().st_mode&0o777
            shutil.copyfile(target,prior/name)
    # Publish a complete backup before any live file can be changed.
    last=STORE/'backup'
    if last.exists():shutil.rmtree(last)
    prior.rename(last)
    if hasattr(os,'sync'):os.sync()
    put(STORE/'pending',journal)
    return journal

def dpkg(path):
    command('dpkg','--force-confold','--install',str(path),timeout=120)

def finish():
    (STORE/'pending').unlink()
    syncdir(STORE)

def rollback(boot=False):
    journal=read(STORE/'pending')
    if journal is None:return
    progress('Restoring previous software')
    previous=STORE/'backup'
    for name,mode in journal['files'].items():
        put(destination(name),(previous/name).read_bytes(),mode)
    for k in reversed(journal['debs']):dpkg(previous/(k+'.deb'))
    put(STORE/'installed',journal['installed'])
    put(STORE/'reboot',journal['reboot'])
    if not boot:
        # A concurrent lease change should not prevent recovery of the old policy.
        journal.pop('network',None)
        activate(journal)
    finish()
    progress('Interrupted or failed update rolled back',False)

def install(request):
    require(not (STORE/'pending').exists(),'Recovery required')
    require(not (STORE/'failed').exists(),'Check for updates again')
    data=catalog(read(STORE/'catalog')['envelope'])
    require(request['fingerprint']==data['fingerprint'],'Catalog changed. Check again.')
    selected=request['components']
    rows=inventory()
    offers=available(rows,data)
    require(selected and len(set(selected))==len(selected) and set(selected)<=offers.keys(),'Installed version changed. Check again.')
    idle()
    room(sum(offers[k]['size']+64*MIB for k in selected))
    with tempfile.TemporaryDirectory(dir=STORE) as tmp:
        folder=Path(tmp)
        plan={}
        for k in selected:
            progress('Downloading and verifying '+LABELS[k])
            plan[k]=stage(k,offers[k],folder)
        with maintenance():
            require(data['expires']>time.time(),'Catalog expired. Check again.')
            latest=inventory()
            require(all(offers[k]['from']==latest[k]['revision'] for k in selected),'Software changed during download')
            room(len(selected)*64*MIB)
            guard_check()
            dashboard_check()
            progress('Backing up settings and software')
            journal=backup(folder,plan)
            try:
                for k,names in plan.items():
                    progress('Installing '+LABELS[k])
                    if k in DEBS:dpkg(folder/(k+'-new.deb'))
                    else:
                        for name in names:
                            put(destination(name),(folder/(k+'-'+name)).read_bytes(),journal['files'][name])
                progress('Checking services and firewall')
                activate(journal)
                final=inventory()
                records=journal['installed'].copy()
                for k in plan:
                    rev=final[k]['revision']
                    require(rev and rev!=offers[k]['from'],'Software did not change')
                    if k in DEBS:require(rev==offers[k]['version'],'Package version mismatch')
                    else:records[k]=dict(version=offers[k]['version'],revision=rev)
                put(STORE/'installed',records)
                if any(offers[k]['reboot'] for k in plan):put(STORE/'reboot',boot_id())
                finish()
            except Exception:
                rollback()
                raise
    progress('Update complete. Health checks passed.',False)

def recover(boot=False):
    job=read(STORE/'job')
    if (STORE/'pending').exists():
        try:rollback(boot)
        except Exception:
            progress('Recovery incomplete. Backup retained. Retry recovery on reboot.',False)
            raise
    elif job or read(STORE/'status',{}).get('busy'):
        if job and job['action']=='check':put(STORE/'failed',True)
        progress('Interrupted. Check installed versions and retry.',False)
    (STORE/'job').unlink(missing_ok=True)

def check_failure(exc):
    if isinstance(exc,urllib.error.HTTPError):
        if exc.code in (404,410):
            return 'No signed catalog found at the configured COTO release address. Check with the publisher.'
        return f'Release server returned HTTP {exc.code}. Retry later.'
    if isinstance(exc,(urllib.error.URLError,TimeoutError,ConnectionError)):
        return 'Cannot reach the release server securely. Check internet access and the Pi clock.'
    if isinstance(exc,Rejected):return 'Catalog rejected. '+str(exc)
    if isinstance(exc,(ValueError,TypeError,KeyError)):return 'Invalid catalog format. Check with the publisher.'
    return 'Check failed. Check storage and release availability.'

def work():
    job=read(STORE/'job')
    if not job:return
    try:
        if job['action']=='check':check()
        else:install(job)
    except Exception as exc:
        if job['action']=='check':
            put(STORE/'failed',True)
            progress('Latest versions unknown. '+check_failure(exc),False)
        elif (STORE/'pending').exists():raise
        elif isinstance(exc,Deferred):progress('Deferred. '+str(exc)+'. Retry when idle.',False)
        elif not read(STORE/'status',{}).get('message','').endswith('rolled back'):
            progress(str(exc) if isinstance(exc,Rejected) else 'Update failed. Check installed versions and retry.',False)
    (STORE/'job').unlink(missing_ok=True)

def enqueue(job):
    require(isinstance(job,dict) and job.get('action') in ('check','install'),'Invalid request')
    if job['action']=='install':
        keys=job.get('components')
        require(isinstance(keys,list) and 0<len(keys)<=len(LABELS) and
                all(isinstance(k,str) and k in DEBS|FILES.keys() for k in keys)
                and isinstance(job.get('fingerprint'),str),'Invalid selection')
    require(not (STORE/'pending').exists() and not (STORE/'job').exists(),'Update or recovery in progress')
    require(command('systemctl','show','--property=ActiveState','--value','coto-update.service')
            in ('inactive','failed'),'Previous job still finishing. Retry shortly.')
    put(STORE/'job',job)
    progress('Queued')
    try:command('systemctl','start','--no-block','coto-update.service')
    except Exception:
        recover()
        raise
    return read(STORE/'status')

class Handler(http.server.BaseHTTPRequestHandler):
    def reply(self,code,result):
        body=json.dumps(result).encode()
        self.send_response(code)
        self.send_header('Content-Type','application/json')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self,*args):pass
    def do_GET(self):
        try:result=read(STORE/'status',{'busy':False}) if self.path=='/?status' else summary()
        except Exception:return self.reply(503,dict(message='Inventory unavailable'))
        self.reply(200,result)
    def do_POST(self):
        try:
            n=int(self.headers.get('Content-Length','0'))
            require(self.headers.get('X-COTO-Action')=='software' and self.headers.get_content_type()=='application/json'
                    and 0<n<=4096,'Invalid request')
            result=enqueue(json.loads(self.rfile.read(n)))
        except Rejected as e:return self.reply(409,dict(message=str(e)))
        except Exception:return self.reply(400,dict(message='Cannot queue request'))
        self.reply(202,result)

def serve():
    with socketserver.UnixStreamServer('',Handler,bind_and_activate=False) as server:
        server.socket.close()
        server.socket=socket.socket(fileno=3)
        while select.select([server.socket],[],[],5)[0]:server.handle_request()

if __name__=='__main__':
    {'serve':serve,'work':work,'recover':recover,'boot':lambda:recover(True)}[sys.argv[1]]()
