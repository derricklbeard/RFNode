"""Relay authorized dashboard WebSockets until logout, expiry or either end closes."""
import select, socket, socketserver, threading
from http.server import BaseHTTPRequestHandler

class Relay(BaseHTTPRequestHandler):
    timeout=5
    rbufsize=0
    def log_message(self,*args):pass

    def do_GET(self):
        port=int(self.headers.get('X-Coto-Port','0'))
        if not (port==8008 or (8601<=port<=8632 and self.path=='/ws')):
            return self.send_error(403)
        if (self.headers.get('Upgrade','').lower()!='websocket' or
            not self.headers.get('Sec-WebSocket-Key') or self.headers.get('Transfer-Encoding') or
            self.headers.get('Content-Length','0')!='0'):
            return self.send_error(400)
        with socket.socket(socket.AF_UNIX) as watch:
            watch.settimeout(4)
            watch.connect('/run/coto-password.sock')
            token=self.headers.get('X-Coto-Token','')
            scope=self.headers.get('X-Coto-Scope','')
            watch.sendall(f'GET /watch HTTP/1.0\r\nX-Coto-Token: {token}\r\nX-Coto-Scope: {scope}\r\n\r\n'.encode('ascii'))
            if watch.recv(2,socket.MSG_WAITALL)!=b'OK':return self.send_error(401)
            # Only forward the handshake and application cookies to loopback.
            request=[f'GET {self.path} HTTP/1.1','Upgrade: websocket','Connection: Upgrade']
            for name in ('Host','Origin','Sec-WebSocket-Key','Sec-WebSocket-Version',
                         'Sec-WebSocket-Protocol','Cookie','X-Coto-Scope-Lan'):
                value=self.headers.get(name)
                if value:
                    if '\r' in value or '\n' in value:return self.send_error(400)
                    request.append(name+': '+value)
            with socket.create_connection(('127.0.0.1',port),timeout=4) as upstream:
                upstream.sendall(('\r\n'.join(request)+'\r\n\r\n').encode('latin1'))
                pump(watch,self.connection,upstream)

def pump(watch,client,server):
    # The session service holds the watch open. Never replay user input.
    while True:
        ready=select.select([watch,client,server],[],[],300)[0]
        if not ready or watch in ready:return
        for source in ready:
            data=source.recv(32768)
            if not data:return
            (client if source is server else server).sendall(data)

if __name__=='__main__':
    class Server(socketserver.ThreadingMixIn,socketserver.UnixStreamServer):
        daemon_threads=True
        def handle_error(self,*args):pass
    with Server('',Relay,bind_and_activate=False) as server:
        server.socket.close()
        server.socket=socket.socket(fileno=3)
        # Exit when the final stream closes and no new request arrives.
        while select.select([server],[],[],30)[0] or threading.active_count()>1:
            if select.select([server],[],[],0)[0]:server.handle_request()
