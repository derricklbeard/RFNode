"""Short-lived socket-activated settings helper. No network administration privileges."""
import json,os,socket,socketserver,sys,hashlib
from http.server import BaseHTTPRequestHandler
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from meter import CONFIG,PUBLIC,config,validated,atomic

def version(c):return hashlib.sha256(json.dumps(c,sort_keys=True).encode()).hexdigest()
class Handler(BaseHTTPRequestHandler):
 def log_message(self,*a):pass
 def reply(self,status,obj):
  raw=json.dumps(obj).encode()
  self.send_response(status)
  self.send_header('Content-Type','application/json')
  self.send_header('Content-Length',str(len(raw)))
  self.end_headers()
  self.wfile.write(raw)
 def do_GET(self):
  data=config()
  try:ssid=json.loads((PUBLIC/'wifi.json').read_bytes())['ssid']
  except (OSError,ValueError,KeyError):ssid=''
  self.reply(200,dict(config=data,ssid=ssid,version=version(data)))
 def do_POST(self):
  if self.headers.get('X-COTO-Action')!='usage' or self.headers.get_content_type()!='application/json':
   return self.reply(403,{'error':'Use Network & access.'})
  try:
   size=int(self.headers.get('Content-Length',0))
   if not 1<=size<=8192:raise ValueError()
   data=json.loads(self.rfile.read(size))
   if data['version']!=version(config()):return self.reply(409,{'error':'Settings changed. Reload this page.'})
   atomic(CONFIG,validated(data['config']),0o640)
  except (ValueError,TypeError,KeyError,OverflowError):
   return self.reply(400,{'error':'Check network names, allowance, reset day and warning threshold.'})
  self.do_GET()

if __name__=='__main__':
 with socketserver.UnixStreamServer('',Handler,bind_and_activate=False) as server:
  server.socket.close()
  server.socket=socket.socket(fileno=3)
  server.timeout=10
  import select
  while select.select([server],[],[],3)[0]:server.handle_request()

