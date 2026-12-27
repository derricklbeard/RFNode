"""Station identity is shared. RF services have stable LinBPQ slots."""
import json, re, socket, http.client, network
from pathlib import Path

DEFAULT = dict(xara_registered_call='',call='N0CALL',sysop='',grid='AA00aa',node_ssid=7,node_alias='COTO',
               bbs_ssid=1,bbs_alias='COTBBS',chat_ssid=4,chat_alias='COTCHT')
TIMES = dict(txdelay=300,persist=63,slottime=100,txtail=100)
PORT_DEFAULTS={f'port_name_{i}':name for i,name in enumerate(
    ('VARA HF','Telnet','AXUDP','VARA FM','Packet HF','Packet FM'),1)}
PORT_FORMATS={f'port_format_{i}':'auto' for i in range(1,7)}
DEFAULT.update(PORT_DEFAULTS)
DEFAULT.update(PORT_FORMATS)

# 'auto' and 'exact' retain the original settings in saved profiles and backups.
PORT_STYLES=('auto','exact','alias','frequency')
WITH_ALIAS=('auto','alias')
WITH_FREQUENCY=('auto','frequency')

def port_label(st,num,freq=''):
    # LinBPQ stores a fixed 30-byte ASCII ID. Never truncate the frequency.
    if num>6:
        row=st['extra_ports'][num-7]
        name,fmt=row['name'],row['format']
    else:name,fmt=st['port_name_'+str(num)],st['port_format_'+str(num)]
    label=st['node_alias']+' '+name if fmt in WITH_ALIAS else name
    if freq and fmt in WITH_FREQUENCY and num not in (2,3):
        full=label+' '+freq+' MHz'
        if len(full)<=30:return full
    return label

ROLES=('node','bbs','chat')
PAUSE=Path('/run/coto-profiles/applying')
ACK=Path('/run/coto-radio/paused')

MESSAGE = "{node_alias} - {node} | {grid}\nNode {node} | BBS {bbs} | CHAT {chat}\nEnter ? for help"
BEACON = dict(beacon_enabled='no',beacon_minutes=30,beacon_to='BEACON',beacon_path='',beacon_override='')
DEFAULT['beacon_message']=MESSAGE
from decimal import Decimal, ROUND_HALF_UP
MAP_DEFAULTS=dict(map_source='grid',map_precision=3,latitude='',longitude='',map_comment='')
DEFAULT.update(MAP_DEFAULTS)

def map_settings(data):
    m={k:data.get(k,v) for k,v in MAP_DEFAULTS.items()}
    if m['map_source'] not in ('grid','gps'):raise ValueError('Select a map location source.')
    m['map_precision']=number(m['map_precision'],3,5)
    for key,limit in [('latitude',90),('longitude',180)]:
        val=m[key]=str(m[key]).strip()
        if val and (not re.fullmatch(r'[+-]?[0-9]{1,3}(?:\.[0-9]{1,18})?',val) or abs(Decimal(val))>limit):
            raise ValueError('Check '+key+' in decimal degrees.')
    if bool(m['latitude'])!=bool(m['longitude']) or (m['map_source']=='gps' and not m['latitude']):
        raise ValueError('Enter both latitude and longitude.')
    comment=m['map_comment']
    if not isinstance(comment,str) or not re.fullmatch(r'[a-zA-Z0-9 .()+/_-]{0,80}',comment):
        raise ValueError('Use letters, numbers, spaces or . ( ) + / _ - for the map comment.')
    m['map_comment']=comment.strip()
    return m

def map_locator(st):
    if st['map_source']=='grid':return st['grid']
    step=Decimal(1).scaleb(-st['map_precision'])
    def rounded(key):
        n=Decimal(st[key]).quantize(step,rounding=ROUND_HALF_UP)
        return str(n if n else abs(n))
    return rounded('latitude')+', '+rounded('longitude')


def message(value):
    if not isinstance(value,str):raise ValueError('Enter a beacon message.')
    text=value.replace('\r\n','\n').strip()
    if not re.fullmatch(r'[\x20-\x7e\n]{1,256}',text):
        raise ValueError('Use 1 to 256 printable ASCII characters for the beacon.')
    if '<' in text or '>' in text:raise ValueError('Use plain text without angle brackets.')
    if re.search(r'[{}]',re.sub(r'\{(call|grid|node|bbs|chat|node_alias|bbs_alias|chat_alias)\}','',text)):
        raise ValueError('Unknown beacon placeholder. Check the names in braces.')
    return text

def expand(st,template):
    values={**st,**{role:address(st,role) for role in ROLES}}
    text=re.sub(r'\{(\w+)\}',lambda m:values[m[1]],message(template))
    if len(text.replace('\n','\r\n'))>256:
        raise ValueError('Shorten the beacon to 256 bytes including expanded callsigns and line breaks.')
    return text

def beacon(p):
    b={k:p.get(k,v) for k,v in BEACON.items()}
    if b['beacon_enabled'] not in ('yes','no'):raise ValueError('Select Yes or No for beaconing.')
    b['beacon_minutes']=number(b['beacon_minutes'],1,1440)
    def ax(value):
        v=value.strip().upper()
        if not re.fullmatch(r'[A-Z0-9]{1,6}(?:-(?:[0-9]|1[0-5]))?',v):
            raise ValueError('Check the destination and comma-separated digipeater callsigns.')
        return v
    b['beacon_to']=ax(b['beacon_to'])
    path=b['beacon_path'].strip()
    hops=[ax(hop) for hop in path.split(',')] if path else []
    if len(hops)>8 or len(','.join(hops))>50:raise ValueError('Use up to 8 hops and 50 path characters.')
    b['beacon_path']=','.join(hops)
    if b['beacon_override']:b['beacon_override']=message(b['beacon_override'])
    return b

def schedule(st,p):
    b=beacon(p)
    active=not is_arq(p) and p['mode']!='off' and not p.get('rx_only') and not p.get('setup') and b['beacon_enabled']=='yes'
    if not active:
        return dict(UIDEST='BEACON',FileName='',Message='',Digis='',Interval=0,SendFromFile=0)
    return dict(UIDEST=b['beacon_to'],FileName='',Message=expand(st,b['beacon_override'] or st['beacon_message']).replace('\n','\r\n'),
                Digis=b['beacon_path'],Interval=b['beacon_minutes'],SendFromFile=0)

def initial_ui(state):
    if state['active']!='Network only' or state['enabled'] or any(
            p.get('beacon_enabled','no')!='no' for p in state['profiles'].values()):
        raise ValueError('A fresh image must have all radios and beacons disabled.')
    return render_ui(None,settings(state))

def render_ui(raw,data):
    # UIUtil indexes by slot. Permanent ports are generated in numerical order.
    text=raw.decode('latin1') if raw else 'main : \n{\n  UIUtil : \n  {\n  };\n};\n'
    st=identity(data['station'])
    ports=kinds(st)
    groups=list(re.finditer(r'(?ms)^([ \t]*)UIUtil\s*:\s*\{[ \t]*\r?\n(.*?)^\1\};',text))
    if len(groups)!=1:raise ValueError('Check UIUtil.cfg.')
    group=groups[0]
    body=group[2]
    nl='\r\n' if '\r\n' in group[0] else '\n'
    seen=set()
    def block(n,indent):
        # Existing slots outside this station's RF layout must also be disarmed.
        p=data.get('slots',{}).get(str(n)) if n in ports else None
        payload=schedule(st,p or {'mode':'off'})
        return ''.join(f'{indent}  {k} = {json.dumps(v)};{nl}' for k,v in payload.items())
    def replace(m):
        n=int(m[3])
        if n in seen:raise ValueError('Duplicate beacon slot.')
        seen.add(n)
        return m[1]+block(n,m[2])+m[4]
    rx=r'(?ms)^(([ \t]*)Port([1-9][0-9]*)\s*:\s*\{[ \t]*\r?\n).*?(^[ \t]*\};)'
    updated=re.sub(rx,replace,body)
    if len(seen)!=len(re.findall(r'(?m)^[ \t]*Port[0-9]+\b',body)):
        raise ValueError('Check beacon slot format in UIUtil.cfg.')
    indent=group[1]+'  '
    for n in range(1,7+len(st['extra_ports'])):
        if n not in seen:
            updated+=f'{indent}Port{n} : {nl}{indent}{{{nl}'+block(n,indent)+indent+'};'+nl
    return (text[:group.start(2)]+updated+text[group.end(2):]).encode('latin1')

def number(value,low,high,step=1):
    if not re.fullmatch(r'[0-9]{1,4}',str(value)) or not low<=int(value)<=high or int(value)%step:
        raise ValueError(f'Enter a number from {low} to {high} in steps of {step}.')
    return int(value)

def identity(data):
    result={}
    for field,pattern in [('call',r'(?=.*[0-9])(?=.*[A-Z])[A-Z0-9]{3,6}'),('grid',r'[A-R]{2}[0-9]{2}(?:[A-X]{2})?')]:
        value=str(data[field]).strip().upper()
        if not re.fullmatch(pattern,value):raise ValueError('Check station '+field+'.')
        result[field]=value if field=='call' else value[:4]+value[4:].lower()
    override=data.get('sysop','')
    if not isinstance(override,str):raise ValueError('Check Sysop callsign.')
    result['sysop']=override.strip().upper()
    if result['sysop'] and not re.fullmatch(r'(?=.*[0-9])(?=.*[A-Z])[A-Z0-9]{3,6}',result['sysop']):
        raise ValueError('Enter a Sysop callsign without an SSID or leave blank to follow the base callsign.')
    for role in ROLES:
        result[role+'_ssid']=number(data[role+'_ssid'],0,15)
        alias=str(data[role+'_alias']).strip().upper()
        if not re.fullmatch('[A-Z0-9]{1,6}',alias):raise ValueError('Aliases need 1 to 6 letters or digits.')
        result[role+'_alias']=alias
    for suffix in ('_ssid','_alias'):
        if len({result[r+suffix] for r in ROLES})!=3:raise ValueError('Use distinct SSIDs and distinct aliases.')
    if result['call'] in [result[r+'_alias'] for r in ROLES]:raise ValueError('Use aliases different from the callsign.')
    result['beacon_message']=message(data.get('beacon_message',MESSAGE))
    owner=data.get('xara_registered_call','')
    if owner not in ('',result['call']):
        raise ValueError('Choose standard speed or confirm VARA registration for the current base callsign.')
    result['xara_registered_call']=owner
    for key,default in PORT_DEFAULTS.items():
        value=data.get(key,default)
        fmt='port_format_'+key[-1]
        style=data.get(fmt,'auto')
        if style not in PORT_STYLES or (key[-1] in '23' and style=='frequency'):raise ValueError('Choose a port label format.')
        result[fmt]=style
        limit=30 if style not in WITH_ALIAS else 30-len(result['node_alias'])-1
        if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9 ._+()/:,|@!*=?%\[\]-]+',value) or not 1<=len(value.strip())<=limit:
            raise ValueError('Port '+key[-1]+' needs 1 to '+str(limit)+' characters. Check punctuation or clear Alias.')
        result[key]=value.strip()
    result['extra_ports']=extras(data.get('extra_ports',[]),result['node_alias'])
    result.update(map_settings(data))
    expand(result,result['beacon_message'])
    return result

def address(st,role='node'):
    ssid=st[role+'_ssid']
    return st['call']+('-'+str(ssid) if ssid else '')

def drive_db(value):
    if type(value)!=int or not -30<=value<=0:
        raise ValueError('Use whole dB from -30 to 0.')
    return value

def packet_hf(p):
    return p.get('mode')=='audio' and p.get('band')=='HF' and not is_arq(p)

def options(p):
    result={}
    if packet_hf(p):
        # Existing two-way packet profiles used unattenuated Dire Wolf playback.
        result['drive_db']=drive_db(p.get('drive_db',-12 if p.get('rx_only') or p.get('setup') else 0))
    freq=str(p.get('frequency','')).strip()
    if freq:
        if not re.fullmatch(r'[0-9]{1,3}(?:\.[0-9]{1,6})?',freq):raise ValueError('Enter frequency in MHz, or leave it blank.')
        lo,hi=(3,30) if p.get('band')=='HF' else (300,1000) if p.get('band')=='UHF' else (30,300)
        if not lo<=float(freq)<hi:raise ValueError('Frequency does not match the selected band.')
    result['frequency']=freq
    model=str(p.get('model','')).strip()
    if not re.fullmatch(r'[A-Za-z0-9 ./_+()-]{0,40}',model):raise ValueError('Check the radio model.')
    result['model']=model
    result.update(packet_timing(p))
    return result

def packet_timing(p):
    result={}
    for key,default in TIMES.items():
        val=p.get(key,default)
        result[key]=number(val,1,255) if key=='persist' else number(val,10 if key=='slottime' else 0,2550,10)
    return result

def migrate(state):
    state['station']=identity(state.get('station',DEFAULT))
    state['network']=network.clean(state.get('network',{}),state['station']['call'])
    for p in state['profiles'].values():
        if p['mode']!='off':
            p['rf_port']=rf_port(p)
            p.update(beacon(p))
            if p['beacon_override']:expand(state['station'],p['beacon_override'])
        if p['mode']!='audio':continue
        p.setdefault('frequency','')
        p.setdefault('model',p['name'].split()[0])
        p.update(options(p))
    return layout(state)

def xara_registered(st):
    return bool(st.get('call')) and st.get('xara_registered_call')==st['call']

def is_arq(p):
    return is_xara(p) or p.get('modem') in ('mercury','ardop')

def is_xara(p):
    return p.get('modem') in ('xara500','xarafm')

def rf_port(p):
    # A separate key keeps the TCP KISS endpoint's port number intact.
    mode=p['mode']
    if mode=='off':return None
    if mode in ('serial','tcp'):
        default=6
    elif mode=='audio':
        band=p.get('band')
        modem=p.get('modem','direwolf')
        if modem=='xarafm' and band in ('VHF','UHF'):default=4
        elif modem in ('mercury','ardop') and band=='HF':default=None
        elif modem=='xara500' and band=='HF':default=1
        elif modem=='direwolf' and band in ('VHF','UHF','HF',None):
            hf=band=='HF' or (not band and p.get('baud')==300)
            default=5 if hf else 6
        else:raise ValueError('Check the radio band and modem.')
    else:raise ValueError('Unknown radio interface.')
    # Older profiles have no logical port. Derive it once during migration.
    num=p.get('rf_port',default)
    if type(num)!=int or (num in (2,3) or not 1<=num<=MAX_PORT):raise ValueError('Check the communication port, band and modem.')
    return num

def xara_label(p):
    bw=xara_settings(p)['bandwidth']
    return 'VARA FM '+bw.title() if p.get('modem')=='xarafm' else f'VARA HF {bw} Hz'

def modem_drive(p,value):
    level=drive_db(value)
    if p.get('modem')=='mercury' and level<-20:raise ValueError('Mercury drive must be between -20 and 0 dB.')
    return level

def xara_settings(p):
    bw=p.get('bandwidth',500)
    drive=modem_drive(p,p.get('drive_db',-12))
    if p.get('modem')=='ardop':
        if type(bw)!=int or bw not in (200,500,1000,2000):raise ValueError('Select 200, 500, 1000 or 2000 Hz for ARDOP.')
    elif p.get('modem')=='xarafm':
        if bw not in ('narrow','wide'):raise ValueError('Choose Narrow or Wide for VARA FM.')
    elif type(bw)!=int or bw not in (500,2300,2750):
        raise ValueError('Select 500, 2300 or 2750 Hz.')
    return dict(bandwidth=bw,drive_db=drive)

KINDS={1:'vara',4:'fm',5:'hf',6:'vhf'}
BANDS={'ardop':('HF',),'mercury':('HF',),'vhf':('VHF',),'hf':('HF',),'uhf':('UHF',),'vara':('HF',),'fm':('VHF','UHF')}
MAX_PORT=32
def extras(value,alias):
    if not isinstance(value,list) or len(value)>MAX_PORT-6:raise ValueError('Use up to 32 logical ports.')
    result=[]
    for row in value:
        if not isinstance(row,dict) or row.get('kind') not in BANDS:raise ValueError('Select an RF service.')
        fmt=row.get('format','exact')
        name=row.get('name','')
        if fmt not in PORT_STYLES or not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9 ._+()/:,|@!*=?%\[\]-]+',name) or not 1<=len(name.strip())<=(30 if fmt not in WITH_ALIAS else 29-len(alias)):
            raise ValueError('Check the name and display format on port '+str(len(result)+7)+'.')
        result.append(dict(kind=row['kind'],name=name.strip(),format=fmt))
    return result

def kinds(st):
    return {**KINDS,**{i:r['kind'] for i,r in enumerate(st.get('extra_ports',[]),7)}}

def endpoint(num):
    # Disjoint from the dashboard, Telnet, AXUDP and the fixed Xara pairs.
    return {1:8001,4:8004,5:8300,6:8310}.get(num,8500+num*2)

def check_assignment(p,st):
    num=rf_port(p)
    if num is None:return
    kind=kinds(st).get(num)
    if not kind:raise ValueError('Configure communication port '+str(num)+' first.')
    if p['mode'] in ('tcp','serial'):
        if kind in ('vara','fm','mercury','ardop'):raise ValueError('KISS requires a packet port.')
        return
    if p.get('band') not in BANDS[kind] and not (kind=="vhf" and p.get('baud')==9600):
        raise ValueError('Band does not match port '+str(num)+'.')
    if p.get('modem','direwolf')!={'vara':'xara500','fm':'xarafm','mercury':'mercury','ardop':'ardop'}.get(kind,'direwolf'):
        raise ValueError('Modem does not match port '+str(num)+'.')
    if is_arq(p):
        xara_settings(p)
        if p.get('beacon_enabled')=='yes':raise ValueError('ARQ modems cannot send AX.25 beacons.')

def layout(state):
    profiles=state['profiles']
    enabled=state.setdefault('enabled',[] if state['active']=='Network only' else [state['active']])
    if state['station']['call']=='N0CALL' and (enabled or any(state.get('network',{}).get(k) for k in ('report','telnet','public','peers'))):
        raise ValueError('Set your callsign and grid in Station Settings before enabling radios or network services.')
    if not isinstance(enabled,list) or len(enabled)!=len(set(enabled)):raise ValueError('Invalid active profiles.')
    assigned=state.setdefault('assigned',{})
    for n in list(assigned):
        prev=profiles.get(assigned[n])
        if not prev or str(rf_port(prev))!=n:del assigned[n]
    for name,p in profiles.items():
        check_assignment(p,state['station'])
        if p['mode']!='off' and not p.get('setup'):assigned.setdefault(str(rf_port(p)),name)
    used=set()
    for name in enabled:
        p=profiles[name]
        n=rf_port(p)
        if n is None or p.get('setup') or n in used:raise ValueError('Each active port needs one configured radio.')
        used.add(n)
        assigned[str(n)]=name
    if state['active'] not in enabled:state['active']=enabled[-1] if enabled else 'Network only'
    return state

def settings(state):
    fields=('mode','rf_port','modem','bandwidth','drive_db','band','baud','frequency','rx_only','setup',*BEACON,*TIMES)
    def slim(p):return {k:p[k] for k in fields if k in p}
    layout(state)
    slots={}
    for num,name in state['assigned'].items():
        p=slim(state['profiles'][name])
        if name not in state['enabled']:p['rx_only']=True
        slots[num]=p
    return dict(station=state['station'],network=state.get('network',{}),port=slim(state['profiles'][state['active']]),slots=slots)

def radio_block(num,kind,st,data):
    p=data.get('slots',{}).get(str(num))
    if p:
        check_assignment(p,st)
        if rf_port(p)!=num:raise ValueError('Port assignment mismatch.')
    p=p or {}
    opts=options(p)
    addr=endpoint(num)
    rows=['PORT',f' PORTNUM={num}',' ID='+port_label(st,num,opts['frequency'])]
    if kind=='ardop':
        bw=xara_settings(p)['bandwidth'] if p else 500
        rows+=[' DRIVER=ARDOP',' CONFIG',f' ADDR 127.0.0.1 {addr}',f' ARQBW {bw}MAX']
    elif kind in ('vara','fm','mercury'):
        cfg=xara_settings(p) if p else dict(bandwidth='narrow' if kind=='fm' else 2300 if kind=='mercury' else 500,drive_db=-12)
        bw=cfg['bandwidth']
        mode={'narrow':'FM1200','wide':'FM9600'}[bw] if kind=='fm' else 'BW'+str(bw)
        rows+=[' DRIVER=VARA',' CONFIG',f' ADDR 127.0.0.1 {addr}',' '+mode]
        # Mercury uses tx_gain_db in its own INI. Never apply the gain twice.
        if kind!='mercury':rows.append(' DRIVELEVEL '+str(cfg['drive_db']))
    else:
        rows+=[' TYPE=ASYNC',' PROTOCOL=KISS',' IPADDR=127.0.0.1',f' TCPPORT={addr}',' CHANNEL=A']
        rows+=[' '+k.upper()+'='+str(opts[k]) for k in TIMES]
    return '\n'.join(rows+['ENDPORT',''])

def radio_ports(text,st,data):
    # Preserve the complete Telnet block, especially the approved account lines.
    text=re.sub(r'(?ms)^; COTO LINKS BEGIN\r?\n.*?^; COTO LINKS END\r?\n','',text)
    blocks=list(re.finditer(r'(?ims)^PORT *\r?\n *PORTNUM=(\d+) *\r?\n *ID=[^\n]*\n(.*?)^ENDPORT *\r?\n',text))
    if not blocks or len(blocks)!=len(re.findall(r'(?im)^ *PORTNUM *=',text)):raise ValueError('Check LinBPQ port layout.')
    ids=set()
    for m in blocks:
        n=int(m[1])
        if n in ids or n==3 or not 1<=n<=MAX_PORT:raise ValueError('Unexpected port number.')
        ids.add(n)
        if n==2:
            if ' DRIVER=TELNET' not in m[0]:raise ValueError('Check Telnet.')
            continue
        lines=[x.strip() for x in m[2].splitlines()]
        legacy=str(endpoint(n))
        packet=lines[:5]==['TYPE=ASYNC','PROTOCOL=KISS','IPADDR=127.0.0.1','TCPPORT='+('8001' if n==4 and 'TCPPORT=8001' in lines else str(endpoint(n))),'CHANNEL=A'] and [v.split('=')[0] for v in lines[5:]]==[k.upper() for k in TIMES]
        vara=len(lines) in (4,5) and lines[:2]==['DRIVER=VARA','CONFIG'] and lines[2] in ('ADDR 127.0.0.1 '+legacy,'ADDR 127.0.0.1 8300') and re.fullmatch(r'BW(500|2300|2750)|FM(1200|9600)',lines[3]) and (len(lines)==4 or re.fullmatch(r'DRIVELEVEL (0|-[1-9]|-[12][0-9]|-30)',lines[4]))
        ardop=len(lines)==4 and lines[:3]==['DRIVER=ARDOP','CONFIG','ADDR 127.0.0.1 '+legacy] and re.fullmatch(r'ARQBW (200|500|1000|2000)MAX',lines[3])
        if not (packet or vara or ardop):raise ValueError('Check custom settings on port '+str(n))
    for m in reversed(blocks):
        if int(m[1])!=2:text=text[:m.start()]+text[m.end():]
    text=network.bpq(text,data.get('network',{}),port_label(st,3))
    mapping=kinds(st)
    head=radio_block(1,mapping[1],st,data)
    tail=''.join(radio_block(n,k,st,data) for n,k in mapping.items() if n!=1)
    text=text.replace('PORT\n PORTNUM=2\n',head+'PORT\n PORTNUM=2\n',1)
    text=text.replace('APPLICATION 1,BBS',tail+'APPLICATION 1,BBS',1)
    if [int(n) for n in re.findall(r'(?m)^ PORTNUM=(\d+)$',text)]!=list(range(1,len(mapping)+3)):raise ValueError('Port slots are out of order.')
    return text.encode('latin1')


def render(raw,data):
    st=identity(data['station'])
    alias=st['node_alias']
    node=address(st)
    grid=st['grid']
    text=raw.decode('latin1').replace('\r\n','\n')
    def line(pattern,replacement):
        nonlocal text
        text,count=re.subn('(?im)^('+pattern+')[^\\r\\n]*',lambda m:replacement,text)
        if count!=1:raise ValueError('Unexpected LinBPQ layout. Check '+pattern[:16])
    for field,value in [('NODECALL',node),('NODEALIAS',alias),('LOCATOR',map_locator(st))]:
        line(field+'=',field+'='+value)
    text=re.sub(r'(?im)^MAPCOMMENT=[^\r\n]*(?:\r?\n|$)','',text)
    if st['map_comment']:
        text=re.sub(r'(?im)^(LOCATOR=[^\r\n]*)(\r?\n)',lambda m:m[0]+'MAPCOMMENT='+st['map_comment']+m[2],text)
    for key,value in [('BTEXT',f'{node} {alias} {grid}'),('INFOMSG',f'{alias} / {node} / {grid}. Type BBS or CHAT.')]:
        text,count=re.subn(r'(?im)^('+key+r':\r?\n)[^\r\n]*',lambda m:m[1]+value,text)
        if count!=1:raise ValueError('Missing '+key)
    for num,role in [(1,'bbs'),(2,'chat')]:
        prefix=f'APPLICATION {num},{role.upper()},,'
        line(prefix,prefix+address(st,role)+','+st[role+'_alias']+',255')
    def portline(num,key,value):
        nonlocal text
        pat=r'(?im)^( *PORTNUM='+str(num)+r' *\r?\n(?:(?! *ENDPORT)[^\r\n]*\r?\n)*? *'+key+r'=)[^\r\n]*'
        text,count=re.subn(pat,lambda m:m[1]+str(value),text)
        if count!=1:raise ValueError('Check BPQ port '+str(num)+' '+key)
    portline(2,'ID',port_label(st,2))
    return radio_ports(text,st,data)

def render_app(name,raw,settings):
    """Edit only the managed fields inside the application's top-level section."""
    st=identity(settings)
    section={'linmail.cfg':'main','chatconfig.cfg':'Chat'}[name]
    text=raw.decode('latin1')
    group=re.search(r'(?ms)^'+section+r'\s*:\s*\{\s*\n(.*?)^\};',text)
    if not group:raise ValueError('Check '+name+' section '+section)
    part=group[1]
    def replace(key,pattern,value):
        nonlocal part
        part,n=re.subn(r'(?m)^([ \t]*'+key+r'[ \t]*=[ \t]*)'+pattern+r'(?=[ \t]*;)',lambda m:m[1]+value,part)
        if n!=1:raise ValueError('Check '+key+' in '+name)
    if section=='Chat':
        replace('ApplNum',r'\d+','2')
    else:
        replace('BBSApplNum',r'\d+','1')
        old=re.search(r'(?m)^[ \t]*BBSName\s*=\s*"([A-Za-z0-9-]*)"',part)
        if not old:raise ValueError('Check BBSName in linmail.cfg')
        base=st['call']
        replace('BBSName',r'"[^"\r\n]*"','"'+base+'"')
        replace('SYSOPCall',r'"[^"\r\n]*"','"'+(st['sysop'] or base)+'"')
        # Leave custom prompts, welcome text, users and routing alone.
        part=re.sub(r'(?m)^([ \t]*(?:NewUserPrompt|ExpertPrompt|Prompt)\s*=\s*"de )'+re.escape(old[1])+r'(?=>(?:\\r\\n|\\r|\\n)?";)',lambda m:m[1]+base,part)
    return (text[:group.start(1)]+part+text[group.end(1):]).encode('latin1')

def apply(data):
    # The BPQ account serializes station changes with Telnet user edits.
    conn=http.client.HTTPConnection('localhost',timeout=115)
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(115)
        sock.connect('/run/coto-telnet.sock')
        conn.sock=sock
        conn.request('POST','/internal-station',json.dumps(data),{'Content-Type':'application/json'})
        response=conn.getresponse()
        result=json.loads(response.read())
        if response.status!=200:raise ValueError(result.get('error','Could not apply station settings.'))
