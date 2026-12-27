"""Local sysop tool for issuing and revoking COTO Safari identities."""
import base64
import fcntl
import json
import os
import plistlib
import re
import secrets
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

ROOT=Path('/etc/coto-safari')
PUBLIC=Path('/etc/coto-address').read_text().strip() if Path('/etc/coto-address').exists() else '127.0.0.1'
def openssl(*args,stdin=None):
    return subprocess.run(['openssl',*map(str,args)],input=stdin,stdout=subprocess.PIPE,check=True).stdout

def authority(directory,cn):
    openssl('req','-new','-newkey','ec','-pkeyopt','ec_paramgen_curve:prime256v1','-nodes','-x509',
            '-sha256','-days','1825','-subj','/CN='+cn,'-keyout',directory/'ca.key','-out',directory/'ca.pem',
            '-addext','basicConstraints=critical,CA:TRUE,pathlen:0','-addext','keyUsage=critical,keyCertSign,cRLSign')

def issue(directory,identity,kind,work):
    key,csr,cert=work/'leaf.key',work/'leaf.csr',work/'leaf.pem'
    openssl('req','-new','-newkey','rsa:2048','-nodes','-sha256','-subj','/CN='+identity,'-keyout',key,'-out',csr)
    ext='basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage='+kind+'\n'
    if kind=='serverAuth':ext+='subjectAltName=IP:'+identity+'\n'
    (work/'ext').write_text(ext)
    serial=secrets.token_hex(16).upper().lstrip('0') or '1'
    if len(serial)%2:serial='0'+serial
    openssl('x509','-req','-in',csr,'-CA',directory/'ca.pem','-CAkey',directory/'ca.key','-set_serial','0x'+serial,
            '-sha256','-days','365','-extfile',work/'ext','-out',cert)
    return openssl('x509','-in',cert,'-noout','-serial').decode().strip().split('=')[1].upper()

def atomic(path,data,mode=0o600):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        try:
            f.write(data)
            f.flush()
            os.fchmod(f.fileno(),mode)
            f.close()
            os.replace(f.name,path)
        finally:
            Path(f.name).unlink(missing_ok=True)

def initialize():
    for name in ['server','client']:
        d=ROOT/name
        if not d.exists():
            with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
                stage=Path(tmp)/name
                stage.mkdir()
                authority(stage,'COTO '+name+' CA '+secrets.token_hex(8))
                stage.rename(d)
    srv=ROOT/'server'
    if not (srv/'leaf.pem').exists():
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            w=Path(tmp)
            issue(srv,PUBLIC,'serverAuth',w)
            for n in ['leaf.key','leaf.pem']:atomic(srv/n,(w/n).read_bytes())
    if not (ROOT/'allowed.map').exists():atomic(ROOT/'allowed.map',b'')

def payload(t,label,content):
    ident=str(uuid.uuid4())
    return dict(PayloadType=t,PayloadDisplayName=label,PayloadIdentifier='net.coto.'+ident,
                PayloadUUID=ident.upper(),PayloadVersion=1,PayloadContent=content)

def device_map(devices):
    if not isinstance(devices,dict) or not all(
            re.fullmatch('[A-Za-z0-9_-]{1,32}',name) and isinstance(serial,str)
            and re.fullmatch('[0-9A-F]{2,40}',serial) for name,serial in devices.items()):
        raise ValueError('Invalid device registry.')
    if len(set(devices.values()))!=len(devices):raise ValueError('Duplicate certificate serial.')
    return ''.join(serial+' 1;\n' for serial in devices.values()).encode()

def read_devices():
    db=ROOT/'devices.json'
    devices=json.loads(db.read_bytes()) if db.exists() else {}
    if sorted(device_map(devices).splitlines())!=sorted((ROOT/'allowed.map').read_bytes().splitlines()):
        raise ValueError('Device registry and enrollment map disagree. Check both before changing access.')
    return devices

def apply_devices(devices):
    # The caller holds the enrollment lock. Keep the previous files for rollback
    # until nginx has checked the map and the remote service has restarted.
    allow,db=ROOT/'allowed.map',ROOT/'devices.json'
    restart=['systemctl','restart','coto-safari']
    old_map=allow.read_bytes()
    old_db=db.read_bytes() if db.exists() else None
    committed=False
    atomic(allow,device_map(devices))
    try:
        subprocess.run(['nginx','-t','-c','/usr/local/lib/coto/safari-nginx.conf'],check=True)
        atomic(db,json.dumps(devices).encode())
        committed=True
        subprocess.run(restart,check=True)
    except Exception:
        atomic(allow,old_map)
        if committed:
            if old_db is None:db.unlink()
            else:atomic(db,old_db)
            subprocess.run(restart,check=True)
        raise

def main():
    os.umask(0o077)
    ROOT.mkdir(mode=0o700,exist_ok=True)
    with (ROOT/'lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        initialize()
        cmd=sys.argv[1]
        if cmd=='init':return
        devices=read_devices()
        if cmd=='list':
            print('\n'.join(sorted(devices)))
            return
        name=sys.argv[2]
        if not re.fullmatch('[A-Za-z0-9_-]{1,32}',name):raise ValueError('Invalid device name')
        if cmd=='revoke':
            if name not in devices:raise ValueError('Unknown device')
            del devices[name]
            apply_devices(devices)
            return
        if cmd!='enroll' or name in devices:raise ValueError('Use a new device name or revoke the existing device.')
        password=sys.stdin.buffer.readline(128).rstrip(b'\r\n')
        if not 12<=len(password)<=100:raise ValueError('Choose a 12 to 100 byte import password')
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            w=Path(tmp)
            devices[name]=issue(ROOT/'client',name,'clientAuth',w)
            bundle=openssl('pkcs12','-export','-inkey',w/'leaf.key','-in',w/'leaf.pem','-certfile',ROOT/'client'/'ca.pem','-name',name,'-passout','stdin',stdin=password+b'\n')
            ca=openssl('x509','-in',ROOT/'server'/'ca.pem','-outform','DER')
            profile=payload('Configuration','COTO '+name,[payload('com.apple.security.root','COTO dashboard CA',ca),payload('com.apple.security.pkcs12','COTO '+name+' identity',bundle)])
            apply_devices(devices)
            print(base64.b64encode(plistlib.dumps(profile)).decode())

if __name__=='__main__':main()
