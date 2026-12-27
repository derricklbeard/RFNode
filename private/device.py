"""Issue an iOS profile into a short-lived, authenticated LAN download."""
import base64
import grp
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

def publish(directory,name,gid,content):
    # Schedule expiry before publishing. A previous timer must never delete a reissue.
    with tempfile.NamedTemporaryFile(dir=directory,delete=False) as f:
        temp=Path(f.name)
        dest=directory/(name+'-'+temp.name+'.mobileconfig')
        try:
            f.write(content)
            f.flush()
            os.fchown(f.fileno(),0,gid)
            os.fchmod(f.fileno(),0o640)
            f.close()
            subprocess.run(['systemd-run','--quiet','--collect','--on-active=10m','/usr/bin/rm','-f',str(dest)],check=True)
            temp.replace(dest)
        finally:
            temp.unlink(missing_ok=True)
    return dest

if __name__=='__main__':
    name=sys.argv[1]
    if not re.fullmatch('[A-Za-z0-9_-]{1,32}',name):sys.exit('Invalid device name')
    directory=Path('/run/coto-enroll')
    directory.mkdir(mode=0o750,exist_ok=True)
    gid=grp.getgrnam('www-data').gr_gid
    os.chown(directory,0,gid)
    result=subprocess.run(['/usr/bin/python3','/usr/local/lib/coto/safari.py','enroll',name],stdout=subprocess.PIPE,check=True)
    dest=publish(directory,name,gid,base64.b64decode(result.stdout.strip(),validate=True))
    print('Open https://'+os.uname().nodename+'.local/enroll/'+dest.name+' in Safari on your home Wi-Fi within 10 minutes.')
