"""Private, demand-driven spectrum and receive-only KISS observer."""
from collections import deque
import base64, json, math, socket, threading, time, secrets, os, re

class Spectrum:
    def __init__(self):
        import ctypes as c
        self.lib=lib=c.CDLL('libfftw3f.so.3')
        self.input=(c.c_float*8192)()
        self.out=(c.c_float*8194)()
        self.math=c.CDLL(os.path.join(os.path.dirname(__file__),'scope_math.so'))
        self.math.window_samples.argtypes=[c.c_char_p,c.POINTER(c.c_float),c.POINTER(c.c_float)]
        self.math.levels.argtypes=[c.POINTER(c.c_float),c.POINTER(c.c_ubyte)]
        self.math.window_samples.restype=self.math.levels.restype=None
        self.levels=(c.c_ubyte*512)()
        self.window=(c.c_float*8192)(*[.5-.5*math.cos(2*math.pi*i/8192) for i in range(8192)])
        lib.fftwf_plan_dft_r2c_1d.restype=c.c_void_p
        self.plan=c.c_void_p(lib.fftwf_plan_dft_r2c_1d(8192,self.input,self.out,64))
        if not self.plan: raise MemoryError()
    def close(self):
        self.lib.fftwf_destroy_plan(self.plan)
    def row(self,blocks):
        samples=b''.join(b for b,_ in blocks)[-16384:]
        if len(samples)!=16384:raise ValueError('Incomplete audio block')
        self.math.window_samples(samples,self.window,self.input)
        self.lib.fftwf_execute(self.plan)
        self.math.levels(self.out,self.levels)
        return bytes(self.levels)

def frame(data):
    if not data or data[0]!=0:return
    b=data[1:].replace(b'\xdb\xdc',b'\xc0').replace(b'\xdb\xdd',b'\xdb')
    path=[]
    for i in range(0,70,7):
        a=b[i:i+7]
        if len(a)!=7:return
        call=''.join(chr(x>>1) for x in a[:6]).rstrip()
        if not call or not call.isascii() or not call.isalnum():return
        ssid=(a[6]>>1)&15
        path.append(call+(f'-{ssid}' if ssid else ''))
        if a[6]&1:break
    else:return
    tail=b[i+7:]
    if len(path)<2 or not tail:return
    ctl=tail[0]
    kind='I' if not ctl&1 else ('RR','RNR','REJ','SREJ')[(ctl>>2)&3] if ctl&3==1 else {
        3:'UI',47:'SABM',99:'UA',67:'DISC',15:'DM',135:'FRMR'}.get(ctl&239,'U')
    # Only UI text is unambiguous without tracking connected-mode state.
    info=''.join(chr(v) if 32<=v<=126 else '.' for v in tail[2:162]) if kind=='UI' and tail[1:2]==b'\xf0' else ''
    return [int(time.time()),path[1],','.join([path[0]]+path[2:]),kind,len(b),info]

class ModemEvents:
    """Retain recent modem diagnostics while forwarding output to the journal."""
    def __init__(self, pipe, mercury):
        self.events=deque(maxlen=40)
        self.snr=deque(maxlen=300)
        threading.Thread(target=self.read,args=(pipe,mercury),daemon=True).start()

    def read(self, pipe, mercury):
        with pipe:
            for raw in pipe:
                text=raw.decode(errors='replace').strip()
                print(text,flush=True)
                stamp=int(time.time())
                if mercury:
                    match=re.search(r'DECODED FRAME .*?SNR: ([+-]?\d{1,3}(?:\.\d+)?) dB|Station ID heard: .*? [(]([+-]?\d{1,3}(?:\.\d+)?) dB[)]',text)
                    if match:
                        value=float(match[1] or match[2])
                        if math.isfinite(value):self.snr.append([stamp,value])
                if (not mercury and text or mercury and
                    any(key in text for key in ('[WRN]','[ERR]','[arq]','[tcp-ctl]','[audio-cap]','DECODED FRAME','Station ID heard:'))):
                    self.events.append([stamp,text[-300:]])

    def data(self):
        # Copy under the GIL since the modem's output reader appends concurrently.
        events=self.events.copy()
        data={'events':list(events)}
        if self.snr:
            # Both timestamps use the node's clock, even on an offline phone.
            now=int(time.time())
            data.update(stamp=now,snr=[p for p in self.snr.copy() if 0<=now-p[0]<300])
        return data

def tx_peak(folder):
    for name,key in [('tune.json','tx_peak'),('tx-test.json','peak')]:
        try:
            state=json.loads((folder/name).read_bytes())
            if not state['deadline']>time.monotonic():continue
            peak=state.get(key)
            return peak if type(peak) in (int,float) and -120<=peak<=0 else None
        except (OSError,ValueError,KeyError,TypeError):continue
    return None

class Monitor:
    def __init__(self,folder,endpoint,profile,events=None,wake_capture=None):
        self.events=events
        self.wake_capture=wake_capture
        self.path=folder/'scope.sock'
        self.path.unlink(missing_ok=True)
        self.sock=socket.socket(socket.AF_UNIX)
        self.sock.bind(str(self.path))
        self.path.chmod(0o660)
        self.sock.listen(5)
        self.endpoint=None if profile.get('modem') in ('mercury','ardop') else endpoint
        self.linked=False
        self.info={'name':profile['name'],'baud':profile.get('baud'),'modem':profile.get('modem','direwolf'),'bandwidth':profile.get('bandwidth'),'session':secrets.token_hex(6)}
        self.deadline=0
        self.pending=deque(maxlen=12)
        self.rows=[deque(maxlen=25),deque(maxlen=25)]
        self.frames=deque(maxlen=30)
        self.stop=threading.Event()
        self.thread=threading.Thread(target=self.serve,daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        try:self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:pass
        self.sock.close()
        self.thread.join(1)
        self.path.unlink(missing_ok=True)

    def serve(self):
        fft=kiss=None
        seq=count=retry=0
        last=[0.0,0.0]
        deadlines=[0.0,0.0]
        recent=deque(maxlen=9)
        sample_index=0
        error=''
        try:
            while not self.stop.is_set():
                now=time.monotonic()
                active=now<self.deadline
                if not active:
                    self.deadline=0
                    if kiss:kiss.close();kiss=None
                    if fft:fft.close();fft=None
                    self.pending.clear()
                    self.frames.clear()
                    for rows in self.rows:rows.clear()
                    recent.clear()
                elif not fft and not error:
                    try:fft=Spectrum()
                    except (OSError,AttributeError,MemoryError):error='Spectrum library unavailable'
                if self.endpoint and active and not kiss and now>=retry:
                    retry=now+3
                    try:
                        # Separate loopback source keeps this observer out of LinBPQ link detection.
                        kiss=socket.create_connection(('127.0.0.1',self.endpoint),.15,('127.0.0.2',0))
                        kiss.setblocking(False)
                        partial=b''
                    except OSError:kiss=None
                if kiss:
                    try:
                        chunk=kiss.recv(16384)
                        if not chunk:raise OSError()
                        *items,partial=(partial+chunk).split(b'\xc0')
                        if len(partial)>1024:partial=b''
                        for item in items:
                            packet=frame(item)
                            if packet:
                                count+=1
                                self.frames.append([count,*packet])
                    except BlockingIOError:pass
                    except OSError:kiss.close();kiss=None
                while self.pending:
                    recent.append(self.pending.popleft())
                    sample_index+=1
                    if len(recent)<9:continue
                    selected=[i for i,hop in enumerate((5,3)) if now<deadlines[i] and sample_index%hop==0]
                    if not selected:continue
                    seq+=1
                    row=[seq,max(p for _,p in recent),fft.row(recent) if fft else b'']
                    for i in selected:
                        last[i]=now
                        self.rows[i].append(row)
                self.sock.settimeout((.04 if now<deadlines[1] else .08) if active else None)
                try:client,_=self.sock.accept()
                except TimeoutError:continue
                with client:
                    client.settimeout(.3)
                    try:
                        req=b''
                        while b'\r\n\r\n' not in req and len(req)<4096:
                            part=client.recv(4096)
                            if not part:break
                            req+=part
                        if not req.startswith(b'GET '):continue
                        fast=int(b'x-coto-scope-fast: 1' in req.lower().split(b'\r\n')[1:])
                        requested=time.monotonic()
                        wake=requested>=self.deadline
                        deadlines[fast]=requested+1.8
                        self.deadline=max(deadlines)
                        if wake and self.wake_capture:self.wake_capture()
                        query=req.split(b' ')[1].partition(b'?')[2]
                        cursor=next((v[6:] for v in query.split(b'&') if v.startswith(b'after=')),b'').split(b'-')
                        a=b=0
                        if len(cursor)==3 and cursor[0].decode('ascii','ignore')==self.info['session']:
                            a,b=[int(v) if v.isdigit() and len(v)<12 else 0 for v in cursor[1:]]
                        linked=bool(kiss) if self.endpoint else self.linked
                        rows=[x for x in self.rows[fast] if x[0]>a]
                        args=query.split(b'&')
                        if b'raw=1' in args and b'bins=512' in args:
                            # One JSON line with byte counts, then consecutive FFT rows.
                            mime=b'application/octet-stream'
                            tail=b'\n'+b''.join(v for _,_,v in rows)
                            rows=[[n,p,len(v)] for n,p,v in rows]
                        else:
                            # Older tabs use JSON and sometimes a fixed 256-bin canvas.
                            mime=b'application/json'
                            tail=b''
                            step=1 if b'bins=512' in args else 2
                            rows=[[n,p,base64.b64encode(v[::step]).decode()] for n,p,v in rows]
                        telemetry=None
                        if b'status=1' in args:
                            telemetry=self.events.data() if self.events else {}
                            telemetry['tx_peak']=tx_peak(self.path.parent)
                            if self.info['modem']=='direwolf':
                                try:
                                    preview=json.loads(self.path.with_name('tx-spectrum.json').read_bytes())
                                    if preview['expires']>time.monotonic():telemetry['tx_spectrum']=preview
                                except (OSError,ValueError,KeyError):pass
                        body=json.dumps(dict(self.info,telemetry=telemetry,frames=[x for x in self.frames if x[0]>b],rows=rows,
                            live=time.monotonic()-last[fast]<1,connected=linked,error=error),separators=(',',':')).encode()
                        body+=tail
                        client.sendall(b'HTTP/1.0 200 OK\r\nContent-Type: %s\r\nContent-Length: %d\r\n\r\n'%(mime,len(body))+body)
                    except (OSError,IndexError):pass
        except OSError:
            if not self.stop.is_set():raise
        finally:
            if kiss:kiss.close()
            if fft:fft.close()
            self.deadline=0
