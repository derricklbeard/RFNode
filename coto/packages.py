"""Record installed package versions once, separately from bundled files."""
from pathlib import Path
import os, subprocess, tempfile

QUERY=['dpkg-query','-W',r'-f=${db:Status-Status}\t${Package}\t${Architecture}\t${Version}\n']
REQUIRED=set('direwolf alsa-utils wireguard-tools nftables libdbus-1-3 zlib1g nginx libfftw3-single3 libpulse0 avahi-utils socat iw'.split())
PATH=Path('/var/lib/coto-packages.tsv')

def inventory(raw):
    rows=[]
    for line in raw.splitlines():
        status,name,arch,version=line.split('\t')
        if status=='installed':rows.append((name,arch,version))
    missing=REQUIRED-{n for n,a,v in rows if a in ('arm64','all')}
    if missing:raise ValueError('Missing required packages: '+', '.join(sorted(missing)))
    return ''.join('\t'.join(row)+'\n' for row in sorted(rows))

def drift(saved,current):
    def parse(text):
        rows={}
        for line in text.splitlines():
            name,arch,version=line.split('\t')
            rows[name+':'+arch]=version
        return rows
    old,new=parse(saved),parse(current)
    return {name:(old.get(name),new.get(name)) for name in sorted(old.keys()|new.keys())
            if old.get(name)!=new.get(name)}

def record(path=PATH):
    data=inventory(subprocess.check_output(QUERY,text=True))
    with tempfile.NamedTemporaryFile(dir=path.parent,mode='w',delete=False) as f:
        tmp=Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            tmp.replace(path)
        finally:tmp.unlink(missing_ok=True)

if __name__=='__main__':record()
