import spidev,time,sys
from pathlib import Path
import RPi.GPIO as gpio
gpio.setmode(gpio.BCM)
gpio.setwarnings(False)
gpio.setup([22,25],gpio.OUT)
gpio.output(22,1)
spi=spidev.SpiDev()
spi.open(0,0)
spi.max_speed_hz=16000000
spi.mode=0
def write(c,data=b''):
    gpio.output(25,0)
    spi.writebytes([c])
    if data:
        gpio.output(25,1)
        spi.writebytes2(bytearray(data))
for c in [1,17]:
    write(c)
    time.sleep(.16)
write(0x3a,b'\x55')
write(0x36,b'\x00')
write(0x21)
write(0x13)
write(0x29)
time.sleep(.1)
write(0x2a,bytes([0,0,0,239]))
write(0x2b,bytes([0,0,0,239]))
page=sys.argv[1]
if page in ('joining','joinfailed','setup','url','offline','starting','failed'):
    data=Path(page+'.raw').read_bytes()
else:
    stage=sys.argv[2] if len(sys.argv)>2 else ('ready' if Path('/var/lib/coto-done').exists() else 'bench')
    if stage not in ('bench','clock','installing','retry','ready'):raise ValueError('Unknown installation stage')
    data=bytearray(Path(stage+'.raw').read_bytes())
    from display import text,ready
    text(data,99,page,2)
    if stage=='ready':
        import socket,hashlib
        starter=Path('/etc/coto-web/password')
        cert=Path('/etc/coto-web/local-ca.der')
        ready(data,'https://'+socket.gethostname()+'.local',starter.read_text().strip() if starter.exists() else '',
              hashlib.sha256(cert.read_bytes()).hexdigest() if cert.exists() else '')
write(0x2c,data)
spi.close()
