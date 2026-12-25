import shutil, socket, subprocess, time, sys
from pathlib import Path
root=Path('/opt/k6spx-coto/bench1')
if set(p.name for p in Path('/sys/class/net').iterdir()) != {'lo'}:
    sys.exit('Bench requires an isolated network with loopback only.')
shutil.copyfile(root/'bpq32.cfg','bpq32.cfg')
with socket.socket() as kiss:
    kiss.bind(('127.0.0.1',8001))
    kiss.listen(1)
    kiss.settimeout(25)
    p=subprocess.Popen([root/'linbpq'],stdin=subprocess.PIPE)
    try:
        conn,_=kiss.accept()
        with conn:
            print('PASS: LinBPQ connected to simulated KISS',flush=True)
            for i in range(20):
                try:
                    with socket.create_connection(('127.0.0.1',8010),timeout=2) as client:
                        client.settimeout(5)
                        if not client.recv(256):
                            sys.exit('Empty Telnet greeting')
                        print('PASS: isolated Telnet listener answered. No login attempted.',flush=True)
                        break
                except ConnectionRefusedError:
                    time.sleep(0.5)
            else:
                sys.exit('No Telnet listener')
    finally:
        if p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
