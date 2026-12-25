"""Manage ordinary LinBPQ Telnet logins over an authenticated Unix socket."""
import json
import station,pwd,struct,network
import os
import re
import socket
import socketserver
import subprocess
import tempfile
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path

CONFIG = Path('/var/lib/linbpq/bpq32.cfg')
CALL = re.compile(r'(?=[A-Z0-9]*[0-9])(?=[A-Z0-9]*[A-Z])[A-Z0-9]{3,6}(?:-(?:[0-9]|1[0-5]))?')
PASSWORD = re.compile(r'[A-Za-z0-9._!@#+-]{4,16}')


def read_accounts(raw):
    lines = raw.decode('latin1').splitlines(keepends=True)
    keys = [line.split(';')[0].strip().upper().replace(' ', '') for line in lines]
    if keys.count('DRIVER=TELNET') != 1:
        raise ValueError('Check the Telnet port configuration.')
    start = keys.index('DRIVER=TELNET')
    end = keys.index('ENDPORT', start)
    accounts = {}
    for i in range(start, end):
        if not keys[i].startswith('USER='):
            continue
        fields = lines[i].split(';')[0].split('=',1)[1].strip().split(',')
        call = fields[0].strip().upper()
        if len(fields) != 3 or call != fields[2].strip().upper() or not CALL.fullmatch(call) or call in accounts:
            raise ValueError('Review custom USER entries in bpq32.cfg before managing this list.')
        accounts[call] = i
    return lines, accounts, end


def replace_config(raw,path=CONFIG):
    with tempfile.NamedTemporaryFile(dir=CONFIG.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def restart(action='restart'):
    subprocess.run(['sudo','-n','/usr/bin/systemctl',action,'linbpq.service'],check=True,timeout=50)
    if action=='stop':return
    for attempt in range(30):
        try:
            with socket.create_connection(('127.0.0.1',8010),timeout=1):
                return
        except OSError:
            time.sleep(.25)
    raise OSError('LinBPQ did not reopen the Telnet port')


def reconcile(data):
    if 'drive_only' in data:
        # A profile-only adjustment can change just the managed port's startup
        # command. BPQ reads this on its next start. Never interrupt a live link.
        db=station.xara_settings({'drive_db':data['drive_only']})['drive_db']
        num=station.number(data['num'],1,station.MAX_PORT)
        raw=CONFIG.read_bytes()
        pattern=rb'(?im)(^ *PORTNUM='+str(num).encode()+rb' *\r?\n *ID=[^\n]*\n DRIVER=VARA\r?\n CONFIG\r?\n ADDR 127\.0\.0\.1 '+str(station.endpoint(num)).encode()+rb'\r?\n (?:BW(?:500|2300|2750)|FM(?:1200|9600))(\r?\n))(?: DRIVELEVEL (?:0|-(?:[1-9]|[12][0-9]|30))\r?\n)?(?=^ *ENDPORT\b)'
        updated,count=re.subn(pattern,lambda m:m[1]+b' DRIVELEVEL '+str(db).encode()+m[2],raw)
        if count!=1:raise ValueError('Check managed LinBPQ VARA port.')
        if raw!=updated:replace_config(updated)
        return
    ui=CONFIG.with_name('UIUtil.cfg')
    apps=[CONFIG.with_name(n) for n in ('linmail.cfg','chatconfig.cfg')]
    def snapshot():
        return {p:(None if p==ui and not p.exists() else p.read_bytes()) for p in [CONFIG,ui,*apps]}
    def render(src,verify=False):
        net=data['network']
        prior=net if verify else data.get('previous',{})
        return {CONFIG:station.render(src[CONFIG],data),ui:station.render_ui(src[ui],data),
                **{p:network.applications(p.name,station.render_app(p.name,src[p],data['station']),net,prior) for p in apps}}
    original=snapshot()
    if render(original)==original:return
    # LinMail flushes its user database at shutdown. Re-read before editing.
    written=[]
    try:
        restart('stop')
        before=snapshot()
        if before[CONFIG]!=original[CONFIG]:raise ValueError('BPQ settings changed. Retry.')
        after=render(before)
        for path,raw in after.items():
            if before[path]!=raw:
                replace_config(raw,path)
                written.append(path)
        restart('start')
        live=snapshot()
        if render(live,True)!=live:raise ValueError('LinBPQ did not retain the station identity.')
    except (ValueError,OSError,subprocess.SubprocessError) as exc:
        if written:
            restart('stop')
            for path in written:
                if before[path] is None:path.unlink(missing_ok=True)
                else:replace_config(before[path],path)
        restart('start')
        raise ValueError('Could not apply station settings. Previous configuration restored.') from exc

def update(data):
    original = CONFIG.read_bytes()
    lines, accounts, end = read_accounts(original)
    call = data['call'].strip().upper()
    action = data['action']
    if not CALL.fullmatch(call):
        raise ValueError('Use 3?6 letters and digits including both, with optional SSID 0?15.')
    if action not in ('add','reset','remove'):
        raise ValueError('Unknown action.')
    if action == 'add' and call in accounts:
        raise ValueError('Already approved. Choose Change password instead.')
    if action != 'add' and call not in accounts:
        raise ValueError('Callsign no longer listed. Refresh the page.')
    if action == 'remove':
        del lines[accounts[call]]
    else:
        if not PASSWORD.fullmatch(data['password']):
            raise ValueError('Use 4?16 characters from letters, digits or . _ ! @ # + -')
        newline = '\r\n' if lines[end-1].endswith('\r\n') else '\n'
        record = f" USER={call},{data['password']},{call}{newline}"
        if action == 'add':
            lines.insert(end,record)
        else:
            lines[accounts[call]] = record
    changed = ''.join(lines).encode('latin1')
    if CONFIG.read_bytes() != original:
        raise ValueError('Configuration changed. Refresh and try again.')
    replace_config(changed)
    try:
        restart()
    except (OSError,subprocess.SubprocessError):
        replace_config(original)
        restart()
        raise ValueError('Could not apply the change. Previous configuration restored.')


class Handler(BaseHTTPRequestHandler):
    def address_string(self):
        return 'local dashboard'

    def reply(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle_accounts(self, write=False):
        try:
            if write:
                size = int(self.headers.get('Content-Length',0))
                if (self.headers.get('X-COTO-Action') != 'telnet' or
                    self.headers.get_content_type() != 'application/json' or not 0 < size <= 512):
                    return self.reply(403,{'error':'Use the dashboard form.'})
                update(json.loads(self.rfile.read(size)))
            calls = sorted(read_accounts(CONFIG.read_bytes())[1])
            self.reply(200,{'calls':calls})
        except (KeyError,AttributeError,TypeError,json.JSONDecodeError):
            self.reply(400,{'error':'Invalid request.'})
        except ValueError as error:
            self.reply(400,{'error':str(error)})
        except (OSError,subprocess.SubprocessError):
            self.reply(503,{'error':'Check LinBPQ status and refresh before retrying.'})

    def do_GET(self):
        self.handle_accounts()

    def do_POST(self):
        if self.path!='/internal-station':
            return self.handle_accounts(True)
        uid=struct.unpack('3i',self.connection.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]
        if uid!=pwd.getpwnam('coto-profile').pw_uid:
            return self.reply(403,{'error':'Internal request only.'})
        try:
            size=int(self.headers.get('Content-Length',0))
            if not 0<size<=65536:raise ValueError('Invalid settings size.')
            reconcile(json.loads(self.rfile.read(size)))
            self.reply(200,{'ok':True})
        except (KeyError,TypeError,ValueError) as exc:self.reply(400,{'error':str(exc)})
        except (OSError,subprocess.SubprocessError):self.reply(503,{'error':'Check LinBPQ status.'})


if __name__ == '__main__':
    with socketserver.UnixStreamServer('', Handler, bind_and_activate=False) as server:
        server.socket.close()
        server.socket = socket.socket(fileno=3)
        server.serve_forever()
