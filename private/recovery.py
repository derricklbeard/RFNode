"""Restore explicitly selected COTO settings from a trusted laptop backup on a fresh node."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import station,network,provision
import argparse,base64,datetime,hmac,io,json,os,re,shutil,subprocess,tarfile,tempfile
import login,meter,radios,telnet_users,safari
WEB='etc/coto-web/'
SAF='etc/coto-safari/'
WG='etc/wireguard/'
RADIO='var/lib/coto-profiles/profiles.json'
BPQ='var/lib/linbpq/bpq32.cfg'
FILES={WEB+n for n in ['password','users','cert.pem','key.pem','local-ca.der']}
FILES.update(SAF+n for n in ['allowed.map','devices.json','client/ca.key','client/ca.pem','server/ca.key','server/ca.pem','server/leaf.pem','server/leaf.key'])
FILES.update([WG+'wg0.conf',WG+'wg44.conf',WG+'coto-phone.conf',RADIO,BPQ])
OPTIONAL={WEB+'password',SAF+'devices.json',WG+'wg44.conf',WG+'coto-phone.conf'}
USAGE='var/lib/coto-usage/settings.json'
HISTORY='var/lib/coto-meter/history.json'
FILES.update((USAGE,HISTORY))
OPTIONAL.update((USAGE,HISTORY))
CREDENTIALS={WEB+'users',WEB+'password'}
APPS={'var/lib/linbpq/'+n for n in ('linmail.cfg','chatconfig.cfg','UIUtil.cfg')}
LIB='usr/local/lib/coto/'
PUBLIC_CA=LIB+'COTO-local.cer'
CONFIGS=('nginx.conf','safari-nginx.conf')

def upgrade_ports(state):
    # Only pre-fixed-layout backups used stable IDs and a separate display order.
    st=state.get('station',{})
    if 'port_order' not in st and 'extra_ports' in st:return
    order=st.pop('port_order',[1,2,3,4,5,6])
    if not isinstance(order,list) or any(type(n)!=int for n in order) or sorted(order)!=list(range(1,7)):
        raise ValueError('Invalid legacy port order')
    numbers={5:1,2:2,3:3,6:4,4:5,1:6}
    previous=st.copy()
    for key in ('port_name_','port_format_'):
        for old,new in numbers.items():
            if key+str(old) in previous:st[key+str(new)]=previous[key+str(old)]
    for p in state['profiles'].values():
        anchor=p.pop('port_id',None)
        if anchor is None and 'rf_port' in p:
            if type(p['rf_port'])!=int or not 1<=p['rf_port']<=len(order):
                raise ValueError('Invalid legacy port')
            anchor=order[p['rf_port']-1]
        if anchor is not None:p['rf_port']=numbers.get(anchor,anchor)
    state['assigned']={str(state['profiles'][k]['rf_port']):k for k in state.get('assigned',{}).values()}

def require(ok, message):
    if not ok:
        raise ValueError(message)

def document(raw):
    def unique(pairs):
        obj=dict(pairs)
        require(len(obj)==len(pairs),'Duplicate JSON key')
        return obj
    def invalid(_):
        raise ValueError('Invalid JSON number')
    obj=json.loads(raw,object_pairs_hook=unique,parse_constant=invalid)
    require(isinstance(obj,dict),'Expected a JSON object')
    return obj

def validate_history(history):
    def counter(n):
        return type(n)==int and 0<=n<2**64
    require(counter(history['since']),'Invalid usage start')
    for group,limit in [('days',65),('recent',289)]:
        records=history[group]
        require(isinstance(records,dict) and len(records)<=limit,'Invalid usage history')
        for key,row in records.items():
            if group=='days':
                require(datetime.date.fromisoformat(key).isoformat()==key,'Invalid usage day')
                apps=row['apps']
                require(isinstance(apps,dict) and all(re.fullmatch(r'[\w.-]{1,128}',name)
                        and counter(n) for name,n in apps.items()),'Invalid application usage')
            else:
                require(re.fullmatch('[0-9]{1,12}',key) and str(int(key))==key
                        and int(key)%meter.BUCKET==0,'Invalid usage bucket')
            require(counter(row['all']) and counter(row['cell']) and row['cell']<=row['all'],
                    'Invalid usage counters')

def validate_login(data):
    match=re.fullmatch(rb'coto:\$6\$([./0-9A-Za-z]{1,16})\$[./0-9A-Za-z]{86}\n?',data[WEB+'users'])
    require(match,'Invalid dashboard login')
    if WEB+'password' in data:
        starter=data[WEB+'password'].decode('ascii').removesuffix('\n')
        require(login.valid(starter),'Invalid starter password')
        hashed=login.digest(starter,match[1].decode('ascii'))
        require(hmac.compare_digest(b'coto:'+hashed.encode(),match[0].rstrip(b'\n')),
                'Starter password does not match login')

def validate_devices(data):
    entries=data[SAF+'allowed.map'].decode('ascii').splitlines()
    require(all(re.fullmatch('[0-9A-F]{2,40} 1;',line) for line in entries)
            and len(set(entries))==len(entries),'Invalid enrollment map')
    if SAF+'devices.json' in data:
        devices=document(data[SAF+'devices.json'])
        require(sorted(entries)==sorted(safari.device_map(devices).decode('ascii').splitlines()),
                'Device registry and enrollment map disagree')

def validate_profiles(state):
    profiles=state['profiles']
    require(isinstance(profiles,dict) and profiles['Network only']['mode']=='off'
            and state['active'] in profiles,'Invalid safe or active profile')
    require(isinstance(state['station'],dict) and isinstance(state.get('assigned',{}),dict)
            and isinstance(state.get('services',{}),dict)
            and isinstance(state.get('network',{}).get('peers',[]),list),'Invalid station state')
    retired=state.get('retired_profile_names',[])
    require(isinstance(retired,list) and all(isinstance(n,str) for n in retired),'Invalid retired profiles')
    upgrade_ports(state)
    for name,p in profiles.items():
        require(p['name']==name==name.strip() and (p['mode']=='off')==(name=='Network only')
                and all(type(p.get(k,False)) is bool for k in ('setup','rx_only')),'Invalid radio profile')
        if p['mode']=='audio' and 'band' not in p and p.get('baud') in (300,1200):
            p['band']='HF' if p['baud']==300 else 'VHF'
        # Unconfigured presets deliberately lack hardware. Validate a copy only.
        candidate=p.copy()
        if p.get('setup'):
            require(p['mode']=='audio','Invalid setup profile')
            if candidate.get('audio','')=='':candidate['audio']='Unconfigured'
            if candidate.get('serial','')=='':candidate['serial']='/dev/serial/by-id/unconfigured'
        validated=radios.clean(candidate)
        if p['mode']=='tcp':
            require(p['host']==validated['host'] and type(p['port'])==int,'Invalid network KISS endpoint')
        if p['mode']=='serial':
            require(type(p['rate'])==int,'Invalid serial KISS rate')
        if p['mode']=='audio' and not station.is_arq(p):
            require(type(p['baud'])==int and p['baud'] in (300,1200,9600)
                    and (p['baud']==300)==(p.get('band')=='HF'),'Invalid packet speed')
    for port,name in state.get('assigned',{}).items():
        require(name in profiles and profiles[name]['mode']!='off'
                and str(station.rf_port(profiles[name]))==port,'Invalid assigned port')
    station.migrate(state)
    radios.validated_masks(state)
    state.update(enabled=[],active='Network only')
    state.pop('pins',None)

def validate_accounts(raw):
    lines,accounts,_=telnet_users.read_accounts(raw)
    for i,line in enumerate(lines):
        if re.match(r'^\s*USER\s*=',line,re.I):
            require(i in accounts.values(),'Misplaced Telnet account')
            require(telnet_users.PASSWORD.fullmatch(line.split(';')[0].split(',')[1]),
                    'Invalid Telnet password')

def read(raw,keep_password=False):
    selected=FILES-CREDENTIALS if keep_password else FILES
    data={}
    with tarfile.open(fileobj=io.BytesIO(raw),mode='r:gz') as archive:
        for entry in archive:
            if entry.name not in selected:continue
            require(entry.isfile() and entry.name not in data,'Duplicate or invalid backup entry')
            data[entry.name]=archive.extractfile(entry).read()
    require(not (selected-data.keys()-OPTIONAL),'Incomplete backup')
    if not keep_password:validate_login(data)
    validate_devices(data)
    if USAGE in data:meter.validated(document(data[USAGE]))
    if HISTORY in data:
        history=document(data[HISTORY])
        validate_history(history)
        # Kernel counters belong to the source boot, never to the restored node.
        if 'cursor' in history:
            history.pop('cursor')
            data[HISTORY]=json.dumps(history,allow_nan=False).encode()
    state=document(data[RADIO])
    validate_profiles(state)
    validate_accounts(data[BPQ])
    data[BPQ]=station.render(data[BPQ],station.settings(state))
    validate_accounts(data[BPQ])
    data[RADIO]=(json.dumps(state,indent=2,allow_nan=False)+'\n').encode()
    data[PUBLIC_CA]=data[WEB+'local-ca.der']
    return data


def validate_tunnels(data,lib):
    # Compare with the installed provisioning templates. Never execute archive hooks.
    def lines(text):
        return [line.strip() for line in text.splitlines() if line.strip()]
    addr='127.0.0.1'
    if WG+'wg44.conf' in data:
        addr=provision.validated(data[WG+'wg44.conf'],lib)['addr']
    templates={'wg0.conf':'vpn.sh','coto-phone.conf':'vpn.sh'}
    keys={}
    for name,script in templates.items():
        if WG+name not in data:continue
        source=(lib/script).read_text()
        template=source.split(name+' <<EOF\n',1)[1].split('\nEOF',1)[0]
        actual=data[WG+name].decode('ascii')
        expected=lines(template.replace("127.0.0.1:51820",addr+":51820"))
        supplied=lines(actual)
        require(len(supplied)==len(expected),'Invalid '+name)
        keys[name]={}
        for row,pattern in zip(supplied,expected):
            field,_,value=row.partition(' = ')
            if pattern.startswith(('PrivateKey = $','PublicKey = $')):
                key=base64.b64decode(value,validate=True)
                require(field==pattern.split()[0] and len(key)==32 and key!=bytes(32)
                        and base64.b64encode(key).decode()==value,'Invalid key in '+name)
                keys[name][field]=value
            else:
                require(row==pattern,'Unexpected setting in '+name)
    if 'coto-phone.conf' in keys:
        for local,remote in [('wg0.conf','coto-phone.conf'),('coto-phone.conf','wg0.conf')]:
            pub=subprocess.check_output(['wg','pubkey'],input=(keys[local]['PrivateKey']+'\n').encode(),timeout=5)
            require(pub.strip()==keys[remote]['PublicKey'].encode(),'Inconsistent VPN peer keys')

def rebuild_apps(data,root):
    settings=station.settings(json.loads(data[RADIO]))
    for name in APPS:
        p=root/name
        if p.name=='UIUtil.cfg':
            data[name]=station.render_ui(p.read_bytes() if p.exists() else None,settings)
        else:
            raw=station.render_app(p.name,p.read_bytes(),settings['station'])
            data[name]=network.applications(p.name,raw,settings['network'],{})

def run(*args):
    subprocess.run(args,check=True)

def validate_tls(stage,addr):
    def openssl(*args):
        return subprocess.check_output(['openssl',*map(str,args)],stdin=subprocess.DEVNULL,timeout=10)
    local=stage/WEB
    server=stage/SAF/'server'
    client=stage/SAF/'client'
    ca=stage/'local.pem'
    openssl('x509','-inform','DER','-in',local/'local-ca.der','-out',ca)
    for directory,stem in [(server,'ca'),(client,'ca'),(server,'leaf')]:
        key=openssl('pkey','-in',directory/(stem+'.key'),'-pubout')
        cert=openssl('x509','-in',directory/(stem+'.pem'),'-noout','-pubkey')
        require(key==cert,'Mismatched browser certificate and key')
    require(openssl('pkey','-in',local/'key.pem','-pubout')==
            openssl('x509','-in',local/'cert.pem','-noout','-pubkey'),'Mismatched dashboard key')
    san=openssl('x509','-in',local/'cert.pem','-noout','-ext','subjectAltName')
    match=re.search(rb'DNS:([a-zA-Z0-9-]+)\.local(?:,|\s|$)',san)
    require(match,'Missing local dashboard name')
    openssl('verify','-CAfile',ca,'-verify_hostname',provision.hostname(match[1].decode())+'.local',local/'cert.pem')
    openssl('verify','-CAfile',server/'ca.pem','-verify_ip',addr,server/'leaf.pem')
    openssl('verify','-CAfile',client/'ca.pem',client/'ca.pem')

def preflight(raw,root,keep_password=False):
    data=read(raw,keep_password)
    lib=root/LIB
    # Match release reconciliation. Only approved Telnet USER lines are local.
    expected=station.render((lib/'bpq32.cfg').read_bytes(),station.settings(document(data[RADIO])))
    managed=[line for line in data[BPQ].splitlines() if not re.match(rb'(?i)^\s*USER\s*=',line)]
    require(managed==expected.splitlines(),'Unexpected LinBPQ configuration')
    validate_tunnels(data,lib)
    addr=provision.validated(data[WG+'wg44.conf'],lib)['addr'] if WG+'wg44.conf' in data else '127.0.0.1'
    if addr!='127.0.0.1':
        data['etc/coto-address']=(addr+'\n').encode()
    data[SAF+'public.inc']=provision.public_include(addr)
    rebuild_apps(data,root)
    with tempfile.TemporaryDirectory() as tmp:
        stage=Path(tmp)
        for name in data:
            dest=stage/name
            dest.parent.mkdir(parents=True,exist_ok=True)
            dest.touch()
        apply(data,stage,data.keys())
        validate_tls(stage,addr)
        for item,body in zip(('local.inc','redirect.inc'),provision.includes('restore','192.0.2.17')):
            (stage/WEB/item).write_bytes(body)
        for cfg in CONFIGS:
            text=(lib/cfg).read_text(encoding='utf8')
            for folder in (WEB,SAF):
                text=text.replace('/'+folder,(stage/folder).as_posix()+'/')
            text=text.replace('pid /run/','pid '+stage.as_posix()+'/')
            (stage/cfg).write_text(text,encoding='utf8')
            run('nginx','-t','-p',str(stage)+'/', '-c',str(stage/cfg))
    return data

def apply(data,root,targets):
    for name in sorted(targets):
        path=root/name
        if name not in data:
            path.unlink(missing_ok=True)
            continue
        f=tempfile.NamedTemporaryFile(dir=path.parent,delete=False)
        temp=Path(f.name)
        try:
            with f:
                f.write(data[name])
                if name in (USAGE,HISTORY):
                    ref=path.parent.stat()
                    os.fchown(f.fileno(),ref.st_uid,ref.st_gid)
                    os.fchmod(f.fileno(),0o640 if name==USAGE else 0o600)
                elif name==WEB+'users' or name in (BPQ,RADIO) or name in APPS:
                    ref=(root/BPQ if name in APPS else path).stat()
                    os.fchown(f.fileno(),ref.st_uid,ref.st_gid)
                    os.fchmod(f.fileno(),0o640)
                elif name in (PUBLIC_CA,'etc/coto-address'):
                    os.fchmod(f.fileno(),0o644)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp,path)
        finally:
            temp.unlink(missing_ok=True)
    for name in targets:
        path=root/name
        if (path.read_bytes() if path.exists() else None)!=data.get(name):
            raise IOError('Restore verification failed')

JOBS=['coto-usage.socket','coto-usage.service','coto-meter','coto-network','coto-radio',
      'coto-profiles','coto-telnet.socket','coto-telnet.service','coto-password.socket',
      'coto-password.service','linbpq','coto-safari','coto-web','wg-quick@wg0']

def active_jobs():
    # Query once before touching any unit. A socket starts its own helper
    # on demand, so never launch a connection handler without its socket.
    units=[unit if '.' in unit else unit+'.service' for unit in JOBS]
    raw=subprocess.check_output(['systemctl','show','--property=Id,LoadState,ActiveState',*units],
                                text=True,timeout=15)
    states={}
    for block in raw.strip().split('\n\n'):
        fields=dict(line.split('=',1) for line in block.splitlines())
        require(fields.get('LoadState')=='loaded','Recovery unit unavailable')
        states[fields['Id']]=fields['ActiveState']
    require(set(states)==set(units),'Incomplete recovery unit snapshot')
    return [job for job,unit in zip(JOBS,units) if not job.endswith('.service')
            and states[unit] in ('active','activating','reloading')]

def recover(raw,root,action,keep_password=False):
    require(action in ('check','restore'),'Unknown recovery operation')
    targets=FILES|APPS|{PUBLIC_CA,'etc/coto-address',SAF+'public.inc'}
    if keep_password:targets-=CREDENTIALS
    if action=='restore':
        require((root/'var/lib/coto-done').exists(),'Complete setup first.')
        require(not (root/WG/'wg44.conf').exists(),'Restore only on a fresh installation.')
    data=preflight(raw,root,keep_password)
    # A personalized installation owns its local CA and trusted LAN identity.
    if (root/WEB/'issuer.key').exists():
        for item in [PUBLIC_CA,WEB+'cert.pem',WEB+'key.pem',WEB+'local-ca.der']:
            targets.discard(item)
            data.pop(item,None)
    if action=='check':
        print('Isolated recovery test passed.')
        return
    run('systemctl','is-active','--quiet','coto-guard')
    prior=active_jobs()
    try:
        run('systemctl','stop',*JOBS)
        backup=Path(tempfile.mkdtemp(prefix='before-restore-',dir=root/'var/backups'))
        print('Rollback directory:',backup)
        for name in targets:
            path=root/name
            if path.exists():
                (backup/name).parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(path,backup/name)
        # LinBPQ can flush its application files on shutdown. Preserve its final values.
        rebuild_apps(data,root)
        starting=False
        enabling=False
        try:
            apply(data,root,targets)
            run("systemctl","reload","coto-guard")
            for cfg in CONFIGS:run('nginx','-t','-c',str(root/LIB/cfg))
            starting=True
            run('systemctl','start',*[s for s in JOBS if not s.endswith('.service')])
            if WG+'wg44.conf' in data:
                enabling=True
                run('systemctl','enable','--now','wg-quick@wg44')
        except BaseException as error:
            try:
                if enabling:run('systemctl','disable','--now','wg-quick@wg44')
                if starting:run('systemctl','stop',*JOBS)
                apply({n:(backup/n).read_bytes() for n in targets if (backup/n).exists()},root,targets)
                run("systemctl","reload","coto-guard")
            except Exception as rollback:
                error.add_note(f'Rollback failed. Backup at {backup}: {rollback}')
            raise
    except BaseException as error:
        try:
            if prior:run('systemctl','start',*prior)
        except Exception as cleanup:
            error.add_note('Service recovery also failed: '+str(cleanup))
        raise
    print('Restored. Radio is Network only. Review before activating a profile.')

def main(argv=None,root=Path('/')):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['check','restore'])
    parser.add_argument('--keep-dashboard-password',action='store_true',
                        help='Leave the installed dashboard login and starter password untouched.')
    args=parser.parse_args(argv)
    raw=base64.b64decode(b''.join(sys.stdin.buffer.read().split()),validate=True)
    recover(raw,root,args.action,args.keep_dashboard_password)

if __name__=='__main__':
    try:main()
    except (ValueError,KeyError,TypeError,AttributeError,IndexError,OverflowError,EOFError,tarfile.TarError):
        sys.exit('Invalid or incompatible recovery data. Check the backup and installation.')
