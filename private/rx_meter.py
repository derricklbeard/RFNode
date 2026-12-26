"""Share one on-demand ALSA observer per radio for dashboard peaks and spectrum."""
from array import array
from collections import deque
from pathlib import Path
from threading import Thread, Event
import ctypes, json, os, secrets, select, struct, subprocess, time, zlib

OUT = Path('/run/coto-radio/rx.json')

def shared_input(device):
    # Separate IPC key per sound card, accessible only to the radio worker.
    key = (zlib.crc32(device.encode()) & 0x3fffffff) + 10000
    hardware = device.replace('plughw:', 'hw:', 1)
    return f'''pcm.coto_bus {{
 type dsnoop
 ipc_key {key}
 ipc_key_add_uid true
 ipc_perm 0600
 slave {{
  pcm "{hardware}"
  format S16_LE
  rate 48000
  period_size 512
  buffer_size 8192
 }}
}}
pcm.coto_source {{
 type plug
 slave.pcm "coto_bus"
}}
'''

def put(state, **extra):
    tmp=OUT.with_suffix('.next')
    tmp.write_text(json.dumps(dict(state=state,**extra),separators=(',',':')))
    tmp.chmod(0o640)
    tmp.replace(OUT)

def peak(block):
    # All supported nodes are little-endian ARM64.
    samples=array('h',block)
    return max(max(samples),-min(samples))

# nginx opens the authenticated per-port snapshot every 350 ms. Watch its
# directory because put() atomically replaces the inode on every update.
DASHBOARD_TTL=3.0
RETRY=5.0
STALL=2.0
IN_OPEN=0x20
EVENT=struct.Struct('iIII')

def watch_dashboard():
    libc=ctypes.CDLL(None,use_errno=True)
    fd=libc.inotify_init1(os.O_NONBLOCK|os.O_CLOEXEC)
    if fd<0:raise OSError(ctypes.get_errno(),'Cannot initialize RX watch')
    if libc.inotify_add_watch(fd,os.fsencode(OUT.parent),IN_OPEN)<0:
        error=ctypes.get_errno()
        os.close(fd)
        raise OSError(error,'Cannot watch RX directory')
    return fd

def dashboard_opened(fd):
    data=os.read(fd,4096)
    pos=0
    while pos<len(data):
        _,mask,_,size=EVENT.unpack_from(data,pos)
        pos+=EVENT.size
        if mask&IN_OPEN and data[pos:pos+size].rstrip(b'\0')==b'rx.json':
            return True
        pos+=size
    return False

class Monitor:
    def __init__(self,env,dw,packet=None):
        self.scope=None
        self.env=env
        self.dw=dw
        self.done=Event()
        self.dashboard=0
        self.watch=None
        self.signal=None
        self.thread=None
        try:
            self.signal=os.eventfd(0,os.EFD_CLOEXEC|os.EFD_NONBLOCK)
            self.watch=watch_dashboard()
        except OSError as e:
            print('RX display unavailable:',e,flush=True)
            put('offline')
            if self.signal is None:return
        if packet:
            try:
                from packet_monitor import Monitor as Scope
                self.scope=Scope(*packet,wake_capture=self.wake)
            except (OSError,ImportError) as e:print('Spectrum unavailable:',e,flush=True)
        self.thread=Thread(target=self.run,daemon=True)
        self.thread.start()

    def wake(self):
        if not self.done.is_set():os.eventfd_write(self.signal,1)

    def stop(self):
        if self.done.is_set():return
        self.done.set()
        if self.thread:os.eventfd_write(self.signal,1)
        if self.scope:
            self.scope.close()
            self.scope.wake_capture=None
        if self.thread:self.thread.join(2)
        if self.watch is not None:os.close(self.watch)
        if self.signal is not None:os.close(self.signal)
        put('offline')

    def deadline(self):
        return max(self.dashboard,self.scope.deadline if self.scope else 0)

    def wait(self,pipe=None,timeout=None):
        inputs=[self.signal]
        if self.watch is not None:inputs.append(self.watch)
        if pipe is not None:inputs.append(pipe)
        ready,_,_=select.select(inputs,[],[],timeout)
        if self.signal in ready:os.eventfd_read(self.signal)
        if self.watch in ready and dashboard_opened(self.watch):
            self.dashboard=time.monotonic()+DASHBOARD_TTL
        return pipe in ready

    def run(self):
        retry=0
        while not self.done.is_set() and self.dw.poll() is None:
            now=time.monotonic()
            if now>=self.deadline():
                self.wait()
                continue
            if now<retry:
                self.wait(timeout=retry-now)
                continue
            try:
                self.capture()
            except OSError as e:
                if self.done.is_set():return
                print('RX display unavailable:',e,flush=True)
                put('offline')
                retry=time.monotonic()+RETRY

    def capture(self):
        cmd=['arecord','-q','-t','raw','-D','coto_rx','-c','1','-r','48000','-f','S16_LE',
             '--period-size=512','--buffer-size=8192']
        history=deque(maxlen=125)
        session=secrets.token_hex(6)
        seq=0
        published=False
        block=b''
        with subprocess.Popen(cmd,env=self.env,stdout=subprocess.PIPE,bufsize=0) as proc:
            try:
                # A stalled ALSA pipe must not hold the device past viewer expiry.
                stall=time.monotonic()+STALL
                while not self.done.is_set() and self.dw.poll() is None:
                    now=time.monotonic()
                    if published and now>=self.dashboard:
                        put('starting')
                        published=False
                    deadline=self.deadline()
                    if now>=deadline:return
                    if now>=stall:raise OSError('No RX samples')
                    if not self.wait(proc.stdout,min(deadline,stall)-now):continue
                    chunk=os.read(proc.stdout.fileno(),1920-len(block))
                    if not chunk:raise OSError('RX recorder exited')
                    block+=chunk
                    if len(block)<1920:continue
                    now=time.monotonic()
                    stall=now+STALL
                    history.append(peak(block))
                    if self.scope and now<self.scope.deadline:
                        self.scope.pending.append((block,history[-1]))
                    block=b''
                    seq+=1
                    if seq%5==0 and now<self.dashboard and not self.done.is_set():
                        put('live',session=session,seq=seq,peaks=list(history))
                        published=True
            finally:
                if proc.poll() is None:proc.kill()
