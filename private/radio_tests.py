"""Bounded bench tests for saved receive-only radio profiles."""
import threading
import array
import fcntl
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import termios
import time

SOCKET = Path('/run/coto-radio/test.sock')
import station


def validate(profile, action):
    if profile.get('modem')=='xarafm':
        if action not in ('ptt','tone'):raise ValueError('Use Test PTT or Test TX for VARA FM.')
        station.xara_settings(profile)
        if profile.get('band') not in ('VHF','UHF'):raise ValueError('Invalid FM band.')
    hf_arq=profile.get('modem') in ('xara500','mercury','ardop')
    if action=='tune':
        if profile.get('band')!='HF':raise ValueError('Tune requires an HF profile.')
        station.drive_db(profile.get('drive_db'))
    elif action not in (('ptt','tone') if station.is_arq(profile) else ('ptt','packet')):
        raise ValueError('Unknown radio test.')
    if profile['mode'] != 'audio' or not profile.get('rx_only') or profile.get('ptt') not in ('RTS', 'DTR'):
        raise ValueError('Tests require a receive-only audio profile with RTS or DTR.')
    if hf_arq:
        station.xara_settings(profile)
        if profile.get('band')!='HF' or profile.get('beacon_enabled')!='no':
            raise ValueError('Check the HF profile before testing.')
        return
    if profile.get('modem')=='xarafm':return
    if action=='tune' and profile.get('baud')!=300:raise ValueError('Check the HF packet modem.')
    if profile['baud'] not in (300, 1200):
        raise ValueError('Select HF or VHF first.')


def cycle_at(drive):
    # Match xara-phy hf/tx.rs tune_symbol: bin 64 of 2048 at 48 kHz.
    # Generate locally so no second command port or TX-capable modem is needed.
    import math,struct
    peak=32767*math.sqrt(2)*10**((drive-6.4)/20)
    return struct.pack('<32h',*(round(peak*math.sin(2*math.pi*i/32)) for i in range(32)))
def tune(profile,path,cycles=3000):
    import wave
    cycle=cycle_at(station.xara_settings(profile)['drive_db'])
    with wave.open(str(path),'wb') as f:
        f.setparams((1,2,48000,0,'NONE',''))
        f.writeframes(cycle*cycles)

def generate(profile, path, st):
    call=station.address(st)
    frame=f"{call}>TEST:>{st['node_alias']} {call} test".encode('ascii')
    hf=station.packet_hf(profile)
    subprocess.run(['gen_packets', '-B', str(profile['baud']), '-a', '100' if hf else '25', '-r', '48000',
                    '-o', str(path), '-'], input=frame, check=True, timeout=3,
                   stdout=subprocess.DEVNULL)
    if hf:
        # Apply the packet profile drive before keying. Test playback bypasses
        # the per-modem ALSA route, so attenuation is applied exactly once.
        import wave
        with wave.open(str(path),'rb') as f:
            params=f.getparams()
            if f.getsampwidth()!=2 or f.getframerate()!=48000:raise ValueError('Unexpected test audio format.')
            samples=array.array('h',f.readframes(f.getnframes()))
        peak=max(map(abs,samples),default=0)
        if not peak:raise ValueError('No test audio generated.')
        gain=(32767/peak)*10**(station.drive_db(profile['drive_db'])/20)
        with wave.open(str(path),'wb') as f:
            f.setparams(params)
            f.writeframes(array.array('h',(round(v*gain) for v in samples)).tobytes())


TUNE=SOCKET.with_name('tune.json')
cancel=threading.Event()
started=threading.Event()
runner=None
target_db=None
played_db=None
# Browser status polls renew this deadline. They cannot extend the PTT limit.
CONTACT_TIMEOUT=5
contact_until=0
# Ten milliseconds per block, exactly 15 cycles. Change gain at a zero
# crossing, keeping phase and sample rate fixed for the entire key-down.
BLOCKS={db:cycle_at(db)*15 for db in range(-30,1)}

def packet_blocks():
    # 17 full cycles per 10 ms at the midpoint of 1600 and 1800 Hz.
    # Dire Wolf 1.8.1 KISS packets peak at full scale before the ALSA route.
    import math,struct
    sine=[32767*math.sin(2*math.pi*17*i/480) for i in range(480)]
    return {db:struct.pack('<480h',*(round(v*10**(db/20)) for v in sine)) for db in BLOCKS}

PACKET_BLOCKS=packet_blocks()

def stream_tone(player,deadline,blocks):
    global played_db
    fd=player.stdin.fileno()
    os.set_blocking(fd,False)
    fcntl.fcntl(fd,fcntl.F_SETPIPE_SZ,4096)
    while not cancel.is_set():
        left=min(deadline,contact_until)-time.monotonic()
        if left<=0:return
        if player.poll() is not None:raise OSError('Tune audio exited early')
        db=target_db
        block=blocks[db]
        try:
            if os.write(fd,block)!=len(block):raise OSError('Short write')
        except BlockingIOError:
            cancel.wait(min(.004,left))
            continue
        if played_db!=db:
            played_db=db
            tune_state(deadline,tx_peak=peak_db(block))
            started.set()


def peak_db(pcm):
    import math
    samples=array.array('h',pcm)
    peak=max(max(samples,default=0),-min(samples,default=0),1)
    return round(20*math.log10(peak/32768),1)

def tune_state(deadline,error='',tx_peak=None):
    tmp=TUNE.with_suffix('.tmp')
    tmp.write_text(json.dumps(dict(deadline=deadline,error=error,drive_db=played_db,tx_peak=tx_peak)))
    tmp.replace(TUNE)

def tune_status():
    try:s=json.loads(TUNE.read_bytes())
    except FileNotFoundError:return dict(active=False,remaining=0,error='')
    return dict(active=bool(s['deadline']),drive_db=s.get('drive_db'),remaining=max(0,s['deadline']-time.monotonic()),error=s['error'])

def stop_tune():
    cancel.set()
    if runner and runner.is_alive():
        runner.join(1)
        if runner.is_alive():raise ValueError('Check radio PTT immediately.')

def start_tune(profile,verify):
    global runner,target_db,played_db,contact_until
    if runner and runner.is_alive():raise ValueError('Tune already active.')
    target_db=station.drive_db(profile['drive_db'])
    played_db=None
    contact_until=time.monotonic()+CONTACT_TIMEOUT
    cancel.clear()
    started.clear()
    def run():
        error=''
        try:
            if not cancel.is_set():pulse(profile,None,verify,True)
        except Exception as exc:
            print('Tune failed:',exc,flush=True)
            error='Tune failed. Check radio PTT and USB audio.'
        finally:
            tune_state(0,error)
            started.set()
    runner=threading.Thread(target=run,name='tune')
    runner.start()
    try:
        if not started.wait(1.5) or not tune_status()['active']:
            raise ValueError('Tune did not start. Check radio and refresh.')
    except Exception:
        stop_tune()
        raise

def radio_lock():
    import os as filesystem
    from fcntl import flock, LOCK_SH, LOCK_NB
    fd=filesystem.open(Path(__file__).resolve().parent,filesystem.O_RDONLY)
    try:flock(fd,LOCK_SH|LOCK_NB)
    except OSError:
        filesystem.close(fd)
        raise ValueError("Software update in progress")
    return fd

def pulse(profile,audio,verify,interactive=False):
    import os as filesystem
    fd=radio_lock()
    try:return _pulse(profile,audio,verify,interactive)
    finally:filesystem.close(fd)

def _pulse(profile,audio,verify,interactive=False):
    player=None
    line = termios.TIOCM_RTS if profile['ptt'] == 'RTS' else termios.TIOCM_DTR
    mask = array.array('i', [line])
    both = array.array('i', [termios.TIOCM_RTS | termios.TIOCM_DTR])
    status = array.array('i', [0])
    verify(profile)
    fd = os.open(profile['serial'], os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    owned=False
    try:
        verify(profile)
        if not os.path.samestat(os.fstat(fd),os.stat(profile['serial'])):
            raise ValueError('Serial device changed before test.')
        fcntl.ioctl(fd, termios.TIOCEXCL)
        owned=True
        settings = termios.tcgetattr(fd)
        settings[2] = (settings[2] & ~termios.CRTSCTS) | termios.HUPCL
        termios.tcsetattr(fd, termios.TCSANOW, settings)
        fcntl.ioctl(fd, termios.TIOCMBIC, both)
        fcntl.ioctl(fd, termios.TIOCMGET, status)
        if status[0] & both[0]:raise OSError('PTT not idle')
        if interactive and (cancel.is_set() or time.monotonic()>=contact_until):return
        deadline=time.monotonic()+24.85  # allow 150 ms for release before 25 s
        fcntl.ioctl(fd, termios.TIOCMBIS, mask)
        fcntl.ioctl(fd, termios.TIOCMGET, status)
        if not status[0] & line:
            raise OSError('PTT did not assert')
        if audio is None and not interactive:
            time.sleep(1)
        else:
            tone=interactive or station.is_arq(profile)
            time.sleep(.08 if tone else .3)
            verify(profile)
            device = f"plughw:CARD={profile['audio']},DEV=0"
            cmd=['aplay','-q','-D',device]
            if tone:cmd+=['--fatal-errors','--buffer-time=80000','--period-time=10000']
            if interactive:
                if cancel.is_set() or time.monotonic()>=deadline:return
                player=subprocess.Popen(cmd+['-t','raw','-f','S16_LE','-c','1','-r','48000','-'],
                                        stdin=subprocess.PIPE,bufsize=0)
                stream_tone(player,deadline,PACKET_BLOCKS if station.packet_hf(profile) else BLOCKS)
            else:
                import wave
                meter=TUNE.with_name('tx-test.json')
                with wave.open(str(audio),'rb') as wav:
                    peak=peak_db(wav.readframes(wav.getnframes()))
                temp=meter.with_suffix('.tmp')
                temp.write_text(json.dumps(dict(peak=peak,deadline=time.monotonic()+4)))
                temp.replace(meter)
                try:subprocess.run(cmd+[str(audio)],timeout=2.65 if tone else 4,check=True)
                finally:meter.unlink(missing_ok=True)
                time.sleep(.1)
    finally:
        try:
            if owned:
                fcntl.ioctl(fd, termios.TIOCMBIC, both)
                fcntl.ioctl(fd, termios.TIOCMGET, status)
                if status[0] & both[0]:
                    raise OSError('Check radio PTT immediately')
        finally:
            os.close(fd)
            # Release and verify PTT before waiting on ALSA cleanup.
            if player is not None and player.poll() is None:
                player.kill()
                player.wait(timeout=.4)
            if player is not None:player.stdin.close()


def packet_spectrum(audio):
    """Peak spectrum of the exact PCM file handed to aplay."""
    import base64
    import wave
    from packet_monitor import Spectrum
    with wave.open(str(audio),'rb') as source:
        pcm=source.readframes(source.getnframes())
    size=16384
    last=max(0,len(pcm)-size)
    offsets=list(range(0,last,size//2))+[last]
    fft=Spectrum()
    peaks=bytearray(512)
    try:
        for offset in offsets:
            block=pcm[offset:offset+size].ljust(size,b'\0')
            spectrum=fft.row([(block,0)])
            peaks[:]=bytes(map(max,peaks,spectrum))
    finally:
        fft.close()
    return base64.b64encode(peaks).decode()

def request_test(profile, action):
    if action not in ('stop','level','contact'):validate(profile, action)
    payload = json.dumps([profile, action, time.monotonic()]).encode()
    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as client:
        client.settimeout(12)
        client.connect(str(SOCKET))
        client.sendall(payload)
        reply = client.recv(512).decode()
    if reply != 'ok':
        raise ValueError(reply or 'Test interrupted. Check the radio before retrying.')


def listen():
    TUNE.unlink(missing_ok=True)
    SOCKET.unlink(missing_ok=True)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    listener.bind(str(SOCKET))
    SOCKET.chmod(0o660)
    listener.listen(1)
    listener.settimeout(.75)
    return listener


def wait_for_test(listener, profile, running, st, verify):
    try:
        client, _ = listener.accept()
    except TimeoutError:
        return
    with client:
        client.settimeout(1)
        try:
            expected, action, requested = json.loads(client.recv(4096))
            if action=='contact':
                global contact_until
                now=time.monotonic()
                if (running and runner and runner.is_alive() and not cancel.is_set()
                    and now<contact_until and 0<=now-requested<=1):
                    contact_until=requested+CONTACT_TIMEOUT
                client.sendall(b'ok')
                return
            if action=='level':
                global target_db
                if (not running or not runner or not runner.is_alive() or cancel.is_set() or
                    time.monotonic()>=contact_until or abs(time.monotonic()-requested)>.75 or not tune_status()['active']):
                    raise ValueError('Tune has ended.')
                target_db=station.modem_drive(profile,expected)
                client.sendall(b'ok')
                return
            if action=='stop':
                stop_tune()
                client.sendall(b'ok')
                return
            if runner and runner.is_alive():raise ValueError('Stop Tune first.')
            if not running or expected != profile or abs(time.monotonic() - requested) > 2:
                raise ValueError('Radio unavailable or profile changed. Refresh the dashboard.')
            validate(profile, action)
            if action=='tune':
                start_tune(profile,verify)
                try:client.sendall(b'ok')
                except OSError:stop_tune()
                return
            with tempfile.TemporaryDirectory(dir=SOCKET.parent) as folder:
                audio = None
                if action == 'packet':
                    audio = Path(folder) / 'test.wav'
                    generate(profile, audio, st)
                if action=='tone':
                    audio=Path(folder)/'tone.wav'
                    tune(profile,audio)
                spectrum=None
                if action=='packet':
                    try:spectrum=packet_spectrum(audio)
                    except (OSError,ValueError,MemoryError) as exc:
                        print('Packet spectrum unavailable:',exc,flush=True)
                pulse(profile,audio,verify)
                if spectrum:
                    now=time.monotonic()
                    dest=TUNE.with_name('tx-spectrum.json')
                    temp=dest.with_suffix('.next')
                    temp.write_text(json.dumps(dict(id=now,expires=now+8,bins=spectrum,baud=profile['baud'])))
                    temp.replace(dest)
            reply = 'ok'
        except ValueError as error:
            reply = str(error)
        except (TypeError, OSError, subprocess.SubprocessError) as error:
            print('Radio test failed:', error, flush=True)
            reply = 'Test failed. Check PTT, the USB interface and radio settings.'
        try:
            client.sendall(reply.encode())
        except OSError:
            pass
