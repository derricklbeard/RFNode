from linkhealth import Health
import os, subprocess as s, time, secrets, socket, traceback
from html import escape
from pathlib import Path
from http.server import BaseHTTPRequestHandler,HTTPServer
from urllib.parse import parse_qs
from ipaddress import ip_address,ip_network
DONE=Path('/var/lib/coto-done')
STAGE=Path('/run/coto-install-stage')
CONNECTIONS=Path('/etc/NetworkManager/system-connections')
ip='192.168.50.1'
ap='COTO-SETUP'
token=secrets.token_hex(24)
new=None
requested=None
networks=[]

def network_options(scan):
    signals={}
    for row in scan.splitlines():
        try:
            name,security,strength=row.rsplit(':',2)
            if not name or name==ap or 'WPA2' not in security or '802.1X' in security or 'EAP' in security:continue
            signals[name]=max(int(strength),signals.get(name,0))
        except ValueError:continue
    return sorted(signals,key=lambda n:(-signals[n],n))

password=None
def log(msg):
    print(str(msg).replace(password,"[redacted]"),flush=True)
    if DONE.exists():return
    try:
        p=Path('/boot/firmware/COTO-LOG.TXT')
        if not p.exists() or p.stat().st_size<65536:
            with p.open('a') as f:
                f.write('%ds '%time.monotonic()+str(msg).replace(password,'[redacted]')[:320]+'\n')
                f.flush()
                os.fsync(f.fileno())
    except OSError:pass
def cmd(*a):
    try:
        result=s.run(a,capture_output=True,text=True,timeout=65)
        if result.returncode and 'load' not in a and 'uuid' not in a and 'delete' not in a:
            log(a[0]+' '+str(result.returncode)+' '+result.stderr.strip().replace(password,'[redacted]')[:220])
        return result.stdout.strip()
    except Exception as e:
        log(type(e).__name__)
        return ''
def nm(*a):return cmd('nmcli',*a)
def addr():
    for line in cmd('ip','-4','-o','addr','show','dev','wlan0').splitlines():
        if ' inet ' in line:return line.split(' inet ')[1].split('/')[0]
    return ''
def connected(a=None):
    if a is None:a=addr()
    if not a or a==ip or a.startswith('169.254.'):return False
    try:return Path('/sys/class/net/wlan0/carrier').read_text().strip()=='1'
    except OSError:return False
def install_page():
    if DONE.exists():return 'ready'
    try:stage=STAGE.read_text().strip()
    except OSError:return 'bench'
    return stage if stage in ('clock','installing','retry') else 'bench'

def show(page,*args):
    try:
        cmd('/usr/bin/python3','screen.py',page,*args)
    except Exception:
        traceback.print_exc()
def button():
    try:
        from gpiozero import Button
        return Button(24,hold_time=5)
    except Exception:
        return None
class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(6)
    def valid(self):
        return self.headers.get('Host') in (ip,ip+':80') and ip_address(self.client_address[0]) in ip_network(ip+'/24',False)
    def do_GET(self):
        if self.headers.get('Host','').lower().split(':')[0] in ('captive.apple.com','www.msftconnecttest.com','connectivitycheck.gstatic.com'):
            self.send_response(302)
            self.send_header('Location','http://192.168.50.1/')
            self.end_headers()
            return
        if not self.valid():return self.send_error(403)
        nonce=secrets.token_hex(16)
        page="""<!doctype html><meta name=viewport content="width=device-width,initial-scale=1">
        <title>COTO Wi-Fi</title><style>body{font:18px system-ui;color:#e7f1f6;background:#102534;margin:10% auto;max-width:420px;padding:22px}small{color:#74e0c5;letter-spacing:2px}input,button{box-sizing:border-box;width:100%;padding:14px;border:0;border-radius:8px;font:inherit;margin:8px 0 20px}button{background:#74e0c5;color:#102534;font-weight:bold}</style>
        <small>COTO</small><h1>Connect to Wi-Fi</h1>
        <p>Use a 2.4 GHz WPA2 network. Your iPhone will disconnect while the node tries to join.</p>
        <form method=post action=/join><input type=hidden name=t value="""+token+""">
        <label>Node hostname<input name=hostname required maxlength=63 value=""""+escape(socket.gethostname())+""""></label>
        <small>Dashboard at <span id="preview">https://"""+escape(socket.gethostname())+""".local/</span>. Choose a unique name. Check the Pi for the final address.</small>
        <script nonce="""+nonce+""">document.querySelector('[name=hostname]').oninput=e=>document.getElementById('preview').textContent='https://'+e.target.value.toLowerCase()+'.local/'</script>
        <label>Nearby Wi-Fi<select name=selected style="display:block;width:100%;padding:12px;font:inherit"><option value="">Choose a network</option>"""+''.join('<option value="'+escape(n,quote=True)+'">'+escape(n)+'</option>' for n in networks)+"""</select></label>
        <details><summary>Enter a hidden or unlisted network</summary><label>Network name<input name=ssid maxlength=32 autocapitalize=none autocorrect=off></label>
        <label><input style="width:auto" type=checkbox name=hidden value=yes> This network hides its name</label></details>
        Wi-Fi password<input type=password name=pw required minlength=8 maxlength=63>
        <button>Save and connect</button></form>2.4 GHz WPA2"""
        self.send_response(200)
        self.send_header('Content-Type','text/html; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'nonce-"+nonce+"'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(page.encode())
    def do_POST(self):
        global new,requested
        if not self.valid() or self.path!='/join':return self.send_error(403)
        try:
            size=int(self.headers.get('Content-Length','0'))
            if not 0<size<=2048:raise ValueError()
            fields=parse_qs(self.rfile.read(size).decode())
            if fields['t'][0]!=token:raise ValueError()
            requested=None
            if 'hostname' in fields:
                import re
                requested=fields['hostname'][0].lower()
                if not re.fullmatch('[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?',requested) or requested in ('localhost','localhost6','local') or requested.isdigit():raise ValueError()
            manual=fields.get('ssid',[''])[0]
            hidden=fields.get('hidden')==['yes']
            if hidden and not manual:raise ValueError()
            name=manual or fields.get('selected',[''])[0]
            pw=fields['pw'][0]
            if not (1<=len(name.encode())<=32 and 8<=len(pw.encode())<=63 and name.isprintable() and pw.isprintable()):raise ValueError()
        except (KeyError,ValueError):return self.send_error(400)
        new=name,pw,hidden
        self.send_response(200)
        self.send_header('Content-Type','text/plain')
        self.end_headers()
        url='https://'+(requested or socket.gethostname())+'.local/'
        self.wfile.write(('Joining Wi-Fi. Requested dashboard '+url+' Check the Pi for its final name and address. If setup returns, reconnect and retry.').encode())
def join(name,pw,hidden=False):
    import uuid
    uid=str(uuid.uuid4())
    dest=CONNECTIONS/(uid+'.nmconnection')
    def esc(x):return x.replace('\\','\\\\').replace(' ','\\s')
    data=f"""[connection]
id=coto-{uid[:8]}
uuid={uid}
type=wifi
interface-name=wlan0
autoconnect=true
[wifi]
mode=infrastructure
hidden={'true' if hidden else 'false'}
powersave=2
ssid={esc(name)}
[wifi-security]
key-mgmt=wpa-psk
psk={esc(pw)}
[ipv4]
method=auto
[ipv6]
method=auto
"""
    fd=os.open(dest,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    try:
        with os.fdopen(fd,'w',encoding='utf-8',newline='\n') as f:f.write(data)
    except OSError:
        dest.unlink(missing_ok=True)
        raise
    nm('connection','load',str(dest))
    nm('-w','40','connection','up','uuid',uid)
    # NetworkManager can fall back to an older saved network on failure.
    # Allow DHCP and carrier to settle after activation. Never accept a
    # fallback profile or send a second activation with the same password.
    for attempt in range(6):
        if attempt:time.sleep(1)
        current=nm('-g','GENERAL.CON-UUID','device','show','wlan0')
        if current==uid and connected():return True
        if current and current not in ('--',uid):break
    nm('connection','delete','uuid',uid)
    dest.unlink(missing_ok=True)
    return False
def setup():
    global new,token,networks
    new=None
    token=secrets.token_hex(24)

    show('starting')
    log('Starting 2.4 GHz setup')
    cmd('rfkill','unblock','wifi')
    nm('radio','wifi','on')
    nm('device','set','wlan0','managed','yes')
    nm('con','delete','id',ap)
    scan=nm('-t','-e','no','-f','SSID,SECURITY,SIGNAL','device','wifi','list','ifname','wlan0','--rescan','yes')
    networks=network_options(scan)
    dns=Path('/etc/NetworkManager/dnsmasq-shared.d')
    dns.mkdir(exist_ok=True,parents=True)
    (dns/'coto-setup.conf').write_text('address=/captive.apple.com/www.msftconnecttest.com/connectivitycheck.gstatic.com/192.168.50.1\n')
    for attempt in range(2):
        if attempt:
            nm('con','delete','id',ap)
        channel=('6','1')[attempt]
        nm('con','add','type','wifi','ifname','wlan0','con-name',ap,'autoconnect','no','ssid',ap,
           'wifi.mode','ap','wifi.band','bg','wifi.channel',channel,'wifi.powersave','2',
           'wifi-sec.key-mgmt','wpa-psk','wifi-sec.proto','rsn','wifi-sec.pairwise','ccmp',
           'wifi-sec.group','ccmp','wifi-sec.pmf','1','wifi-sec.psk',password,
           'ipv4.method','shared','ipv4.addresses',ip+'/24','ipv6.method','disabled')
        if nm('-g','802-11-wireless-security.key-mgmt','con','show','id',ap)!='wpa-psk':
            log('WPA2 profile check failed on channel '+channel)
            nm('con','down','id',ap)
            continue
        log('Activating WPA2 profile on channel '+channel)
        nm('-w','35','con','up','id',ap,'ifname','wlan0')
        for _ in range(8):
            if addr()==ip:break
            time.sleep(1)
        if addr()==ip:break
        log('AP attempt failed. '+nm('-g','GENERAL.STATE,GENERAL.REASON','device','show','wlan0'))
    if addr()!=ip:
        show('failed')
        log('No setup address. Retrying in 45 seconds.')
        time.sleep(45)
        return
    log('Setup address active')
    show('setup')
    with HTTPServer((ip,80),Handler) as http:
        http.socket.setsockopt(socket.SOL_SOCKET,socket.SO_BINDTODEVICE,b'wlan0\0')
        log('Safari portal listening on 192.168.50.1')
        http.timeout=1
        until=time.monotonic()+900
        next_check=0
        displayed='setup'
        while not new and time.monotonic()<until and addr()==ip:
            http.handle_request()
            if time.monotonic()>=next_check:
                next_check=time.monotonic()+3
                neighbors=cmd('ip','-4','neigh','show','dev','wlan0')
                paired=any(line.startswith('192.168.50.') and ' lladdr ' in line
                           and line.split()[-1] in ('REACHABLE','STALE','DELAY','PROBE')
                           for line in neighbors.splitlines())
                page='url' if paired else 'setup'
                if page!=displayed:
                    show(page)
                    displayed=page
    time.sleep(2)
    nm('con','down','id',ap)
    if new:
        show('joining')
        if not join(*new):
            log('Selected Wi-Fi profile did not connect. Removed temporary profile.')
            show('joinfailed')
            time.sleep(6)
        else:
            if requested:Path('/opt/coto/requested-host').write_text(requested)
            uid=nm('-g','GENERAL.CON-UUID','device','show','wlan0')
            if uid:Path('/etc/coto-trusted-wifi').write_text(uid)
        new=None
    else:
        nm('-w','30','dev','connect','wlan0')
def main():
    global password,ap
    ap=Path("/opt/coto/setup-ssid").read_text().strip()
    os.chdir('/opt/coto')
    os.environ['LC_ALL']='C'
    password=Path('pass').read_text().strip()
    nm('radio','wifi','on')
    log('COTO portal started')
    show('starting')
    btn=button()
    health=Health()
    if addr()==ip:
        setup()
    if Path('/var/lib/coto-ready').exists():
        for _ in range(45):
            if connected():break
            time.sleep(1)
    offline_shown=False
    while True:
        if not connected():
            if DONE.exists() and not offline_shown:
                s.run(['/usr/bin/python3','-IB','/usr/local/lib/coto/provision.py','guard'])
            if Path('/var/lib/coto-ready').exists() and not (btn and btn.is_held):
                if not offline_shown:show('offline')
                offline_shown=True
                health.offline(time.monotonic(),DONE.exists(),
                    lambda: not connected() and addr()!=ip and not (btn and btn.is_held))
                time.sleep(4)
                continue
            health.clear()
            offline_shown=False
            setup()
        if not connected():continue
        offline_shown=False
        Path('/var/lib/coto-ready').touch()
        if not DONE.exists():s.run(['systemctl','start','--no-block','coto-install.service'])
        prev=None
        while connected(address:=addr()):
            health.online(time.monotonic())
            stage=install_page()
            frame=(address,stage,socket.gethostname(),Path('/etc/coto-web/password').exists())
            if prev!=frame:
                if stage=='ready' and (not prev or prev[:2]!=frame[:2]):
                    if s.run(['/usr/bin/python3','-IB','/usr/local/lib/coto/provision.py','refresh']).returncode:
                        time.sleep(5)
                        continue
                show(address,stage)
                prev=frame
            if btn and btn.is_held:
                health.clear()
                setup()
                break
            time.sleep(4)
        if not connected():time.sleep(1)
if __name__=='__main__':
    try:main()
    except Exception as exc:
        if password:log('Portal exception '+type(exc).__name__+' at line '+str(traceback.extract_tb(exc.__traceback__)[-1].lineno))
        raise
