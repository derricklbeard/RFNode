"""Small RGB565 screen renderer. No imaging dependencies on first boot."""
from pathlib import Path
import sys
ALPHABET='ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-:/ '
FONT="""7e1111117e 7f49494936 3e41414122 7f4141221c 7f49494941 7f09090901 3e4149497a 7f0808087f 00417f4100 204040403f 7f08142241 7f40404040 7f020c027f 7f0408107f 3e4141413e 7f09090906 3e4151215e 7f09192946 2649494932 01017f0101 3f4040403f 1f2040201f 3f4038403f 6314081463 0708700807 6151494543 3e5149453e 00427f4000 4261514946 2141454b31 1814127f10 2745454539 3c4a494930 0171090503 3649494936 064949291e 0060600000 0808080808 0036360000 2010080402 0000000000"""
GLYPHS=dict(zip(ALPHABET,map(bytes.fromhex,FONT.split()),strict=True))

def text(buf,y,value,scale=2,color=b'\xff\xff'):
    x=(240-len(value)*6*scale)//2
    if x<0:raise ValueError('Label too wide')
    for c in value.upper():
        for col in GLYPHS[c]:
            for row in range(7):
                if col&(1<<row):
                    for dy in range(scale):
                        pos=((y+row*scale+dy)*240+x)*2
                        buf[pos:pos+2*scale]=color*scale
            x+=scale
        x+=scale

def blank():
    return bytearray(b'\x08\xe5'*57600)

def qr(data,title,label):
    import qrcode
    code=qrcode.QRCode(border=4)
    code.add_data(data)
    matrix=code.get_matrix()
    scale=174//len(matrix)
    origin=(240-scale*len(matrix))//2
    buf=blank()
    for y,row in enumerate(matrix):
        pixels=b''.join((b'\0\0' if bit else b'\xff\xff')*scale for bit in row)
        for dy in range(scale):
            pos=((origin+y*scale+dy)*240+origin)*2
            buf[pos:pos+len(pixels)]=pixels
    text(buf,10,title)
    text(buf,215,label)
    return buf

def ready(buf,host,starter='',fingerprint=''):
    lines=[host[i:i+36] for i in range(0,len(host),36)]
    for i,line in enumerate(lines):text(buf,126+i*10,line,1)
    if starter:text(buf,161,'COTO / '+starter,1)
    if fingerprint:
        text(buf,182,'CA SHA256',1)
        text(buf,196,fingerprint[:32],1)
        text(buf,208,fingerprint[32:],1)

if __name__=='__main__':
    import secrets,os
    os.umask(0o077)
    sys.path.insert(0,str(Path(__file__).resolve().with_name('qr.zip')))
    path=Path('pass')
    if not path.exists():path.write_text(secrets.token_hex(12))
    ssid='COTO-'+secrets.token_hex(4)
    Path('setup-ssid').write_text(ssid)
    Path('setup.raw').write_bytes(qr('WIFI:T:WPA;S:'+ssid+';P:'+path.read_text()+';;','SCAN TO JOIN',ssid))
