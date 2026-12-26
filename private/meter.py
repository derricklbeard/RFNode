"""COTO IP meter. Kernel counters only. No packet content or peer addresses."""
import json,os,sys,time,signal,calendar,datetime as dt,subprocess as sp,ipaddress,ctypes as ct
from pathlib import Path as P
HERE=P(__file__).resolve().parent
UNITS=(HERE/'ip-services').read_text().split()
STORE=P('/var/lib/coto-meter/history.json')
PUBLIC=P('/run/coto-meter')
CONFIG=P('/var/lib/coto-usage/settings.json')
DEFAULT=dict(ssids=[],limit=None,day=None,warn=80,mode='auto')
BUCKET=300
def atomic(path,data,mode=0o600):
 temp=path.with_suffix('.next')
 with temp.open('w') as f:
  os.fchmod(f.fileno(),mode)
  json.dump(data,f,separators=(',',':'))
  if path.parent!=PUBLIC:
   f.flush()
   os.fsync(f.fileno())
 os.replace(temp,path)

def validated(conf):
 if type(conf)!=dict or set(conf)!=set(DEFAULT):raise ValueError()
 names=conf['ssids']
 if type(names)!=list or len(names)>24 or any(type(n)!=str or not 1<=len(n.encode())<=32 or not n.isprintable() for n in names) or len(set(names))!=len(names):raise ValueError()
 limit,day,warn=conf['limit'],conf['day'],conf['warn']
 if limit is not None and (type(limit) not in (int,float) or not .001<=limit<=100000):raise ValueError()
 if day is not None and (type(day)!=int or not 1<=day<=31):raise ValueError()
 if type(warn)!=int or not 1<=warn<=100 or conf['mode'] not in ('auto','on','off'):raise ValueError()
 return conf

def config():
 try:return validated(json.loads(CONFIG.read_bytes()))
 except FileNotFoundError:return DEFAULT.copy()

def network():
 # Neither the SSID nor browser input is interpolated into nft rules.
 raw=sp.run(['/usr/sbin/iw','dev','wlan0','link'],capture_output=True,timeout=3).stdout
 name=next((s.split(b'SSID: ',1)[1].decode('utf8','replace') for s in raw.splitlines() if s.lstrip().startswith(b'SSID: ')),'')
 local={4:['0.0.0.0/8','10.0.0.0/8','100.64.0.0/10','127.0.0.0/8','169.254.0.0/16','172.16.0.0/12','192.168.0.0/16','224.0.0.0/3'],6:['::/128','::1/128','fe80::/10','fc00::/7','ff00::/8']}
 for link in json.loads(sp.check_output(['/usr/bin/ip','-j','addr','show','dev','wlan0'],timeout=3)):
  for a in link.get('addr_info',[]):
   net=ipaddress.ip_network((a['local'],a['prefixlen']),strict=False)
   if net.prefixlen:local[net.version].append(str(net))
 return name,{k:', '.join(map(str,ipaddress.collapse_addresses(map(ipaddress.ip_network,v)))) for k,v in local.items()}

def fingerprint():
 iface=P('/sys/class/net/wlan0')
 try:
  item=P('/run/NetworkManager/devices')/(iface/'ifindex').read_text().strip()
  return ((iface/'carrier_changes').read_text(),item.stat().st_mtime_ns)
 except OSError:return None

def groups():
 result={}
 for i,unit in enumerate(UNITS):
  try:result[i]=(P('/sys/fs/cgroup/system.slice')/(unit+'.service')).stat().st_ino
  except OSError:pass
 return result

def rules(local,units,initialize=False):
 # Separate table, accept-only observation hooks. Named counters survive chain refreshes.
 t='inet coto_meter'
 cmds=[]
 if initialize:
  cmds+=['add table '+t,'delete table '+t,'add table '+t]
  for name in ['wan_rx','wan_tx']+[f'{kind}_{i}_{way}' for i in range(len(UNITS)) for kind in ['wan','lan','host'] for way in ['rx','tx']]:
   cmds.append(f'add counter {t} {name}')
 for way,iface,addr,outer,inner,order in [('rx','iifname','saddr','prerouting','input',-155),('tx','oifname','daddr','postrouting','output',110)]:
  for chain,hook,prio in [('edge',outer,order),('app',inner,-10 if way=='rx' else 15),('wan',None,0),('lan',None,0),('host',None,0)]:
   chain+='_'+way
   cmds.append(('add' if initialize else 'flush')+f' chain {t} {chain}'+(' { type filter hook '+hook+' priority '+str(prio)+'; policy accept; }' if initialize and hook else ''))
  edge=f'add rule {t} edge_{way} '
  app=f'add rule {t} app_{way} '
  cmds.append(edge+iface+' != "wlan0" return')
  cmds.append(app+iface+f' "lo" goto host_{way}')
  cmds.append(app+iface+' { "wg44", "wg0" } goto wan_'+way)
  cmds.append(app+iface+' != "wlan0" return')
  for family,token in [(4,'ip'),(6,'ip6')]:
   test=token+' '+addr+' { '+local[family]+' } '
   cmds+=[edge+test+'return',app+test+'goto lan_'+way]
  cmds+=[edge+'counter name wan_'+way,app+'goto wan_'+way]
  for kind in ('wan','lan','host'):
   for i in units:
    cmds.append(f'add rule {t} {kind}_{way} socket cgroupv2 level 2 "system.slice/{UNITS[i]}.service" counter name {kind}_{i}_{way} return')
 return '\n'.join(cmds)+'\n'

def install(text):
 sp.run(['/usr/sbin/nft','-f','-'],input=text.encode(),check=True,timeout=5)

class Counters:
 def __init__(self):
  lib=self.lib=ct.CDLL('libnftables.so.1')
  lib.nft_ctx_new.argtypes=[ct.c_uint]
  lib.nft_ctx_new.restype=ct.c_void_p
  for method in ['nft_ctx_buffer_output','nft_ctx_get_output_buffer','nft_ctx_output_get_flags','nft_ctx_free']:
   getattr(lib,method).argtypes=[ct.c_void_p]
  lib.nft_ctx_get_output_buffer.restype=ct.c_char_p
  lib.nft_ctx_output_set_flags.argtypes=[ct.c_void_p,ct.c_uint]
  lib.nft_run_cmd_from_buffer.argtypes=[ct.c_void_p,ct.c_char_p]
 def read(self):
  lib=self.lib
  ctx=lib.nft_ctx_new(0)
  if not ctx:raise OSError('nft init')
  try:
   lib.nft_ctx_buffer_output(ctx)
   lib.nft_ctx_output_set_flags(ctx,lib.nft_ctx_output_get_flags(ctx)|16)
   if lib.nft_run_cmd_from_buffer(ctx,b'list counters table inet coto_meter\n'):raise OSError('meter missing')
   parsed=json.loads(lib.nft_ctx_get_output_buffer(ctx))
   values={c['name']:c['bytes'] for r in parsed['nftables'] if (c:=r.get('counter'))}
   if 'wan_rx' not in values or 'wan_tx' not in values:raise ValueError('counter data unavailable')
   return values
  finally:lib.nft_ctx_free(ctx)


def cycle(now,day):
 def boundary(y,m):
  y,m=divmod(y*12+m-1,12)
  return dt.datetime(y,m+1,min(day,calendar.monthrange(y,m+1)[1]))
 first=boundary(now.year,now.month)
 if now<first:first=boundary(now.year,now.month-1)
 return first,boundary(first.year,first.month+1)

def history(now):
 return dict(since=now,days={},recent={})

def changes(previous,current):
 # After a reset, count the bytes already seen since zero. A new counter
 # has no baseline, so do not charge its entire lifetime total.
 delta={}
 for key,value in current.items():
  old=previous.get(key,value)
  delta[key]=value-old if value>=old else value
 return delta

def persist(h,boot,when,cell,current):
 # Replace the baseline and its matching totals together. No SSID or peer data.
 values={k:v for k,v in current.items() if k.startswith('wan_')}
 atomic(STORE,dict(h,cursor=dict(boot=boot,stamp=when,cell=cell,values=values)))

def record(h,start,end,delta,cell):
 rx,tx=delta['wan_rx'],delta['wan_tx']
 apps={name:delta.get(f'wan_{i}_rx',0)+delta.get(f'wan_{i}_tx',0) for i,name in enumerate(UNITS)} if cell else {}
 # Split a sample crossing local midnight in proportion to elapsed time.
 # Keep integer remainders in the new day so byte totals are conserved.
 midnight=dt.datetime.fromtimestamp(end).replace(hour=0,minute=0,second=0,microsecond=0).timestamp()
 if start<midnight<=end:
  fraction=(midnight-start)/(end-start)
  old_rx,old_tx=round(rx*fraction),round(tx*fraction)
  old_apps={k:round(v*fraction) for k,v in apps.items()}
  account(h,midnight-1,old_rx,old_tx,cell,old_apps)
  rx-=old_rx
  tx-=old_tx
  apps={k:v-old_apps[k] for k,v in apps.items()}
 account(h,end,rx,tx,cell,apps)

def resume(h,boot,now,cell,current):
 cursor=h.pop('cursor',None)
 if not cursor or cursor['boot']!=boot or cursor['stamp']>now:return
 record(h,cursor['stamp'],now,changes(cursor['values'],current),cell or cursor['cell'])

def account(h,when,rx,tx,metered,by_app):
 day=dt.date.fromtimestamp(when)
 stamp=day.isoformat()
 key=str(int(when)//BUCKET*BUCKET)
 record=h['days'].setdefault(stamp,{'all':0,'cell':0,'apps':{}})
 recent=h['recent'].setdefault(key,{'all':0,'cell':0})
 for kind in (['all','cell'] if metered else ['all']):
  record[kind]+=rx+tx
  recent[kind]+=rx+tx
 if metered:
  for app,n in by_app.items():
   if n:record['apps'][app]=record['apps'].get(app,0)+n
 if len(h['recent'])>289:h['recent']={k:v for k,v in h['recent'].items() if int(k)>when-86400}
 if len(h['days'])>65:h['days']={k:v for k,v in h['days'].items() if k>=(day-dt.timedelta(days=63)).isoformat()}

def totals(h,when,conf):
 today=dt.date.fromtimestamp(when).isoformat()
 out={'since':h['since'],'apps':{}}
 for k in ('all','cell'):
  out[k]=dict(today=h['days'].get(today,{}).get(k,0),
              rolling=sum(v[k] for t,v in h['recent'].items() if int(t)>when-86400))
 if conf['day'] is not None:
  first,last=cycle(dt.datetime.fromtimestamp(when),conf['day'])
  start=first.date().isoformat()
  out.update(start=start,end=last.date().isoformat(),partial=h['since']>first.timestamp())
  usage=0
  for date,v in h['days'].items():
   if start<=date<=today:
    usage+=v['cell']
    for app,n in v['apps'].items():out['apps'][app]=out['apps'].get(app,0)+n
  out['used']=usage
  if conf['limit'] is not None:
   cap=round(conf['limit']*1e9)
   out.update(remaining=max(0,cap-usage),percent=100*usage/cap)
  elapsed=when-max(first.timestamp(),h['since'])
  if elapsed>=3600:out['projection']=round(usage+(last.timestamp()-when)*usage/elapsed)
 return out

def service_rates(delta,elapsed,active):
 rates={}
 for group in ['host','lan','wan']:
  rates[group]=[dict(name=UNITS[i],rx=round(delta[f'{group}_{i}_rx']*8/elapsed),tx=round(delta[f'{group}_{i}_tx']*8/elapsed)) for i in active]
 return rates

def run():
 signal.signal(signal.SIGTERM,lambda *_:sys.exit(0))
 h=json.loads(STORE.read_bytes()) if STORE.exists() else None
 counters=Counters()
 stamp=fingerprint()
 ssid,local=network()
 units=groups()
 settings=config()
 boot=P('/proc/sys/kernel/random/boot_id').read_text().strip()
 try:
  if sp.run(['nft','list','table','inet','coto_meter'],stdout=sp.DEVNULL,stderr=sp.DEVNULL).returncode:raise OSError()
  previous=counters.read()
  install(rules(local,units))
 except (OSError,ValueError):
  install(rules(local,units,True))
  previous=counters.read()
  if h:h.pop('cursor',None)
 sampled=time.time()
 cell=bool(ssid and ssid in settings['ssids'])
 last=time.monotonic()
 checkpoint=last
 recheck=last+60
 synced=P('/run/systemd/timesync/synchronized')
 clock=synced.exists()
 last_clock=0
 dirty=False
 try:
  while True:
   time.sleep(max(.1,last+5-time.monotonic()))
   mono=time.monotonic()
   now=time.time()
   if not clock and mono>=last_clock:
    clock=synced.exists() or sp.run(['timedatectl','show','-p','NTPSynchronized','--value'],capture_output=True,timeout=3).stdout.strip()==b'yes'
    last_clock=mono+30
   if h is None and clock:h=history(int(now))
   change=fingerprint()
   next_units=groups()
   if change!=stamp or mono>=recheck:
    next_name,next_local=network()
    recheck=mono+60
   else:next_name,next_local=ssid,local
   if next_units!=units or next_local!=local:
    try:install(rules(next_local,next_units))
    except sp.CalledProcessError:
     # A transient service may have exited during the cgroup lookup.
     next_units,next_local=units,local
   current=counters.read()
   elapsed=max(.1,mono-last)
   delta=changes(previous,current)
   last=mono
   current_config=config()
   switched=ssid!=next_name
   next_cell=bool(next_name and next_name in current_config['ssids'])
   metered=cell or (switched and next_cell)
   rx,tx=delta['wan_rx'],delta['wan_tx']
   if clock:
    if 'cursor' in h:resume(h,boot,sampled,cell,previous)
    record(h,max(sampled,h['since']),now,delta,metered)
    dirty=True
   previous=current
   sampled=now
   cell=next_cell
   if clock and (mono-checkpoint>=BUCKET or switched or current_config!=settings or not STORE.exists()):
    persist(h,boot,sampled,cell,current)
    checkpoint=mono
    dirty=False
   settings=current_config
   ssid,local,units,stamp=next_name,next_local,next_units,change
   low=settings['mode']=='on' or (settings['mode']=='auto' and cell)
   summary=dict(stamp=int(now),metered=cell,low=low,ready=clock,rx=round(rx*8/elapsed),tx=round(tx*8/elapsed),limit=settings['limit'],warn=settings['warn'])
   if clock:summary.update(totals(h,now,settings))
   atomic(PUBLIC/'usage.json',summary,0o644)
   atomic(PUBLIC/'rates.json',dict(stamp=int(now),rates=service_rates(delta,elapsed,units)),0o644)
   atomic(PUBLIC/'wifi.json',dict(stamp=int(now),ssid=ssid),0o640)
 finally:
  if h and dirty:persist(h,boot,sampled,cell,previous)

if __name__=='__main__':run()

