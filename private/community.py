"""Unprivileged, protocol-specific relays. LinBPQ remains loopback-only."""
import asyncio as aio,ipaddress,json,socket,time
from pathlib import Path
import network as n
import station
from status_colors import PALETTES
STATUS=Path('/run/coto-status/status.json')
LOCAL='127.0.0.1'
# Keep the original 16-client budget. Port 2 has MAXSESSIONS=5.
LIMITS={'telnet':5,'public':11}
def snapshot():
    state=json.loads(n.STATE.read_bytes())
    st=station.identity(state['station'])
    return st,n.clean(state.get('network',{}),st['call'])
def now():return int(time.time())

PUBLIC_PATHS={b'/':'dead-air',**{('/?theme='+key).encode():key for key in PALETTES}}
def public_page(st,net,theme='dead-air'):
    name,style=PALETTES[theme]
    try:
        d=json.loads(STATUS.read_bytes())
        online=d['node'] and abs(now()-d['stamp'])<60
    except (OSError,ValueError,KeyError):online=False
    rows=''.join('<tr><th>'+name+'</th><td>'+station.address(st,k)+'</td><td>'+st[k+'_alias']+'</td></tr>' for k,name in zip(station.ROLES,['Node','BBS','Chat']))
    return ('''<!doctype html><html lang=en data-theme="'''+name+'''"><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>Packet station status</title>
<style>'''+style+'''
body{max-width:38em;margin:0 auto;padding:clamp(32px,12vh,130px) 5% 0;font-size:17px}
h1{color:var(--title);font:bold clamp(21px,6vw,32px) Consolas,monospace;letter-spacing:.05em;text-shadow:2px 2px var(--rule);transform:skew(-6deg)}
table{width:100%;margin:2em 0;border-collapse:collapse;background:var(--c132a36);border-left:3px solid var(--ice)}
th,td{text-align:left;padding:12px 2%;border-bottom:1px solid var(--rule)}
th{color:var(--ice)}small{color:var(--heading);letter-spacing:.14em}
@media(max-width:440px){body{font-size:14px}}
</style>
<small>AMATEUR PACKET RADIO</small><h1>'''+st['node_alias']+' / '+station.address(st)+'</h1><p>LinBPQ '+('online' if online else 'status unavailable')+'</p><table>'+rows+'</table><p>'+('Telnet for approved users on port 8010. Plaintext connection.' if net['telnet'] and online else 'Public Telnet unavailable.')+'</p></html>').encode()

class UDP(aio.DatagramProtocol):
    def __init__(self,handler):self.handler=handler
    def datagram_received(self,msg,addr):
        if 0<len(msg)<=1500:self.handler(msg,addr)

async def run(st,net):
    loop=aio.get_running_loop()
    stats=dict(telnet=False,public=False,report=False,udp=False,last_report=0,heard={},error='')
    sessions={}
    servers={}
    sockets={'report':[],'udp':[]}
    def status():
        stats['stamp']=now()
        p=n.REPORT.with_suffix('.tmp')
        p.write_text(json.dumps(stats))
        p.replace(n.REPORT)
    async def client(reader,writer,service):
        task=aio.current_task()
        backend=None
        try:
            if not net[service] or sum(s==service for s in sessions.values())>=LIMITS[service]:return
            sessions[task]=service
            if service=='public':
                line=await aio.wait_for(reader.readline(),4)
                parts=line.split()
                ok=len(parts)>=2 and parts[0] in (b'GET',b'HEAD') and parts[1] in PUBLIC_PATHS
                body=public_page(st,stats,PUBLIC_PATHS[parts[1]]) if ok else b'Not found'
                reply=b'200 OK' if ok else b'404 Not Found'
                writer.write(b'HTTP/1.1 '+reply+b"\r\nContent-Type: text/html; charset=utf-8\r\nCache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nContent-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'\r\nConnection: close\r\nContent-Length: "+str(len(body)).encode()+b'\r\n\r\n')
                if parts[:1]!=[b'HEAD']:writer.write(body)
                await writer.drain()
                return
            upstream,backend=await aio.wait_for(aio.open_connection(LOCAL,8010,local_addr=('127.0.0.5',0)),4)
            async def pipe(r,w):
                while True:
                    buf=await aio.wait_for(r.read(4096),1800)
                    if not buf:break
                    w.write(buf)
                    await aio.wait_for(w.drain(),30)
            jobs=[aio.create_task(pipe(reader,backend)),aio.create_task(pipe(upstream,writer))]
            try:await aio.wait(jobs,return_when=aio.FIRST_COMPLETED)
            finally:
                for t in jobs:t.cancel()
                await aio.gather(*jobs,return_exceptions=True)
        except (OSError,ValueError,TimeoutError):pass
        finally:
            sessions.pop(task,None)
            if backend:backend.close()
            writer.close()
    async def udp(group,addr,callback):
        sock,protocol=await loop.create_datagram_endpoint(lambda:UDP(callback),local_addr=addr,family=socket.AF_INET)
        sockets[group].append((sock,protocol))
        return sock
    def close_udp(group):
        for sock,protocol in sockets[group]:
            protocol.handler=lambda *_:None
            sock.close()
        sockets[group].clear()
    async def listeners(errors):
        # Withdraw disabled services before accepting any new connections.
        for name in list(servers):
            if not net[name]:
                servers.pop(name).close()
                stats[name]=False
                for task,service in list(sessions.items()):
                    if service==name:task.cancel()
        for name,port in [('public',18080),('telnet',18010)]:
            if net[name] and name not in servers:
                try:
                    servers[name]=await aio.start_server(lambda r,w,key=name:client(r,w,key),
                                                         n.IP,port,limit=4096,backlog=12)
                    stats[name]=True
                except OSError:
                    errors.append('Cannot open '+name+' listener')

    async def start_report():
        def report(msg,addr):
            if dest and addr[0]==LOCAL:
                sender.sendto(msg,(dest,81))
                stats['last_report']=now()
        sender=await udp('report',(n.IP,0),lambda *_:None)
        await udp('report',('127.0.0.2',81),report)

    async def start_peers(peers):
        remote={}
        def incoming(msg,addr):
            if addr in remote:
                sock,peer=remote[addr]
                sock.sendto(msg,(LOCAL,11093))
                stats['heard'][peer['node']]=now()
        external=await udp('udp',(n.IP,10093),incoming)
        for i,p in enumerate(peers):
            endpoint=(p['ip'],p['port'])
            def outgoing(msg,addr,to=endpoint):
                if addr==(LOCAL,11093):external.sendto(msg,to)
            remote[endpoint]=await udp('udp',(LOCAL,12000+i),outgoing),p

    dest=None
    next_resolve=0
    udp_config=None
    try:
        while True:
            errors=[]
            await listeners(errors)
            peers=n.active(net)
            # Peer order determines the loopback AXUDP port for each relay.
            config=[(p['node'],p['ip'],p['port']) for p in peers]
            if config!=udp_config:
                if sockets['udp']:
                    close_udp('udp')
                    await aio.sleep(0)
                stats.update(udp=False,heard={})
                try:
                    if peers:await start_peers(peers)
                    stats['udp']=bool(peers)
                    udp_config=config
                except OSError:
                    close_udp('udp')
                    udp_config=None
                    errors.append('Cannot open AXUDP sockets')
            if not net['report'] and sockets['report']:
                close_udp('report')
                stats.update(report=False,last_report=0)
                dest=None
                next_resolve=0
            if net['report'] and not sockets['report']:
                try:await start_report()
                except OSError:
                    close_udp('report')
                    errors.append('Cannot open map sockets')
            if sockets['report'] and loop.time()>=next_resolve:
                try:
                    records=await aio.wait_for(loop.getaddrinfo('update.g8bpq.net',81,family=socket.AF_INET,type=socket.SOCK_DGRAM),3)
                    dest=next(r[4][0] for r in records if ipaddress.ip_address(r[4][0]).is_global)
                except (TimeoutError,OSError,StopIteration):
                    dest=None
                stats['report']=bool(dest)
                next_resolve=loop.time()+(900 if dest else 30)
            if sockets['report'] and not dest:errors.append('Map server DNS unavailable')
            stats['error']='. '.join(errors)
            status()
            await aio.sleep(2)
            # Existing clients see the current public identity without rebinding.
            st,net=snapshot()
    finally:
        for srv in servers.values():srv.close()
        for group in sockets:close_udp(group)
        for task in list(sessions):task.cancel()
        await aio.gather(*sessions,return_exceptions=True)
        await aio.sleep(.1)

async def main():
    while True:
        try:await run(*snapshot())
        except (KeyError,ValueError,OSError,TypeError,AttributeError) as e:
            n.REPORT.write_text(json.dumps(dict(error='Check 44Net and network settings',stamp=now())))
            print(type(e).__name__,getattr(e,'errno',None),flush=True)
            await aio.sleep(5)
if __name__=='__main__':aio.run(main())
