"""Exact private payload for the offline image builder and verifier."""
SOURCE=frozenset("""
activate44.sh
software.py
release.pub
coto-software.socket
coto-software.service
coto-update.service
coto-update-recovery.service
provision.py
coto-provision.service
coto-provision.socket
ardop-LICENSE
ardop.html
bpq32.cfg
community.py
coto-guard.service
coto-meter.service
coto-network.service
coto-password.service
coto-password.socket
coto-profiles.service
coto-radio.service
coto-safari.service
coto-status.service
coto-stream.js
coto-stream.service
coto-stream.socket
stream_gate.py
signin.html
coto-telnet.service
coto-telnet.socket
coto-telnet.sudoers
coto-usage.service
coto-usage.socket
coto-web.service
dashboard.html
device.py
direwolf.html
guard-install.sh
guard.nft
ip-accounting.conf
ip-services
linbpq.service
local-cert.sh
login.py
mercury-LICENSE
mercury-LICENSE-freedv
mercury.html
meter.py
network.html
network.py
nginx.conf
packet_monitor.py
ports.html
profiles.json
radio.html
radio_tests.py
radios.py
recovery.py
rx_meter.py
safari-nginx.conf
safari.py
scope.css
scope.js
scope-rates.json
session.js
setup.sh
station.py
status.py
telnet.html
telnet_users.py
usage_settings.py
vpn.sh
xara-select.html
""".split())
GENERATED={'status_colors.py','coto-bpq.js','coto-bpq.css','coto-xara.css','coto-relay.ttf'}
LOCAL={'ardopcf','mercury','scope_math.so','html.zip'}
ARCHIVE='xara-arm64.tgz'
XARA={'xara':'xara','LICENSE':'xara-LICENSE','README.md':'xara-README.md'}
DIRECT=SOURCE|GENERATED|LOCAL
PAYLOAD=DIRECT|set(XARA.values())

def check_inputs(directory,*,generated):
    required=SOURCE|LOCAL|{ARCHIVE}
    if generated:required=required|GENERATED
    present=set()
    for path in directory.iterdir():
        if path.is_symlink():raise ValueError('Unexpected link: '+path.name)
        if path.is_dir() and path.name=='__pycache__':continue
        if not path.is_file():raise ValueError('Unexpected build input: '+path.name)
        present.add(path.name)
    extra=present-required-GENERATED-{'scope_math.c'}
    if extra or required-present:
        raise ValueError(f'Unexpected files {sorted(extra)}, missing {sorted(required-present)}')
