from pathlib import Path as P
import sys,os,shutil,tarfile,hashlib,yaml,secrets,base64,subprocess,struct
from pyfatfs.PyFatFS import PyFatFS
from PIL import Image,ImageDraw,ImageFont
import qrcode
if sys.argv[1:] not in ([],['--reconcile']):
 sys.exit('Usage: python work/make.py [--reconcile] (offline)')
if not __debug__:raise RuntimeError('Image checks require assertions')
def sha(p):
 with open(p,'rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
assert sha('work/raw.img')=='98cc906a3119b9edb3a4ac8d996ceb727a8e4bbfffcf6860f43bd573ca3c992b'
import io,json,themes,tempfile,runtime_manifest as manifest
sys.path.insert(0,'work/private')
import station
build=P('work/BUILD').read_text().strip()
if not build.isascii() or not build.isdecimal() or not int(build):raise ValueError('Invalid build')
manifest.check_inputs(P('work/private'),generated=False)
themes.write_bpq()
manifest.check_inputs(P('work/private'),generated=True)
staging=tempfile.TemporaryDirectory(dir='work',prefix='bundle-'+build+'-')
r=P(staging.name)
for name in ['build.py','probe.py','packages.py']:
 shutil.copy(P('work/coto')/name,r)
for n in ['screen.py','portal.py','linkhealth.py','link-logging.sh']:shutil.copy('work/'+n,r)
shutil.copy('work/bpq',r/'pilinbpq64')
shutil.copy('work/private/bpq32.cfg',r/'bpq32.cfg')
(r/'UIUtil.cfg').write_bytes(station.initial_ui(json.loads(P('work/private/profiles.json').read_bytes())))
(r/'BUILD').write_bytes((build+'\n').encode())
with tarfile.open(r/'private.tgz','w:gz') as private:
 # Keep the original upstream archive as a pinned build input. The dashboard
 # runs inside xara itself. Copy only that executable and its documentation.
 archive=P('work/private/xara-arm64.tgz')
 assert sha(archive)=='217e77906c8f79e31a580d4109a7aeb802eca0db8a80c7174ea19409b0fc6c62'
 with tarfile.open(archive) as source:
    for name,target in manifest.XARA.items():
        data=source.extractfile(name).read()
        info=tarfile.TarInfo(target)
        info.size=len(data)
        private.addfile(info,io.BytesIO(data))
 for name in sorted(manifest.DIRECT):
    file=P('work/private')/name
    if file.is_file():
        info=private.gettarinfo(str(file),arcname=file.name)
        info.mode=0o644
        if file.name in themes.pages:
            data=themes.render(file).encode()
            info.size=len(data)
            private.addfile(info,io.BytesIO(data))
        else:
            with file.open('rb') as fh:private.addfile(info,fh)
 assert sorted(private.getnames())==sorted(manifest.PAYLOAD)
b=r/'build.py'
s=b.read_text().replace('keyring.gpg','keyring.pgp').replace("run(*install_cmd)","run(*install_cmd,'-y')").replace("run(*apt,'update')","run(*apt,'-o','APT::Update::Error-Mode=any','update')")
b.write_bytes(s.encode())
credentials=P('outputs/COTO-setup.txt')
key=credentials.read_text().split('Wi-Fi password: ')[1].splitlines()[0] if credentials.exists() else secrets.token_hex(9)
assert len(key)==18 and all(c in '0123456789abcdef' for c in key)
(r/'pass').write_bytes(key.encode())
bg='#071c2e'
def font(size):return ImageFont.truetype('C:/Windows/Fonts/consolab.ttf',size)
def raw(im,n):
 data=bytearray()
 for red,g,blue in im.getdata():
    data+=struct.pack('>H',((red>>3)<<11)|((g>>2)<<5)|(blue>>3))
 (r/n).write_bytes(data)
for char in '0123456789.':
 im=Image.new('RGB',(15,26),bg)
 ImageDraw.Draw(im).text((7,13),char,font=font(24),anchor='mm',fill='white')
 raw(im,'glyph'+str(ord(char)))
qr=qrcode.QRCode(box_size=1,border=4)
qr.add_data('WIFI:T:WPA;S:COTO-SETUP;P:'+key+';;')
qr.make()
q=qr.make_image().convert('RGB')
scale=165//q.width
q=q.resize((q.width*scale,q.height*scale),Image.Resampling.NEAREST)
for page,title,detail in [('starting','STARTING','Please wait'),('failed','SETUP FAILED','Check COTO-LOG.TXT'),
                          ('setup','SCAN TO JOIN','192.168.50.1'),('joining','JOINING WI-FI','Checking network'),
                          ('joinfailed','JOIN FAILED','Check Wi-Fi & retry'),
                          ('offline','WI-FI OFFLINE','Hold B for setup'),('bench','WI-FI CONNECTED','Install pending'),
                          ('clock','WI-FI CONNECTED','Waiting for clock'),('installing','INSTALLING','Keep power on'),
                          ('retry','INSTALL PAUSED','Retry in 5 minutes'),('ready','WI-FI CONNECTED','https://coto.local')]:
 im=Image.new('RGB',(240,240),bg)
 draw=ImageDraw.Draw(im)
 def label(y,msg,size,color='white'):draw.text((120,y),msg,font=font(size),anchor='mm',fill=color)
 label(16,'COTO',20,'#61efd1')
 if page=='setup':
    im.paste(q,((240-q.width)//2,113-q.height//2))
    label(205,title,15,'#61efd1')
    label(225,detail,20)
 else:
    label(66,title,21)
    label(158,detail,18,'#61efd1')
    if page=='joinfailed':label(214,'2.4 GHz WPA2',15)
 raw(im,page+'.raw')
(r/'install.sh').write_bytes(P('work/install.sh').read_text().encode())
urlqr=qrcode.QRCode(box_size=4,border=4)
urlqr.add_data('http://192.168.50.1/')
urlqr.make()
im=Image.new('RGB',(240,240),bg)
code=urlqr.make_image().convert('RGB')
im.paste(code,((240-code.width)//2,(220-code.height)//2))
draw=ImageDraw.Draw(im)
draw.text((120,17),'COTO',font=font(19),anchor='mm',fill='#61efd1')
draw.text((120,200),'SCAN TO OPEN SETUP',font=font(18),anchor='mm',fill='white')
draw.text((120,223),'192.168.50.1',font=font(16),anchor='mm',fill='#61efd1')
raw(im,'url.raw')
for name,command,mode in [('portal','/usr/bin/python3 /opt/coto/portal.py','Restart=always\nRestartSec=8'),('install','/bin/sh /opt/coto/install.sh','Type=oneshot\nTimeoutStartSec=30min\nRestart=on-failure\nRestartSec=5min\nConditionDummy=')]:
 (r/('coto-'+name+'.service')).write_bytes(('''[Unit]
Description=COTO '''+name+'''
After=NetworkManager.service
Wants=NetworkManager.service
[Service]
WorkingDirectory=/opt/coto
UMask=0022
ExecStart='''+command+'\n'+mode.replace('ConditionDummy=','')+'''
[Install]
WantedBy=multi-user.target
''').encode())
with tarfile.open('work/coto.tgz','w:gz') as t:
 for p in sorted(r.iterdir()):
    if p.is_file():t.add(p,arcname=p.name)
staging.cleanup()
init="""#!/bin/sh
set -eu
cd /boot/firmware
exec >>/boot/firmware/COTO-LOG.TXT 2>&1
echo "Build BUILD_ID first boot"
echo 'HASH  coto.tgz' | sha256sum -c -
install -d -m 0700 /opt/coto
tar xzf coto.tgz -C /opt/coto
chmod 600 /opt/coto/pass
sh /opt/coto/link-logging.sh
cp /opt/coto/*.service /etc/systemd/system/
systemctl daemon-reload
sed -i 's/^use-ipv6=yes$/use-ipv6=no/' /etc/avahi/avahi-daemon.conf
sed -i '/^\\[publish\\]$/a publish-aaaa-on-ipv4=no' /etc/avahi/avahi-daemon.conf
systemctl restart avahi-daemon
raspi-config nonint do_wifi_country US || true
rfkill unblock wifi || true
if command -v nft >/dev/null; then
    install -d -m 0755 /usr/local/lib/coto
    tar xzf /opt/coto/private.tgz -C /usr/local/lib/coto guard.nft coto-guard.service guard-install.sh
    sh /usr/local/lib/coto/guard-install.sh || echo 'Guard failed. Setup will retry before enabling SSH.'
fi
systemctl enable --now coto-portal.service
""".replace('BUILD_ID',build).replace('HASH',sha('work/coto.tgz'))
config=dict(hostname='coto',manage_etc_hosts=True,timezone='America/Los_Angeles',ssh_pwauth=False,disable_root=True,users=[dict(name='coto',groups=['sudo','audio','gpio','spi','netdev'],shell='/bin/bash',lock_passwd=True,sudo=['ALL=(ALL) NOPASSWD:ALL'],ssh_authorized_keys=[P('outputs/COTO-login.pub').read_text().strip()])],write_files=[dict(path='/usr/local/sbin/coto-init',permissions='0700',content=init)],runcmd=[['/bin/sh','/usr/local/sbin/coto-init']])
user='#cloud-config\n'+yaml.safe_dump(config,sort_keys=False)
shutil.copyfile('work/boot.fat','work/new.fat')
with PyFatFS('work/new.fat') as fs:
 original=fs.readtext('config.txt')
 fs.remove('user-data')
 fs.remove('config.txt')
 fs.writebytes('coto.tgz',P('work/coto.tgz').read_bytes())
 fs.writebytes('user-data',user.encode())
 fs.writebytes('config.txt',(original.replace('#dtparam=spi=on','dtparam=spi=on')+'\ndtoverlay=dwc2,dr_mode=host\n').encode())
assert os.stat('work/new.fat').st_size==536870912
out=P(f'outputs/COTO-ARM64-{build}.img')
shutil.copyfile('work/raw.img',out)
with out.open('r+b') as f,open('work/new.fat','rb') as src:
 f.seek(8388608)
 shutil.copyfileobj(src,f,4194304)
with PyFatFS(str(out),offset=8388608,read_only=True) as fs:
 assert yaml.safe_load(fs.readtext('user-data'))==config
 assert fs.readbytes('coto.tgz')==P('work/coto.tgz').read_bytes()
 assert fs.exists('bcm2710-rpi-zero-2-w.dtb')
 assert 'arm_64bit=1' in fs.readtext('config.txt')
P('outputs/COTO-setup.txt').write_text('COTO-SETUP\nWi-Fi password: '+key+'\nSafari: http://192.168.50.1\nKeep this file and the image private. Use this image on one Pi only.\n')
out.with_suffix('.sha256').write_text(sha(out)+'  '+out.name+'\n')
print('IMAGE OK',out.stat().st_size)
if '--reconcile' in sys.argv:
 subprocess.run([sys.executable,'work/reconcile.py'],check=True)
