import json,shutil,time,subprocess
from pathlib import Path
def run(*args):
 return subprocess.run(args,capture_output=True,text=True,timeout=5).stdout.strip()
def up(name):
 return run('systemctl','is-active',name)=='active'
def release():
 # /opt/coto is root-only. Publish just the non-sensitive build metadata.
 try:
  meta=json.loads(Path('/var/lib/coto-release.json').read_text())
  if not all(type(meta.get(k)) is int and meta[k]>0 for k in ('software','installed','checked')):
   return {}
  return {k:meta[k] for k in ('software','installed','checked')}
 except (OSError,ValueError,AttributeError,TypeError):return {}
try:model=Path('/proc/device-tree/model').read_text().rstrip('\0').split(' Rev ')[0]
except OSError:model='Raspberry Pi'
import platform
arch=platform.machine()
if arch=='aarch64':arch='ARM64'
def ticks():
 with open('/proc/stat') as f:
  a=list(map(int,f.readline().split()[1:9]))
 # Guest time is already included in user and nice. Treat I/O wait as idle.
 return sum(a),a[3]+a[4]
def usage(previous,current):
 total=current[0]-previous[0]
 idle=current[1]-previous[1]
 return round(100*(total-idle)/total,1) if total>0 and 0<=idle<=total else None
import os
page_kib=os.sysconf('SC_PAGE_SIZE')//1024

def read_tasks():
 # Only expose the kernel task name and service, never arguments or environment.
 tasks={}
 with os.scandir('/proc') as entries:
  for entry in entries:
   if not entry.name.isdecimal():continue
   try:
    with open(entry.path+'/stat',errors='replace') as f:line=f.read()
    end=line.rindex(')')
    fields=line[end+2:].split()
    key=(int(entry.name),int(fields[19])) # start ticks distinguish reused PIDs
    name=line[line.index('(')+1:end]
    kernel=bool(int(fields[6]) & 0x200000)
    service=''
    pages=max(0,int(fields[21]))
    if not kernel:
     try:
      with open(entry.path+'/statm') as f:pages=int(f.read().split()[1])
      with open(entry.path+'/cgroup',errors='replace') as f:
       service=next((v[:-8] for v in f.read().strip().split('/') if v.endswith('.service')),'')
     except OSError:pass
    tasks[key]=(name,service,kernel,int(fields[11])+int(fields[12]),pages*page_kib)
   except (OSError,IndexError,ValueError):continue # process exited during the sample
 return tasks

def net_counts():
 result={}
 try:
  with open('/proc/net/dev') as f:
   for line in f:
    if ':' not in line:continue
    name,counters=line.rsplit(':',1)
    fields=counters.split()
    result[name.strip()]=(int(fields[0]),int(fields[8]))
 except (OSError,ValueError,IndexError):pass
 return result

import ctypes as ct

# Request only the two unsigned 64-bit counters over the local system bus.
# A full systemctl show would collect hundreds of unused properties per service.
def ip_counters(units):
 result={}
 if not units:return result
 try:
  lib=ct.CDLL('libsystemd.so.0')
  bus=ct.c_void_p()
  lib.sd_bus_open_system.argtypes=[ct.POINTER(ct.c_void_p)]
  lib.sd_bus_unref.argtypes=[ct.c_void_p]
  lib.sd_bus_unref.restype=ct.c_void_p
  lib.sd_bus_get_property_trivial.argtypes=[ct.c_void_p,ct.c_char_p,ct.c_char_p,ct.c_char_p,ct.c_char_p,ct.c_void_p,ct.c_char,ct.POINTER(ct.c_uint64)]
  lib.sd_bus_set_method_call_timeout.argtypes=[ct.c_void_p,ct.c_uint64]
  if lib.sd_bus_open_system(ct.byref(bus))<0:return result
  try:
   lib.sd_bus_set_method_call_timeout(bus,200000)
   end=time.monotonic()+.5
   for unit in units:
    path=b'/org/freedesktop/systemd1/unit/'+(unit+'.service').replace('-','_2d').replace('.','_2e').encode()
    counts=[]
    for prop in (b'IPIngressBytes',b'IPEgressBytes'):
     if time.monotonic()>end:return result
     n=ct.c_uint64()
     rc=lib.sd_bus_get_property_trivial(bus,b'org.freedesktop.systemd1',path,b'org.freedesktop.systemd1.Service',prop,None,b't',ct.byref(n))
     if rc<0 or n.value==2**64-1:break
     counts.append(n.value)
    if len(counts)==2:result[unit]=tuple(counts)
  finally:lib.sd_bus_unref(bus)
 except (AttributeError,OSError):pass
 return result


tracked=Path(__file__).with_name('ip-services').read_text().split()
def sample():
 start=time.monotonic()
 total=ticks()[0]
 links=net_counts()
 tasks=read_tasks()
 active={v[1] for v in tasks.values()}
 ips=ip_counters([u for u in tracked if u in active])
 return start,total,links,tasks,ips

def rates(current,previous,elapsed):
 result=[]
 for name,(rx,tx) in current.items():
  old=previous.get(name)
  def rate(value,index):
   if old and value>=old[index] and elapsed>0:return round(8*(value-old[index])/elapsed)
  result.append(dict(name=name,rx=rate(rx,0),tx=rate(tx,1)))
 return result

def activity(before,after):
 then,prior,oldnet,oldtasks,oldips=before
 now,total,net,tasks,ips=after
 elapsed=now-then
 rows=[]
 for key,(name,unit,kernel,cpu,kib) in tasks.items():
  last=oldtasks.get(key)
  percent=None
  if last and cpu>=last[3] and total>prior:
   percent=round(100*(cpu-last[3])/(total-prior),2)
  rows.append(dict(pid=key[0],name=name,unit=unit,kernel=kernel,cpu=percent,kib=kib))
 # Discard the first interval after a service is replaced, even if its new
 # counters already exceed the last reading. PID start ticks guard against reuse.
 continuing={t[1] for k,t in tasks.items() if k in oldtasks and oldtasks[k][1]==t[1]}
 services=rates(ips,{k:v for k,v in oldips.items() if k in continuing},elapsed)
 return dict(tasks=rows,links=rates(net,oldnet,elapsed),services=services,stamp=int(time.time()))

previous=ticks()
last_sample=sample()
time.sleep(1)
next_check=0
while True:
 if time.monotonic()>=next_check:
  services=dict(node=up('linbpq'),clock=run('timedatectl','show','-p','NTPSynchronized','--value')=='yes',guard=up('coto-guard'))
  radio=up('coto-radio')
  next_check=time.monotonic()+14
 cycle_start=time.monotonic()
 current=ticks()
 percent=usage(previous,current)
 previous=current
 mem={s.split(':')[0]:int(s.split()[1]) for s in Path('/proc/meminfo').read_text().splitlines()}
 status=dict(**services,release=release(),model=model,arch=arch,cpu_percent=percent,temp=round(int(Path('/sys/class/thermal/thermal_zone0/temp').read_text())/1000,1),uptime=int(float(Path('/proc/uptime').read_text().split()[0])),memory=round((mem['MemTotal']-mem['MemAvailable'])/1024),total=round(mem['MemTotal']/1024),free=round(shutil.disk_usage('/').free/2**30,1),stamp=int(time.time()))
 try: status['interface']=Path('/run/coto-radio/interface').read_text()
 except OSError: status['interface']='Radio worker starting'
 try: status['ports']=json.loads(Path('/run/coto-radio/ports.json').read_text())
 except (OSError,ValueError):status['ports']={}
 status['radio']=radio and ' / adapter running' in status['interface']
 try:
  link=json.loads(Path('/run/coto-link.json').read_text())
  if time.monotonic()-link['stamp']<90:status['link']=link
 except (OSError,ValueError,TypeError,KeyError):pass
 try:
  usage_info=json.loads(Path('/run/coto-meter/usage.json').read_bytes())
  if abs(time.time()-usage_info['stamp'])<20:status['usage']=usage_info
 except (OSError,ValueError,KeyError,TypeError):pass
 tmp=Path('/run/coto-status/tmp')
 tmp.write_text(json.dumps(status))
 tmp.replace('/run/coto-status/status.json')
 try:
  current_sample=sample()
  report=activity(last_sample,current_sample)
  last_sample=current_sample
  report.update(cpu=percent,memory=status['memory'],total=status['total'])
  try:
   traffic=json.loads(Path('/run/coto-meter/rates.json').read_bytes())
   if abs(time.time()-traffic['stamp'])<20:report['rates']=traffic['rates']
  except (OSError,ValueError,KeyError,TypeError):pass
  tmp.write_text(json.dumps(report,separators=(',',':')))
  tmp.replace('/run/coto-status/processes.json')
 except (OSError,ValueError,IndexError):pass
 time.sleep(max(.5,5-(time.monotonic()-cycle_start)))
