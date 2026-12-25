# Sent over the authenticated SSH connection with build and expected supplied by reconcile.py.
import hashlib,json,os,time,tempfile
from pathlib import Path
def record(build,expected,root):
    marker=root/'var/lib/coto-release.json'
    installed=int((root/'opt/coto/BUILD').read_text().strip())
    if not expected or installed<=0 or build<installed:
        raise ValueError('Invalid release or installation number')
    if marker.exists():
        previous=json.loads(marker.read_text())
        if previous['installed']!=installed or previous['software']>build:
            raise ValueError('Release downgrade or changed installation marker')
    for path,want in expected.items():
        with (root/path.lstrip('/')).open('rb') as f:
            if hashlib.file_digest(f,'sha256').hexdigest()!=want:
                raise ValueError('Changed during reconciliation: '+path)
    with tempfile.NamedTemporaryFile(dir=marker.parent,mode='w',delete=False) as tmp:
        json.dump(dict(installed=installed,software=build,checked=int(time.time())),tmp)
        tmp.flush()
        os.chmod(tmp.name,0o644)
        os.fsync(tmp.fileno())
    os.replace(tmp.name,marker)
if __name__=='__main__':
    record(build,expected,Path('/'))
