"""Monitor the same ALSA capture path as Dire Wolf. Share peaks and optional spectrum without exporting PCM."""
from array import array
from collections import deque
from pathlib import Path
from threading import Thread, Event
import json, os, secrets, subprocess, time, zlib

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

class Monitor:
    def __init__(self,env,dw,packet=None):
        self.scope=None
        if packet:
            try:
                from packet_monitor import Monitor as Scope
                self.scope=Scope(*packet)
            except (OSError,ImportError) as e:print('Spectrum unavailable:',e,flush=True)
        self.env=env
        self.dw=dw
        self.done=Event()
        self.reader=None
        self.thread=Thread(target=self.run,daemon=True)
        self.thread.start()

    def stop(self):
        self.done.set()
        if self.scope:self.scope.close()
        if self.reader and self.reader.poll() is None:
            self.reader.kill()
        self.thread.join(2)
        put('offline')

    def run(self):
        while not self.done.wait(.4) and self.dw.poll() is None:
            try:
                self.capture()
            except OSError as e:
                print('RX display unavailable:',e,flush=True)
            if self.done.is_set():return
            put('offline')
            if self.done.wait(5):return

    def capture(self):
        cmd=['arecord','-q','-t','raw','-D','coto_rx','-c','1','-r','48000','-f','S16_LE',
             '--period-size=512','--buffer-size=8192']
        history=deque(maxlen=125)
        session=secrets.token_hex(6)
        seq=0
        with subprocess.Popen(cmd,env=self.env,stdout=subprocess.PIPE) as proc:
            self.reader=proc
            try:
                while not self.done.is_set() and self.dw.poll() is None:
                    block=proc.stdout.read(1920)
                    if len(block)!=1920:break
                    history.append(peak(block))
                    if self.scope and self.scope.deadline and time.monotonic()<self.scope.deadline:
                        self.scope.pending.append((block,history[-1]))
                    seq+=1
                    if seq%5==0 and not self.done.is_set():
                        put('live',session=session,seq=seq,peaks=list(history))
            finally:
                if proc.poll() is None:proc.kill()
