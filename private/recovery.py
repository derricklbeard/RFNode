"""Restore explicitly selected COTO settings from a trusted laptop backup on a fresh node."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import station,network
import os,io,sys,tarfile,base64,subprocess,json,tempfile,shutil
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
def upgrade_ports(state):
    # Only pre-fixed-layout backups used stable IDs and a separate display order.
    st=state.get('station',{})
    if 'port_order' not in st and 'extra_ports' in st:return
    order=st.pop('port_order',[1,2,3,4,5,6])
    numbers={5:1,2:2,3:3,6:4,4:5,1:6}
    previous=st.copy()
    for key in ('port_name_','port_format_'):
        for old,new in numbers.items():
            if key+str(old) in previous:st[key+str(new)]=previous[key+str(old)]
    for p in state['profiles'].values():
        anchor=p.pop('port_id',None)
        if anchor is None and 'rf_port' in p:anchor=order[p['rf_port']-1]
        if anchor is not None:p['rf_port']=numbers.get(anchor,anchor)
    state['assigned']={str(state['profiles'][k]['rf_port']):k for k in state.get('assigned',{}).values()}

def read(raw):
    with tarfile.open(fileobj=io.BytesIO(raw),mode='r:gz') as t:
        data={f.name:t.extractfile(f).read() for f in t if f.isfile() and f.name in FILES}
    if FILES-data.keys()-OPTIONAL:raise ValueError('Incomplete backup')
    if USAGE in data:
        import meter
        meter.validated(json.loads(data[USAGE]))
    if HISTORY in data:
        history=json.loads(data[HISTORY])
        if not isinstance(history.get('days'),dict) or not isinstance(history.get('recent'),dict) or not isinstance(history.get('since'),int):
            raise ValueError('Invalid usage history')
    profiles=json.loads(data[RADIO])
    if 'Network only' not in profiles['profiles']:raise ValueError('Missing safe profile')
    upgrade_ports(profiles)
    station.migrate(profiles)
    profiles['enabled']=[]
    profiles['active']='Network only'
    profiles.pop('pins',None)
    data[BPQ]=station.render(data[BPQ],station.settings(profiles))
    data[RADIO]=(json.dumps(profiles,indent=2)+'\n').encode()
    if not data[WEB+'users'].startswith(b'coto:$6$'):raise ValueError('Unsupported login format')
    return data

APPS={'var/lib/linbpq/'+n for n in ('linmail.cfg','chatconfig.cfg','UIUtil.cfg')}
def rebuild_apps(data,root):
    settings=station.settings(json.loads(data[RADIO]))
    for name in APPS:
        p=root/name
        if p.name=='UIUtil.cfg':
            data[name]=station.render_ui(p.read_bytes() if p.exists() else None,settings)
        else:
            data[name]=network.applications(p.name,station.render_app(p.name,p.read_bytes(),settings['station']),settings['network'],{})

def apply(data,root):
    for name in sorted(FILES|APPS):
        path=root/name
        if name not in data:
            path.unlink(missing_ok=True)
            continue
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
            f.write(data[name])
            if name in (USAGE,HISTORY):
                ref=path.parent.stat()
                os.fchown(f.fileno(),ref.st_uid,ref.st_gid)
                os.fchmod(f.fileno(),0o640 if name==USAGE else 0o600)
            if name==WEB+'users' or name in (BPQ,RADIO) or name in APPS:
                ref=(root/BPQ if name in APPS else path).stat()
                os.fchown(f.fileno(),ref.st_uid,ref.st_gid)
                os.fchmod(f.fileno(),0o640)
            os.fsync(f.fileno())
        os.replace(f.name,path)
    der=root/WEB/'local-ca.der'
    dest=root/'usr/local/lib/coto/COTO-local.cer'
    shutil.copyfile(der,dest)
    dest.chmod(0o644)
    for name,content in data.items():
        if (root/name).read_bytes()!=content:raise IOError('Restore verification failed')

def run(*args):subprocess.run(args,check=True)
if __name__=='__main__':
    data=read(base64.b64decode(sys.stdin.buffer.read()))
    if sys.argv[1:]==['check']:
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name in FILES|{'usr/local/lib/coto/COTO-local.cer'}:
                (root/name).parent.mkdir(parents=True,exist_ok=True)
                (root/name).touch()
            for name in APPS:
                if (Path('/')/name).exists():shutil.copyfile(Path('/')/name,root/name)
            rebuild_apps(data,root)
            apply(data,root)
            print('Isolated recovery test passed.')
        sys.exit()
    if sys.argv[1:]!=['restore'] or not Path('/var/lib/coto-done').exists():sys.exit('Complete setup first.')
    if Path('/etc/wireguard/wg44.conf').exists():sys.exit('Restore only on a fresh installation.')
    run('systemctl','is-active','--quiet','coto-guard')
    jobs=['coto-usage.socket','coto-usage.service','coto-meter','coto-network','coto-radio','coto-profiles','coto-telnet.socket','coto-telnet.service','coto-password.socket','coto-password.service','linbpq','coto-safari','coto-web','wg-quick@wg0']
    run('systemctl','stop',*jobs)
    backup=Path(tempfile.mkdtemp(prefix='before-restore-',dir='/var/backups'))
    print('Rollback directory:',backup)
    for name in FILES|APPS:
        path=Path('/')/name
        if path.exists():
            (backup/name).parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(path,backup/name)
    try:
        rebuild_apps(data,Path('/'))
        apply(data,Path('/'))
        for cfg in ('nginx.conf','safari-nginx.conf'):run('nginx','-t','-c','/usr/local/lib/coto/'+cfg)
    except Exception:
        apply({n:(backup/n).read_bytes() for n in FILES|APPS if (backup/n).exists()},Path('/'))
        raise
    finally:
        run('systemctl','start',*[s for s in jobs if not s.endswith('.service')])
    if WG+'wg44.conf' in data:run('systemctl','enable','--now','wg-quick@wg44')
    print('Restored. Radio is Network only. Review before activating a profile.')
