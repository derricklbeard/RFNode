"""COTO dashboard credentials. Only local root may issue a starter password."""
import fcntl, hmac, json, os, secrets, socket, socketserver, subprocess, sys, tempfile
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ROOT=Path('/etc/coto-web')
USERS=ROOT/'users'
STARTER=ROOT/'password'

def digest(value,salt=None):
    args=['/usr/bin/openssl','passwd','-6','-stdin']
    if salt: args+=['-salt',salt]
    return subprocess.check_output(args,input=value.encode('ascii')+b'\n',timeout=5).decode().strip()

def save(path,data,mode):
    with tempfile.NamedTemporaryFile(dir=ROOT,delete=False) as f:
        name=Path(f.name)
        try:
            f.write(data.encode())
            f.flush()
            if mode==0o640: os.fchown(f.fileno(),0,ROOT.stat().st_gid)
            os.fchmod(f.fileno(),mode)
            os.fsync(f.fileno())
            f.close()
            os.replace(name,path)
        finally:
            name.unlink(missing_ok=True)

def valid(value):
    return isinstance(value,str) and 12<=len(value)<=100 and value.isascii() and value.isprintable() and value==value.strip()

def change(current,new,*,starter=False):
    if not valid(new): raise ValueError('Use 12 to 100 printable English keyboard characters. Spaces are fine inside.')
    with (ROOT/'.login-lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if not starter:
            record=USERS.read_text().strip()
            if not valid(current) or not record.startswith('coto:$6$') or not hmac.compare_digest(record,'coto:'+digest(current,record.split('$')[2])):
                raise ValueError('Current password is incorrect.')
            if current==new: raise ValueError('Choose a different password.')
        hashed=digest(new)
        if not hashed.startswith('$6$'):raise RuntimeError('Hash failed')
        previous=STARTER.read_text() if STARTER.exists() else None
        if starter:save(STARTER,new+'\n',0o600)
        else:STARTER.unlink(missing_ok=True)
        try:save(USERS,'coto:'+hashed+'\n',0o640)
        except OSError:
            if previous is not None:save(STARTER,previous,0o600)
            elif starter:STARTER.unlink(missing_ok=True)
            raise

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def reply(self,code,msg):
        data=json.dumps({'message':msg}).encode()
        self.send_response(code)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    def do_POST(self):
        try:
            length=int(self.headers.get('Content-Length',0))
            if self.path=='/logout' and self.headers.get('X-COTO-Action')=='logout' and length==0:
                self.send_response(204)
                self.send_header('Clear-Site-Data','"cookies", "cache"')
                self.send_header('Cache-Control','no-store')
                self.end_headers()
                return
            if (self.path!='/' or self.headers.get('X-COTO-Action')!='password' or
                self.headers.get_content_type()!='application/json' or not 0<length<=1024):
                return self.reply(403,'Use the dashboard form.')
            data=json.loads(self.rfile.read(length))
            change(data['current'],data['new'])
            self.reply(200,'Password saved. Use your new password when prompted. If the prompt repeats, quit the browser and reopen the dashboard.')
        except (TypeError,KeyError,json.JSONDecodeError,UnicodeError):self.reply(400,'Invalid request.')
        except ValueError as e:self.reply(400,str(e))
        except Exception:self.reply(503,'Could not save. Check the node before retrying.')

if __name__=='__main__':
    if sys.argv[1:]==['reset']:
        change(None,''.join(secrets.choice('abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789') for _ in range(12)),starter=True)
    elif len(sys.argv)==1:
        with socketserver.UnixStreamServer('',Handler,bind_and_activate=False) as server:
            server.socket.close()
            server.socket=socket.socket(fileno=3)
            server.timeout=30
            server.idle=False
            server.handle_timeout=lambda:setattr(server,'idle',True)
            while not server.idle:server.handle_request()
    else:sys.exit(2)
