"""COTO dashboard credentials. Only local root may issue a starter password."""
import select, time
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

# The socket-activated service serializes login, password rotation and logout.
# Sessions die on helper restart. Never persist bearer tokens or log requests.
TTL=12*3600
COOKIE='__Host-coto'
ATTR='; Path=/; Secure; HttpOnly; SameSite=Strict'
sessions={}
watches={}

def revoke(token):
    sessions.pop(token,None)
    for stream,owner in list(watches.items()):
        if token==owner:
            del watches[stream]
            stream.close()

def expire():
    now=time.monotonic()
    for token,(_,until) in list(sessions.items()):
        if now>=until:revoke(token)

def authenticated(token,scope):
    expire()
    return bool(scope and token in sessions and sessions[token][0]==scope)

def issue(scope):
    expire()
    if len(sessions)>=64:raise RuntimeError('Session capacity reached')
    token=secrets.token_urlsafe(32)
    sessions[token]=(scope,time.monotonic()+TTL)
    return token

def verify(user,password):
    if user!='coto' or not valid(password):return False
    record=USERS.read_text().strip()
    return record.startswith('coto:$6$') and hmac.compare_digest(record,'coto:'+digest(password,record.split('$')[2]))

def serve(server):
    while True:
        expire()
        delay=min([30]+[max(0,until-time.monotonic()) for _,until in sessions.values()])
        ready=select.select([server,*watches],[],[],delay)[0]
        if not ready and not sessions:return
        for stream in ready:
            if stream is server:server.handle_request()
            elif stream in watches:
                del watches[stream]
                stream.close()

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def session(self):
        return self.headers.get('X-Coto-Token',''),self.headers.get('X-Coto-Scope','')
    def empty(self,code,cookie=None):
        self.send_response(code)
        if cookie is not None:
            self.send_header('Set-Cookie',COOKIE+'='+cookie+ATTR+('' if cookie else '; Max-Age=0'))
            if not cookie:self.send_header('Clear-Site-Data','"cache"')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length','0')
        self.end_headers()
    def do_GET(self):
        token,scope=self.session()
        if not authenticated(token,scope):return self.empty(401)
        if self.path=='/watch':
            if len(watches)>=64:return self.empty(503)
            # The unprivileged WebSocket relay closes both ends on EOF.
            self.connection.sendall(b'OK')
            watches[self.connection.dup()]=token
        elif self.path=='/check':self.empty(204)
        else:self.empty(404)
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
            token,scope=self.session()
            if self.path=='/login':
                if (not scope or self.headers.get('X-COTO-Action')!='login' or
                    self.headers.get_content_type()!='application/json' or not 0<length<=1024):
                    return self.reply(403,'Use the sign-in form.')
                data=json.loads(self.rfile.read(length))
                if not isinstance(data,dict) or not verify(data.get('user'),data.get('password')):
                    return self.reply(401,'Check the username and password.')
                if authenticated(token,scope):revoke(token)
                return self.empty(204,issue(scope))
            if not authenticated(token,scope):return self.empty(401)
            if self.path=='/logout' and self.headers.get('X-COTO-Action')=='logout' and length==0:
                revoke(token)
                return self.empty(204,'')
            if (self.path!='/' or self.headers.get('X-COTO-Action')!='password' or
                self.headers.get_content_type()!='application/json' or not 0<length<=1024):
                return self.reply(403,'Use the dashboard form.')
            data=json.loads(self.rfile.read(length))
            change(data['current'],data['new'])
            for active in list(sessions):revoke(active)
            self.reply(200,'Password saved. Sign in again with your new password.')
        except (TypeError,KeyError,json.JSONDecodeError,UnicodeError):self.reply(400,'Invalid request.')
        except ValueError as e:self.reply(400,str(e))
        except Exception:self.reply(503,'Could not save. Check the node before retrying.')

if __name__=='__main__':
    if sys.argv[1:]==['reset']:
        change(None,''.join(secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ23456789') for _ in range(16)),starter=True)
    elif len(sys.argv)==1:
        class Server(socketserver.UnixStreamServer):
            # A watch keeps its duplicate descriptor until session revocation.
            def shutdown_request(self,request):request.close()
            def get_request(self):
                client,addr=super().get_request()
                client.settimeout(5)
                return client,addr
        with Server('',Handler,bind_and_activate=False) as server:
            server.socket.close()
            server.socket=socket.socket(fileno=3)
            serve(server)
    else:sys.exit(2)
