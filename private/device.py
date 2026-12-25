"""Issue an iOS profile into a short-lived, authenticated LAN download."""
import base64
import grp
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
name=sys.argv[1]
if not re.fullmatch('[A-Za-z0-9_-]{1,32}',name):sys.exit('Invalid device name')
directory=Path('/run/coto-enroll')
directory.mkdir(mode=0o750,exist_ok=True)
gid=grp.getgrnam('www-data').gr_gid
os.chown(directory,0,gid)
result=subprocess.run(['/usr/bin/python3','/usr/local/lib/coto/safari.py','enroll',name],stdout=subprocess.PIPE,check=True)
dest=directory/(name+'.mobileconfig')
with tempfile.NamedTemporaryFile(dir=directory,delete=False) as f:
    f.write(base64.b64decode(result.stdout.strip(),validate=True))
    os.fchown(f.fileno(),0,gid)
    os.fchmod(f.fileno(),0o640)
Path(f.name).replace(dest)
subprocess.run(['systemd-run','--quiet','--collect','--on-active=10m','/usr/bin/rm','-f',str(dest)],check=True)
print('Open https://coto.local/enroll/'+dest.name+' in Safari on your home Wi-Fi within 10 minutes.')
