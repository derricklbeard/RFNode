"""COTO bench installer. No radio, public listener or VPN is activated."""
from pathlib import Path as P
import hashlib, os, platform, re, shutil, subprocess as sp, sys, tempfile

HERE = P(__file__).resolve().parent
ROOT = P('/opt/k6spx-coto/bench1')
SHA = '9774ac1278fd70f2b211b1a1063b43de410a50bea40b6d1b592421e0be194d63'
def run(*args):
    print('+', *map(str,args), flush=True)
    sp.run(args, check=True)

def read(*args):
    try:
        return sp.run(args, stdout=sp.PIPE, stderr=sp.DEVNULL, text=True,
                      timeout=20).stdout.strip()
    except (OSError, sp.TimeoutExpired):
        return ''

def check():
    arch = read('dpkg','--print-architecture')
    release = platform.freedesktop_os_release() if P('/etc/os-release').exists() else {}
    model = P('/proc/device-tree/model')
    print('Model:', model.read_text().strip('\0') if model.exists() else 'unknown')
    print('OS:',release.get('PRETTY_NAME'),'userland:',arch,'kernel:',platform.machine())
    print('SPI:',[p.name for p in P('/dev').glob('spidev*')])
    print('Audio:', P('/proc/asound/cards').read_text() if P('/proc/asound/cards').exists() else 'unavailable')
    print('USB HID:',[p.name for p in P('/dev').glob('hidraw*')])
    print('NetworkManager:',read('systemctl','is-active','NetworkManager'))
    print('Timezone:',read('timedatectl','show','-p','Timezone','--value'))
    print('Free MiB:',shutil.disk_usage(HERE).free//1048576)
    for pkg in ['direwolf','linbpq','nftables','wireguard-tools']:
        print(pkg,read('dpkg-query','-W','-f='+'$'+'{Status} $'+'{Version}',pkg) or 'absent')
    return arch=='arm64' and release.get('VERSION_CODENAME')=='trixie' and platform.machine()=='aarch64'

def validate(data):
    if data[:6]!=b'\x7fELF\x02\x01' or data[18:20]!=b'\xb7\x00' or hashlib.sha256(data).hexdigest()!=SHA:
        raise ValueError('Unexpected LinBPQ binary. Stop and review the upstream release.')

def verify_stage(directory):
    validate((directory/'linbpq').read_bytes())
    if not os.access(directory/'linbpq',os.X_OK):
        raise ValueError('LinBPQ is not executable')
    for name in ('bpq32.cfg','probe.py'):
        if (directory/name).read_bytes()!=(HERE/name).read_bytes():
            raise ValueError('Incomplete bench file: '+name)

def install():
    if not check() or os.geteuid()!=0:
        sys.exit('Requires sudo and Trixie ARM64. Keep the working display installation intact.')
    marker=HERE/'.coto-base-owner'
    owned=marker.is_file() and marker.read_text()==SHA
    if ROOT.exists():
        if not owned:sys.exit('Bench directory already exists. No overwrite.')
        verify_stage(ROOT)
        return
    if any(read('systemctl','is-active',u)=='active' for u in ['direwolf','linbpq']) or any(read('pgrep','-x',u) for u in ['direwolf','linbpq','pilinbpq64']):
        sys.exit('Existing packet service detected. No changes made.')
    if not owned and 'install ok installed' in read('dpkg-query','-W','-f='+'$'+'{Status}','direwolf'):
        sys.exit('Existing Dire Wolf installation. Preserve it and review before migration.')
    with (HERE/'pilinbpq64').open('rb') as response:
        data=response.read(10000000)
    validate(data)
    with tempfile.TemporaryDirectory() as d:
        os.chmod(d,0o755)
        src=P(d)/'coto.list'
        src.write_text('deb [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg] https://deb.debian.org/debian trixie-backports main\n')
        parts=P(d)/'sources'
        parts.mkdir()
        for item in P('/etc/apt/sources.list.d').glob('*'):
            if item.suffix in ('.list','.sources'):
                (parts/item.name).symlink_to(item)
        (parts/'coto-bench-backports.list').symlink_to(src)
        apt=['apt-get','-o','Dir::Etc::sourceparts='+str(parts)]
        run(*apt,'update')
        packages=['direwolf/trixie-backports','alsa-utils','wireguard-tools','nftables','libdbus-1-3','zlib1g']
        install_cmd=apt+['--no-install-recommends','--no-remove','install',*packages]
        run(*install_cmd,'--simulate')
        if not owned:
            # Root-only image directory. Claim this exact build before any
            # packages are installed, never infer ownership from dpkg alone.
            tmp=marker.with_suffix('.next')
            tmp.write_text(SHA)
            tmp.replace(marker)
            os.sync()
        run('systemctl','mask','direwolf.service')
        run(*install_cmd)
    ROOT.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT.parent,prefix='.bench-') as folder:
        stage=P(folder)/'bench1'
        stage.mkdir()
        (stage/'linbpq').write_bytes(data)
        (stage/'linbpq').chmod(0o755)
        for f in ['bpq32.cfg','probe.py']:
            shutil.copyfile(HERE/f,stage/f)
            (stage/f).chmod(0o644)
        stage.chmod(0o755)
        verify_stage(stage)
        os.sync()
        stage.rename(ROOT)
    print('Staged in',ROOT,'- vendor direwolf.service masked. No services started.')
    print('Dire Wolf:',read('dpkg-query','-W','direwolf'))
    print('LinBPQ dependencies:',read('ldd',str(ROOT/'linbpq')))

def bench():
    if os.geteuid()!=0 or not ROOT.exists():
        sys.exit('Install the bench package first, then use sudo for bench.')
    validate((ROOT/'linbpq').read_bytes())
    run('systemd-run','--unit=coto-bench','--wait','--collect','--pipe',
        '-p','RuntimeDirectory=coto-bench','-p','DynamicUser=yes','-p','PrivateNetwork=yes',
        '-p','PrivateDevices=yes','-p','ProtectHome=yes','-p','ProtectSystem=strict',
        '-p','NoNewPrivileges=yes','-p','RuntimeMaxSec=60','-p','WorkingDirectory=/run/coto-bench',
        '/usr/bin/python3','-B',str(ROOT/'probe.py'))

if __name__=='__main__':
    action=sys.argv[1:] or ['check']
    if action==['check']:
        print('OS eligible for bench install:',check())
    elif action==['install']:
        install()
    elif action==['bench']:
        bench()
    else:
        sys.exit('Usage: python3 build.py [check|install|bench]')
