"""Validated installation identity and provider configuration. No shell input."""
import base64, ipaddress as ip, re, secrets, json, os, subprocess, tempfile, time
from pathlib import Path

LIB=Path(__file__).resolve().parent
WEB=Path('/etc/coto-web')
WG=Path('/etc/wireguard')
CONF=WG/'wg44.conf'
PUBLIC=Path('/etc/coto-address')
STATE=Path('/var/lib/coto-profiles/profiles.json')
HOST=Path('/etc/hostname')
PHONE=WG/'coto-phone.conf'
ADMIN=Path('/etc/coto-remote-admin')

def hostname(value):
    if not isinstance(value,str) or not re.fullmatch('[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?',value) or value.lower() in ('localhost','localhost6','local') or value.isdigit():
        raise ValueError('Choose one hostname without dots or spaces.')
    return value.lower()

def generated():
    return 'coto-'+secrets.token_hex(4)

def address(value):
    a=ip.IPv4Address(value)
    if not (a in ip.ip_network('44.0.0.0/9') or a in ip.ip_network('44.128.0.0/10')) or a in (ip.IPv4Address('44.0.0.0'),ip.IPv4Address('44.191.255.255')):
        raise ValueError('Use the assigned 44Net IPv4 address.')
    return str(a)

def key(value):
    raw=base64.b64decode(value,validate=True)
    if len(raw)!=32 or raw==bytes(32) or base64.b64encode(raw).decode()!=value:
        raise ValueError('Invalid WireGuard key.')
    return value

def parse(text,assigned=''):
    if not isinstance(text,str) or not 1<=len(text)<=8192 or not text.isascii():raise ValueError()
    fields={'Interface':{'PrivateKey','Address','MTU','DNS'},'Peer':{'PublicKey','Endpoint','PersistentKeepalive','AllowedIPs'}}
    values={}
    sections=[]
    for line in text.splitlines():
        line=line.strip()
        if not line or line.startswith('#'):continue
        if line in ('[Interface]','[Peer]'):
            sections.append(line[1:-1])
            continue
        name,sep,value=line.partition('=')
        name=name.strip()
        if not sections or not sep or name not in fields[sections[-1]] or name in values:raise ValueError()
        values[name]=value.strip()
    if sections!=['Interface','Peer']:raise ValueError()
    if not {'Address','PrivateKey','PublicKey','Endpoint','AllowedIPs'}<=values.keys():raise ValueError()
    hosts=[ip.ip_interface(s.strip()) for s in values['Address'].split(',')]
    if any(a.version==6 and not a.ip.is_link_local for a in hosts):raise ValueError()
    a,=[a for a in hosts if a.version==4]
    if a.network.prefixlen<31 and a.ip in (a.network.network_address,a.network.broadcast_address):raise ValueError()
    addr=address(str(a.ip))
    if assigned and addr!=address(assigned):raise ValueError()
    if 'DNS' in values:
        for dns in values['DNS'].split(','):ip.ip_address(dns.strip())
    if [v.strip() for v in values['AllowedIPs'].split(',')] not in (['0.0.0.0/0'],['0.0.0.0/0','::/0']):raise ValueError()
    remote,port=values['Endpoint'].split(':')
    server=ip.IPv4Address(remote)
    if not server.is_global or server.is_multicast or remote==addr or not port.isdecimal() or not 1<=int(port)<=65535:raise ValueError()
    mtu=int(values.get('MTU','1380'))
    keep=int(values.get('PersistentKeepalive','20'))
    if not 1280<=mtu<=1500 or not 1<=keep<=120:raise ValueError()
    return dict(addr=addr,key=key(values['PrivateKey']),peer=key(values['PublicKey']),
                endpoint=f'{server}:{int(port)}',mtu=str(mtu),keep=str(keep))

def render(values,lib=LIB):
    text=(lib/'activate44.sh').read_text().split('wg44.conf <<EOF\n')[1].split('\nEOF')[0]
    for name,value in values.items():text=text.replace('$'+name,value)
    return (text+'\n').encode()

def validated(raw,lib=LIB):
    # Hooks are always regenerated. Reject any difference, including extra lines.
    text=raw.decode('ascii')
    source='\n'.join(s for s in text.splitlines() if not s.startswith(('Table = ','FwMark = ','PostUp = ','PreDown = ')))
    v=parse(source)
    if raw!=render(v,lib):raise ValueError('Unrecognized 44Net configuration.')
    return v

def run(*args,timeout=15,stdin=None):
    return subprocess.run(args,input=stdin,check=True,capture_output=True,text=True,timeout=timeout).stdout.strip()

def atomic(path,body,mode=0o600):
    if body is None:
        path.unlink(missing_ok=True)
        return
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        f.write(body)
        os.fchmod(f.fileno(),mode)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name,path)

def public():
    try:return address(PUBLIC.read_text().strip())
    except (OSError,ValueError):return ''

def lan():
    trust=Path('/etc/coto-trusted-wifi')
    if not trust.exists() or not trust.read_text().strip() or run('nmcli','-g','GENERAL.CON-UUID','device','show','wlan0',timeout=4)!=trust.read_text().strip():
        raise ValueError('Join this network through setup first.')
    lines=json.loads(run('ip','-j','-4','addr','show','dev','wlan0','scope','global'))
    for dev in lines:
        for info in dev['addr_info']:
            a=ip.IPv4Interface(f"{info['local']}/{info['prefixlen']}")
            if str(a.ip)=='192.168.50.1' or a.network.overlaps(ip.ip_network('10.77.0.0/24')):continue
            if any(a.network.subnet_of(ip.ip_network(r)) for r in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')):
                return a
    raise ValueError('No private Wi-Fi address.')

def rules(local,addr,admin):
    text=(LIB/'guard.nft').read_text()
    if local:
        text+=f'\nadd element inet coto lan {{ {local.network} }}\nadd element inet coto node {{ {local.ip} }}\n'
    if addr:
        text+=f'\nadd element inet coto provider {{ {address(addr)} }}\n'
        if admin:text+=f'add element inet coto remote {{ {address(addr)} }}\n'
    return text

def guard():
    # The early boot firewall precedes NetworkManager and must not wait for D-Bus.
    try:local=lan() if Path('/run/NetworkManager').exists() else None
    except (OSError,ValueError,subprocess.SubprocessError):local=None
    run('nft','-f','-',stdin=rules(local,public(),ADMIN.exists()))

def health(addr):
    result=dict(handshake=False,address=False,routing=False,external='Not tested',age=None)
    if not addr:return result
    try:
        lines=run('wg','show','wg44','latest-handshakes').splitlines()
        stamp=max((int(s.split()[-1]) for s in lines),default=0)
        age=int(time.time())-stamp
        if stamp>0 and age>=0:
            result.update(age=age,handshake=age<180)
        result['address']=addr+'/32' in run('ip','-4','-o','addr','show','dev','wg44').split()
        route=run('ip','-4','route','get','192.0.2.1','from',addr)
        result['routing']='dev wg44' in route and 'table 44077' in route
    except (OSError,ValueError,IndexError,subprocess.SubprocessError):pass
    return result

import sys, socket, socketserver, select, contextlib
from http.server import BaseHTTPRequestHandler
SAF=Path('/etc/coto-safari')
UNIT='wg-quick@wg44'
REV=Path('/etc/coto-revision')

def current():
    return hostname(HOST.read_text().strip())

def includes(name,local):
    def allowed(items):
        pattern='|'.join(re.escape(item).replace(r'\-','-') for item in items)
        return ('if ($host !~ "^('+pattern+')$") { return 403; }\n').encode()
    return allowed([name+'.local',local,'10.77.0.1','127.0.0.1']),allowed([name+'.local',local])

def write_hosts(name):
    path=Path('/etc/hosts')
    text=path.read_text()
    row='127.0.1.1\t'+hostname(name)
    if re.search(r'(?m)^127\.0\.1\.1\s',text):
        text=re.sub(r'(?m)^127\.0\.1\.1[ \t].*$',lambda _:row,text)
    else:text+='\n'+row+'\n'
    run('hostnamectl','set-hostname',name)
    atomic(path,text.encode(),0o644)
    run('systemctl','restart','avahi-daemon')

def conflict(name):
    if name==current():return False
    try:run('avahi-resolve-host-name','-4',hostname(name)+'.local')
    except subprocess.CalledProcessError as e:
        if 'timeout' in (e.stderr or '').lower():return False
        raise
    return True

def snapshot(paths):
    return {p:p.read_bytes() if p.exists() else None for p in paths}

def restore(files):
    for path,data in files.items():
        atomic(path,data,0o644 if path in (PUBLIC,LIB/'COTO-local.cer') else 0o600)

def reload_web(remote=False):
    name='safari-nginx.conf' if remote else 'nginx.conf'
    run('nginx','-t','-c',str(LIB/name))
    run('systemctl','kill','--kill-whom=main','-s','HUP','coto-safari' if remote else 'coto-web')

def local_config(name,setup=False):
    name=hostname(name)
    old=current()
    local=lan()
    if not setup and conflict(name):raise ValueError('Name already in use. Choose another.')
    config=includes(name,str(local.ip))
    files=snapshot([WEB/f for f in ('cert.pem','key.pem','local.inc','redirect.inc')])
    try:
        run('sh',str(LIB/'local-cert.sh'),name,str(local.ip))
        for dest,content in zip(('local.inc','redirect.inc'),config):atomic(WEB/dest,content)
        if name!=old:
            write_hosts(name)
            if run('avahi-resolve-host-name','-4',name+'.local').split()[-1]!=str(local.ip):
                raise ValueError('mDNS did not confirm the new address.')
        guard()
        if not setup:reload_web()
    except Exception:
        restore(files)
        if current()!=old:write_hosts(old)
        if not setup:reload_web()
        raise

def public_include(addr):
    return ('if ($host != '+(addr or '127.0.0.1')+') { return 403; }\n').encode()

def update_remote(addr,admin):
    import safari
    if addr:atomic(PUBLIC,(addr+'\n').encode(),0o644)
    else:atomic(PUBLIC,None)
    atomic(ADMIN,b'enabled\n' if admin and addr else None)
    atomic(SAF/'public.inc',public_include(addr))
    if PHONE.exists():
        body=re.sub(r'(?m)^Endpoint = .*$', 'Endpoint = '+(addr or '127.0.0.1')+':51820',PHONE.read_text())
        atomic(PHONE,body.encode())
    with tempfile.TemporaryDirectory(dir=SAF) as tmp:
        folder=Path(tmp)
        safari.issue(SAF/'server',addr or '127.0.0.1','serverAuth',folder)
        for n in ('leaf.key','leaf.pem'):atomic(SAF/'server'/n,(folder/n).read_bytes())

class FieldError(ValueError):
    # Only fixed messages from this type may reach the browser.
    pass

def check_peer(config):
    own=run('wg','pubkey',stdin=config['key']+'\n')
    if own==config['peer']:raise FieldError('Use the server public key, not your own.')
    state=json.loads(STATE.read_bytes())
    if any(p['ip']==config['addr'] for p in state['network']['peers']):
        raise FieldError('The assigned address conflicts with an AXUDP peer.')

def apply(config,admin=False):
    addr=config['addr'] if config else ''
    if config:check_peer(config)
    run('systemctl','is-active','--quiet','coto-guard')
    previous=snapshot([CONF,PUBLIC,PHONE,ADMIN,SAF/'public.inc',SAF/'server/leaf.key',SAF/'server/leaf.pem'])
    if previous[CONF] and config:validated(previous[CONF])
    if not previous[CONF] and Path('/sys/class/net/wg44').exists():
        raise ValueError('An unmanaged interface is already active.')
    try:
        if previous[CONF]:run('systemctl','disable','--now',UNIT)
        atomic(CONF,render(config) if config else None)
        update_remote(addr,admin)
        guard()
        reload_web(True)
        if config:
            run('systemctl','enable','--now',UNIT)
            for attempt in range(15):
                checks=health(addr)
                if all(checks[k] for k in ('address','routing','handshake')):break
                time.sleep(1)
            else:raise ValueError('44Net could not be confirmed.')
        run('systemctl','restart','coto-network')
    except Exception:
        with contextlib.suppress(subprocess.SubprocessError):run('systemctl','disable','--now',UNIT)
        restore(previous)
        guard()
        reload_web(True)
        if previous[CONF]:run('systemctl','enable','--now',UNIT)
        run('systemctl','restart','coto-network')
        raise

def info():
    return dict(conflict=Path('/etc/coto-name-conflict').exists(),hostname=current(),lan=str(lan().ip),address=public(),admin=ADMIN.exists(),
                version=REV.read_text() if REV.exists() else 'initial')

def trusted_client(headers):
    # Nginx replaces both values. The public listener never supplies either.
    try:
        local=lan()
        client=ip.IPv4Address(headers.get('X-Coto-Wifi',''))
        return (headers.get('X-Coto-Destination')==str(local.ip) and client in local.network
                and client not in (local.network.network_address,local.network.broadcast_address,local.ip))
    except (ValueError,OSError,subprocess.SubprocessError):return False

def submission(data):
    values=data.get('fields')
    allowed={'Address','PrivateKey','PublicKey','MTU','PersistentKeepalive','Endpoint','AllowedIPs','DNS'}
    if not isinstance(values,dict) or values.keys()-allowed:
        raise FieldError('Use one Interface and one Peer. Scripts and extra options are unsupported.')
    for name,value in values.items():
        if not isinstance(value,str) or not value.isascii() or not value.isprintable() or len(value)>512:
            raise FieldError('Check the '+name+' field.')
    for name in ('PrivateKey','PublicKey'):
        try:key(values.get(name,''))
        except ValueError:raise FieldError('Check the '+name+' field.') from None
    try:assigned=address(data.get('address',''))
    except (TypeError,ValueError):raise FieldError('Enter the assigned 44Net IPv4 address.') from None
    for name,low,high in [('MTU',1280,1500),('PersistentKeepalive',1,120)]:
        value=values.get(name)
        if value is not None and (not value.isdecimal() or not low<=int(value)<=high):
            raise FieldError(f'Use {low} to {high} for {name}.')
    if [v.strip() for v in values.get('AllowedIPs','').split(',')] not in (['0.0.0.0/0'],['0.0.0.0/0','::/0']):
        raise FieldError('AllowedIPs must contain the default IPv4 route. Only an optional ::/0 may follow.')
    try:
        host,port=values.get('Endpoint','').split(':')
        remote=ip.IPv4Address(host)
        if not remote.is_global or remote.is_multicast or host==assigned or not port.isdecimal() or not 1<=int(port)<=65535:
            raise ValueError()
    except ValueError:raise FieldError('Check Endpoint. Use a public IPv4 address and port.') from None
    def section(names):
        return ''.join(k+' = '+values[k]+'\n' for k in names if k in values)
    text='[Interface]\n'+section(['PrivateKey','Address','MTU','DNS'])+'[Peer]\n'+section(['PublicKey','Endpoint','AllowedIPs','PersistentKeepalive'])
    try:return parse(text,assigned)
    except ValueError:raise FieldError('Check Interface Address and DNS. The IPv4 address must match the assigned address.') from None

def action(data,*,trusted=False):
    state=info()
    if not isinstance(data,dict) or data['version']!=state['version']:raise ValueError('Refresh settings first.')
    op=data['action']
    if op=='test':return dict(state,checks=health(state['address']))
    if not trusted:raise FieldError('Use trusted local Wi-Fi to change these settings.')
    if op=='validate':
        check_peer(submission(data))
        return state
    if op=='rename':
        if data['lan']!=state['lan']:raise ValueError('LAN address changed.')
        local_config(data['hostname'])
        Path('/etc/coto-name-conflict').unlink(missing_ok=True)
    elif op=='disable':apply(None)
    elif op in ('apply','replace','reconnect'):
        if type(data.get('admin'))!=bool:raise ValueError()
        if bool(state['address'])!=(op!='apply'):raise FieldError('Refresh to check the current connection.')
        if op=='reconnect':
            if 'fields' in data or 'config' in data:raise ValueError()
            config=validated(CONF.read_bytes())
            if config['addr']!=state['address']:raise ValueError()
        else:config=submission(data)
        apply(config,data['admin'])
    else:raise ValueError()
    atomic(REV,secrets.token_hex(16).encode())
    return info()

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def respond(self,status,obj):
        raw=json.dumps(obj).encode()
        self.send_response(status)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
    def do_GET(self):
        try:result=info()
        except Exception:return self.respond(503,{'error':'Local network unavailable.'})
        self.respond(200,dict(result,trusted=trusted_client(self.headers),checks=health(result['address'])))
    def do_POST(self):
        if self.headers.get('X-COTO-Action')!='provision' or self.headers.get_content_type()!='application/json':
            return self.respond(403,{'error':'Use Station Settings.'})
        try:
            size=int(self.headers['Content-Length'])
            if not 1<=size<=12288:raise ValueError()
            trusted=trusted_client(self.headers)
            data=json.loads(self.rfile.read(size))
            if not trusted and (not isinstance(data,dict) or set(data)!={'action','version'} or data['action']!='test'):
                return self.respond(403,{'error':'Use trusted local Wi-Fi.'})
            result=action(data,trusted=trusted)
            result['trusted']=trusted
            if 'checks' not in result:result['checks']=health(result['address'])
        except FieldError as exc:
            return self.respond(400,{'error':str(exc)})
        except Exception:
            return self.respond(400,{'error':'Change unconfirmed. Refresh, check name conflicts, address, keys and peer connectivity.'})
        self.respond(200,result)

def main():
    import fcntl
    sys.path.insert(0,str(LIB))
    os.environ['LC_ALL']='C'
    command=sys.argv[1]
    if command=='guard':return guard()
    if command=='serve':
        with socketserver.UnixStreamServer('',Handler,bind_and_activate=False) as server:
            server.socket.close()
            server.socket=socket.socket(fileno=3)
            while select.select([server],[],[],3)[0]:
                with open('/run/coto-provision.lock','a') as lock:
                    fcntl.flock(lock,fcntl.LOCK_EX)
                    server.handle_request()
        return
    with open('/run/coto-provision.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        pending=Path('/opt/coto/requested-host')
        if command in ('setup','refresh') and pending.exists():
            desired=hostname(pending.read_text())
            if desired!=current():
                guard()
                if conflict(desired):
                    Path('/etc/coto-name-conflict').write_text(desired)
                elif command=='setup':write_hosts(desired)
                else:local_config(desired)
            pending.unlink()
        if command=='setup':
            SAF.mkdir(exist_ok=True,mode=0o700)
            atomic(SAF/'public.inc',public_include(public()))
            local_config(current(),True)
        elif command=='refresh':local_config(current())
        elif command=='rename':local_config(sys.argv[2])
        else:raise ValueError()

if __name__=='__main__':main()
