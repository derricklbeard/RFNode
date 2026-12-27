"""Validated service policy and LinBPQ application settings."""
import ipaddress,json,re
from pathlib import Path
def public_ip():
    try:return str(ipaddress.IPv4Address(Path('/etc/coto-address').read_text().strip()))
    except (ValueError,OSError):return '127.0.0.1'
IP=public_ip()
STATE=Path('/var/lib/coto-profiles/profiles.json')
REPORT=Path('/run/coto-network/state.json')
CALL=r'(?=[A-Z0-9]*[A-Z])(?=[A-Z0-9]*[0-9])[A-Z0-9]{3,6}(?:-(?:[1-9]|1[0-5]))?'
ROUTE=r'(?:#?[A-Z0-9]{1,8}\.){1,6}[A-Z0-9]{2,6}'
def check(ok,msg):
    if not ok:raise ValueError(msg)

def clean(net,base):
    def flag(obj,k):
        v=obj.get(k,False)
        check(type(v)==bool,'Select Yes or No.')
        return v
    def field(obj,k,pat):
        v=obj.get(k,'').strip().upper()
        check(not v or re.fullmatch(pat,v),'Check '+k+' format.')
        return v
    out={k:flag(net,k) for k in ('telnet','public','report')}
    out['hierarchy']=field(net,'hierarchy',ROUTE)
    check(len(out['hierarchy'])<=32,'Shorten the local hierarchy.')
    peers=out['peers']=[]
    check(len(net.get('peers',[]))<=8,'Up to eight neighbors.')
    for item in net.get('peers',[]):
        p={k:flag(item,k) for k in ('enabled','netrom','mail','chat')}
        p['node']=field(item,'node',CALL)
        check(p['node'] and p['node'].split('-')[0]!=base,'Use a different neighbor callsign.')
        ip=ipaddress.IPv4Address(item['ip'].strip())
        check(ip.is_global and not ip.is_multicast and str(ip)!=public_ip(),'Enter a public peer IPv4 address.')
        p['ip']=str(ip)
        p['port']=int(item.get('port') or 0)
        check(1024<=p['port']<=65535 or (not p['port'] and not p['enabled']),'Confirm the peer UDP port (1024-65535).')
        p['bbs']=field(item,'bbs',CALL)
        p['route']=field(item,'route',ROUTE)
        p['chatcall']=field(item,'chatcall',CALL)
        p['alias']=field(item,'alias',r'[A-Z0-9]{1,6}')
        check(not p['mail'] or (p['bbs'] and p['route'] and out['hierarchy'] and len(p['route'])<=32),'Confirm both BBS hierarchies and the BBS call.')
        check(not p['chat'] or (p['alias'] and p['chatcall']),'Enter the partner Chat alias and callsign.')
        for key in ('bbs','chatcall'):
            check(not p[key] or p[key].split('-')[0]==p['node'].split('-')[0],'Direct links require the same partner base call.')
        check(all(q['node'].split('-')[0]!=p['node'].split('-')[0] and (q['ip'],q['port'])!=(p['ip'],p['port']) for q in peers),'Duplicate neighbor or endpoint.')
        peers.append(p)
    return out

def active(net):
    return [p for p in net.get('peers',[]) if p['enabled']]

def bpq(text,net,axudp_id):
    text=re.sub(r'(?ms)^; COTO LINKS BEGIN\r?\n.*?^; COTO LINKS END\r?\n','',text)
    rows=[]
    if net.get('report'):rows+=['NODEMAPSERVER=127.0.0.2']
    peers=active(net)
    if axudp_id:
        check(not re.search(r'(?im)^ *PORTNUM=3 *$',text),'Port 3 already in use.')
        rows+=['PORT',' PORTNUM=3',' ID='+axudp_id,' DRIVER=BPQAXIP',' QUALITY=192',' MINQUAL=100',' MAXFRAME=4',' FRACK=5000',' RESPTIME=1000',' RETRIES=5',' PACLEN=236',' CONFIG',' UDP 11093']
        if peers:rows.append(' BROADCAST NODES')
        for i,p in enumerate(peers):
            calls=[p['node']]
            if p['chat']:calls.append(p['chatcall'])
            if p['mail']:calls.append(p['bbs'])
            for call in dict.fromkeys(calls):
                rows.append(' MAP %s 127.0.0.1 UDP %d%s'%(call,12000+i,' B' if p['netrom'] and call==p['node'] else ''))
        rows.append('ENDPORT')
    if rows:
        # Global overrides precede the first port. Keep existing port numbering in order.
        head='; COTO LINKS BEGIN\n'+'\n'.join(rows)+'\n; COTO LINKS END\n'
        check('APPLICATION 1,BBS' in text,'Missing BBS application.')
        text=text.replace('APPLICATION 1,BBS',head+'APPLICATION 1,BBS',1)
    return text

def links(net,kind):
    return [p for p in active(net) if p[kind]]
def chatlinks(net):
    return [p['alias']+':'+p['chatcall']+'|C 3 '+p['chatcall'] for p in links(net,'chat')]

def applications(name,raw,net,prior):
    text=raw.decode('latin1')
    if name=='chatconfig.cfg':
        old=chatlinks(prior)
        new=chatlinks(net)
        if not old and not new:return raw
        def replace(m):
            existing=json.loads(m[1]).splitlines()
            values=[l for l in existing if l and l not in old and l not in new]
            check(not any(l.split('|')[0] in [k.split('|')[0] for k in new] for l in values),'Chat partner already managed in LinBPQ.')
            lines='\r\n'.join(values+new)
            check(len(lines)<960,'Chat links list too long.')
            return '  OtherChatNodes = '+json.dumps(lines)+';'
        text,n=re.subn(r'(?m)^  OtherChatNodes = (".*");',replace,text)
        check(n==1,'Check Chat links.')
        return text.encode('latin1')
    route=net.get('hierarchy','')
    if route or prior.get('hierarchy'):
        text,n=re.subn(r'(?m)^  H-Route = ".*";','  H-Route = "'+route+'";',text)
        check(n==1,'Check local H-Route.')
    # Only manage direct delivery, never a wildcard route or a user-supplied script.
    prev={p['bbs'].split('-')[0]:p for p in links(prior,'mail')}
    desired={p['bbs'].split('-')[0]:p for p in links(net,'mail')}
    for call in sorted(set(prev)|set(desired)):
        p=desired.get(call)
        key=('*' if call[0].isdigit() else '')+call
        pat=r'(?ms)^  '+re.escape(key)+r' : *\n  \{\n(.*?)^  \};\n'
        userpat=r'(?m)^  '+re.escape(key)+r' = "(.*)";'
        found=re.search(userpat,text)
        fwd=re.search(pat,text)
        if fwd and call not in prev:
            check('ConnectScript = "C 3 '+(p or {})['bbs']+'";' in fwd[1],'Existing forwarding partner. Review in LinBPQ first.')
        if found:
            parts=found[1].split('^')
            check(len(parts)>=16 and parts[8].isdigit(),'Check BBS account format.')
            if call not in prev and not fwd:check(not int(parts[8])&16,'Partner already managed in LinBPQ.')
        else:
            if not p:continue
            parts=['']*7+['0','0','0','0','0','0','0',','*25,','*25]
        if p and not int(parts[8])&16:
            used={int(a[10]) for line in text.split('BBSUsers :')[-1].splitlines() if len(a:=line.split('^'))>=16 and a[10].isdigit() and a[8].isdigit() and int(a[8])&16}
            number=next((i for i in range(1,64) if i not in used),None)
            check(number,'No free BBS slot.')
            parts[10]=str(number)
            parts[8]=str(int(parts[8])|16)
        if not p:
            parts[8]=str(int(parts[8])&~16)
            parts[10]='0'
        user='  '+key+' = "'+'^'.join(parts)+'";'
        if found:text=re.sub(userpat,lambda m:user,text)
        else:
            text,n=re.subn(r'(BBSUsers : *\n\{\n)',lambda m:m[1]+user+'\n',text)
            check(n==1,'Check BBS user table.')
        if fwd:text=re.sub(pat,'',text)
        if p:
            fields=dict(TOCalls=call,ConnectScript='C 3 '+p['bbs'],ATCalls=call,HRoutes='',HRoutesP=call+'.'+p['route'],FWDTimes='',Enabled=1,RequestReverse=1,AllowBlocked=1,AllowCompressed=1,UseB1Protocol=0,UseB2Protocol=0,SendCTRLZ=0,FWDPersonalsOnly=1,FWDNewImmediately=0,FwdInterval=3600,RevFWDInterval=3600,MaxFBBBlock=10000,ConTimeout=120,BBSHA=call+'.'+p['route'])
            block='  '+key+' : \n  {\n'+''.join('    '+k+' = '+json.dumps(v)+';\n' for k,v in fields.items())+'  };\n'
            text,n=re.subn(r'(BBSForwarding : *\n\{\n)',lambda m:m[1]+block,text)
            check(n==1,'Check BBS forwarding table.')
    return text.encode('latin1')
