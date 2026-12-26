"""Local Wi-Fi recovery for the COTO portal. No Internet probes or RF actions."""
import json, os, subprocess, time
from pathlib import Path

def run(*args):
    try:
        p=subprocess.run(args,capture_output=True,text=True,timeout=12)
        if p.returncode==0:return p.stdout.strip()
    except (OSError,subprocess.TimeoutExpired):
        pass
    print('Command failed:',args[0],args[1],flush=True)
    return None

def atomic(dest,content,mode=0o600):
    tmp=dest.with_suffix('.new')
    with tmp.open('w') as f:
        os.fchmod(f.fileno(),mode)
        f.write(content)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(dest)

def default_routes():
    # Build 29 uses the main table for Wi-Fi and activate44.sh installs a
    # separate default in table 44077. This lookup sends no network packets.
    raw=run('ip','-j','-N','-4','route','show','table','all','exact','default')
    try:
        rows=json.loads(raw)
        if not isinstance(rows,list):raise ValueError()
        routes=set()
        for row in rows:
            if not isinstance(row,dict) or row.get('dst') not in ('default','0.0.0.0/0'):
                raise ValueError()
            if str(row.get('type','unicast')) not in ('unicast','1'):continue
            if {'dead','linkdown'}.intersection(row.get('flags',[])):continue
            table=str(row.get('table',254))
            routes.add(('254' if table=='main' else table,row.get('dev')))
    except (TypeError,ValueError):
        return 'Unknown','Unknown'
    return ('Present' if ('254','wlan0') in routes else 'Missing',
            'Present' if ('44077','wg44') in routes else 'Missing')

def tunnel():
    if not Path('/etc/wireguard/wg44.conf').exists():return 'Unconfigured',None
    if not Path('/sys/class/net/wg44').exists():return 'Interface down',None
    raw=run('wg','show','wg44','latest-handshakes')
    stamps=[int(r.split()[-1]) for r in (raw or '').splitlines() if r.split() and r.split()[-1].isdigit()]
    last=max(stamps,default=0)
    age=int(time.time())-last
    if not last or age<0:return 'Waiting',None
    return ('Recent' if age<=240 else 'Stale'),age

class Health:
    def __init__(self,root=Path('/var/lib/coto-link'),status=Path('/run/coto-link.json')):
        root.mkdir(mode=0o700,exist_ok=True)
        self.status=status
        self.file=root/'history.json'
        self.lock=root/'reboot.lock'
        self.saved=root/'profile'
        try:self.history=json.loads(self.file.read_text())
        except (OSError,ValueError):self.history=[]
        self.clear()
        self.event('Wi-Fi monitor started')

    def clear(self):
        self.lost=self.since=None
        self.stage=self.next_try=self.next_check=0
        self.wg=None
        self.routes=(None,None)

    def event(self,message):
        print(message,flush=True)
        stamp=time.strftime('%Y-%m-%d %H:%M:%S %Z') if Path('/run/systemd/timesync/synchronized').exists() else 'Clock pending'
        self.history=([dict(at=stamp,detail=message)]+self.history)[:50]
        try:atomic(self.file,json.dumps(self.history))
        except OSError:print('Could not save network history',flush=True)

    def publish(self,wifi,wg,age=None,route=None,wg_route=None):
        data=dict(wifi=wifi,route=route,wg_route=wg_route,tunnel=wg,age=age,events=self.history[:12],
                  stamp=time.monotonic(),guard=self.lock.exists())
        try:atomic(self.status,json.dumps(data),0o644)
        except OSError:print('Could not publish network health',flush=True)

    def online(self,now):
        if self.since is None:
            if self.lost is not None:self.event('Wi-Fi restored after %ds'%int(now-self.lost))
            self.clear()
            self.since=now
            uid=run('nmcli','-g','GENERAL.CON-UUID','device','show','wlan0')
            if uid and len(uid)==36:
                try:
                    if not self.saved.exists() or self.saved.read_text()!=uid:atomic(self.saved,uid)
                except OSError:pass
            run('iw','dev','wlan0','set','power_save','off')
        if self.lock.exists() and now-self.since>=900:
            try:
                self.lock.unlink()
                self.event('Reboot guard reset after 15 minutes of stable Wi-Fi')
            except OSError:pass
            self.next_check=now
        if now<self.next_check:return
        self.next_check=now+30
        wg,age=tunnel()
        route,wg_route=default_routes()
        if wg in ('Unconfigured','Interface down'):wg_route=None
        for label,old,new in zip(('Wi-Fi','44Net'),self.routes,(route,wg_route)):
            if new and new!=old and (old or new!='Present'):
                self.event(label+' IPv4 default route / '+new)
        self.routes=route,wg_route
        if wg!=self.wg:
            if self.wg is not None or wg in ('Stale','Interface down'):self.event('44Net handshake / '+wg)
            self.wg=wg
        self.publish('Connected',wg,age,route,wg_route)

    def retry(self):
        # Let NetworkManager finish association and DHCP before requesting another activation.
        state=run('nmcli','-g','GENERAL.STATE','device','show','wlan0')
        if state and state.split()[0] in ('40','50','60','70','80','90'):return
        try:uid=self.saved.read_text().strip()
        except OSError:uid=''
        if uid and run('nmcli','-g','connection.type','connection','show','uuid',uid)=='802-11-wireless':
            run('nmcli','-w','0','connection','up','uuid',uid,'ifname','wlan0')
        else:run('nmcli','-w','0','device','connect','wlan0')

    def offline(self,now,installed,still_down):
        if self.lost is None:
            self.since=None
            self.lost=now
            self.stage=0
            self.next_try=now+30
            self.event('Wi-Fi lost carrier or IPv4 address')
        age=now-self.lost
        threshold=(30,120,300,600,None)[self.stage]
        due=threshold is not None and age>=threshold and (self.stage!=3 or installed)
        if (due or now>=self.next_try) and still_down():
            self.next_try=now+30
            if age>=600 and self.stage<4 and installed:
                self.stage=4
                if self.lock.exists():
                    self.event('Reboot guard active. Continuing Wi-Fi retries')
                else:
                    try:
                        with self.lock.open('x') as f:
                            f.write('Waiting for 15 minutes of stable Wi-Fi')
                            f.flush()
                            os.fsync(f.fileno())
                        os.sync()
                    except OSError:
                        self.event('Could not persist reboot guard. Reboot skipped')
                    else:
                        if still_down():
                            self.event('Wi-Fi unavailable for 10 minutes. Requesting reboot')
                            if run('systemctl','--no-block','reboot') is None:self.event('Reboot request failed')
            elif age>=300 and self.stage<3:
                self.stage=3
                self.event('Restarting NetworkManager')
                run('systemctl','--no-block','restart','NetworkManager.service')
            elif age>=120 and self.stage<2:
                self.stage=2
                self.event('Resetting wlan0 and requesting a fresh scan')
                run('ip','link','set','wlan0','down')
                run('ip','link','set','wlan0','up')
                run('nmcli','radio','wifi','on')
                run('nmcli','device','wifi','rescan','ifname','wlan0')
                self.next_try=now+8
            else:
                if not self.stage:
                    self.stage=1
                    self.event('Retrying saved Wi-Fi connection')
                if self.stage==4:self.next_try=now+60
                self.retry()
        self.publish('Offline','Wi-Fi down')
