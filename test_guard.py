"""Offline Linux packet tests. Run only in a disposable VM with no network adapter."""
import os
from pathlib import Path
import socket
import subprocess
import sys
from contextlib import contextmanager

RULES=Path(__file__).resolve().parent/'private/guard.nft'
LAN=('192.168.4.33','192.168.4.10')
AP=('192.168.50.1','192.168.50.20')
CELL=('172.20.10.2','172.20.10.1')
REMOTE=('44.27.141.173','44.27.141.174')
PHONE=('10.77.0.1','10.77.0.2')
OTHER=('192.0.2.1','192.0.2.2')
V6=('2001:db8::1','2001:db8::2')
TCP=socket.SOCK_STREAM
UDP=socket.SOCK_DGRAM

def run(*args):
    return subprocess.check_output(args,text=True)

@contextmanager
def isolated():
    # Refuse to run on a connected machine. Never change the calling namespace.
    if sys.platform!='linux' or socket.if_nameindex()!=[(1,'lo')]:
        raise RuntimeError('Use a disconnected Linux VM with loopback only')
    original=os.stat('/proc/self/ns/net')
    os.unshare(os.CLONE_NEWNET)
    peer=os.open('/proc/self/ns/net',os.O_RDONLY)
    read,write=os.pipe()
    pid=os.fork()
    if pid==0:
        os.close(write)
        os.read(read,1)
        os._exit(0)
    os.close(read)
    try:
        os.unshare(os.CLONE_NEWNET)
        node=os.open('/proc/self/ns/net',os.O_RDONLY)
        if len({original.st_ino,os.fstat(peer).st_ino,os.fstat(node).st_ino})!=3:
            raise RuntimeError('Network isolation failed')
        yield node,peer,str(pid)
    finally:
        os.close(write)
        os.waitpid(pid,0)

def main(node,peer,pid):
    def select(fd):
        os.setns(fd,os.CLONE_NEWNET)

    def ip(*args):
        run('ip',*args)

    def link(name,*pairs):
        ip('link','add',name,'type','veth','peer','name',name+'p')
        ip('link','set',name+'p','netns',pid)
        for side,dev,index in [(peer,name+'p',1),(node,name,0)]:
            select(side)
            ip('link','set',dev,'up')
            for pair in pairs:
                address=pair[index]
                if ':' in address:
                    ip('-6','addr','add',address+'/64','dev',dev,'nodad')
                else:
                    ip('addr','add',address+'/24','dev',dev)

    def endpoint(fd,address,port,kind):
        select(fd)
        sock=socket.socket(socket.AF_INET6 if ':' in address else socket.AF_INET,kind)
        if kind==TCP:sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        sock.settimeout(.5)
        sock.bind((address,port))
        return sock

    count=0
    def probe(pair,port,allow,kind=TCP,*,target=None,source=0,outbound=False,group=None):
        nonlocal count
        dst,src=pair
        server,client=node,peer
        if outbound:
            dst,src=src,dst
            server,client=peer,node
        try:
            with endpoint(server,group or dst,target or port,kind) as listener, endpoint(client,src,source,kind) as sender:
                if kind==TCP:listener.listen()
                if group=='224.0.0.251':
                    listener.setsockopt(socket.IPPROTO_IP,socket.IP_ADD_MEMBERSHIP,
                                        socket.inet_aton(group)+socket.inet_aton(dst))
                    sender.setsockopt(socket.IPPROTO_IP,socket.IP_MULTICAST_IF,socket.inet_aton(src))
                elif group:
                    sender.setsockopt(socket.SOL_SOCKET,socket.SO_BROADCAST,1)
                    sender.setsockopt(socket.SOL_SOCKET,socket.SO_BINDTODEVICE,b'wlan0p')
                if not allow:
                    listener.settimeout(.12)
                    sender.settimeout(.12)
                try:
                    if kind==TCP:
                        sender.connect((dst,port))
                        with listener.accept()[0] as conn:
                            conn.sendall(b'ok')
                            delivered=sender.recv(2)==b'ok'
                    else:
                        sender.sendto(b'test',(group or dst,port))
                        data,addr=listener.recvfrom(16)
                        delivered=data==b'test'
                        if outbound:
                            listener.sendto(b'ok',addr)
                            if sender.recv(2)!=b'ok':raise AssertionError('Return traffic failed')
                except TimeoutError:
                    if allow:raise
                    delivered=False
                if delivered!=allow:
                    raise AssertionError('Unexpected packet verdict')
                count+=1
        except Exception as e:
            raise AssertionError(f'{src} -> {group or dst} {kind.name} {port} expected allow={allow}') from e
        finally:
            select(node)

    # Load before interfaces exist, as on early boot. Check reapplication too.
    run('nft','-c','-f',RULES)
    run('nft','-f',RULES)
    run('nft','add','table','inet','coto_meter')
    run('nft','add','counter','inet','coto_meter','wan_rx')
    run('nft','-c','-f',RULES)
    run('nft','-f',RULES)
    run('nft','list','counter','inet','coto_meter','wan_rx')
    def configure():
        for name,value in [('lan','192.168.4.0/22'),('node',LAN[0]),('provider',REMOTE[0]),('remote',REMOTE[0])]:
            run('nft','add','element','inet','coto',name,'{',value,'}')
    configure()
    rules=run('nft','list','table','inet','coto')
    if rules.count('policy drop;')!=2 or 'iifname "wg44" drop' not in rules:
        raise AssertionError('Missing default policy or 44Net activation prerequisite')
    ip('link','set','lo','up')
    link('wlan0',LAN,AP,CELL,V6)
    link('wg0',PHONE,('198.51.100.1','198.51.100.2'))
    link('wg44',REMOTE)
    link('other0',OTHER)
    # Count only the outer Internet path. Tunnel payload and LAN traffic
    # must not be charged again, even during a meter or firewall reload.
    from private import meter
    local={4:'192.168.0.0/16, 172.16.0.0/12',6:'fe80::/10, ff00::/8, ::/128'}
    def load_meter(first):
        subprocess.run(['nft','-f','-'],input=meter.rules(local,{},first).encode(),check=True)
    load_meter(True)
    reader=meter.Counters()
    def check_bytes(rx,tx):
        data=reader.read()
        if (data['wan_rx'],data['wan_tx'])!=(rx,tx):
            raise AssertionError('Unexpected metered byte totals')
    probe(LAN,4449,True,UDP,outbound=True)
    probe(REMOTE,4450,True,UDP,outbound=True)
    probe(PHONE,443,True)
    check_bytes(0,0)
    pair=('198.51.101.1','198.51.101.2')
    ip('addr','add',pair[0]+'/24','dev','wlan0')
    select(peer)
    ip('addr','add',pair[1]+'/24','dev','wlan0p')
    select(node)
    probe(pair,4452,True,UDP,outbound=True)
    check_bytes(30,32)  # IPv4 + UDP headers plus the two- and four-byte payloads
    load_meter(False)
    run('nft','-f',RULES)
    configure()
    check_bytes(30,32)
    for port in (22,443):
        for pair in (LAN,PHONE):probe(pair,port,True)
        for pair in (CELL,AP,OTHER,V6,(LAN[0],CELL[1]),(AP[0],LAN[1]),(PHONE[0],'198.51.100.2')):
            probe(pair,port,False)
    for port in (53,80):probe(AP,port,True)
    probe(LAN,80,True,target=18081)
    for pair in (LAN,AP,CELL,REMOTE,PHONE,OTHER,V6):probe(pair,18081,False)
    for pair in ((LAN[0],CELL[1]),(LAN[0],AP[1]),(CELL[0],LAN[1])):
        probe(pair,80,False,target=18081)
    probe(AP,53,True,UDP)
    probe(AP,67,True,UDP,source=68)
    probe(AP,67,True,UDP,source=68,group='255.255.255.255')
    probe(CELL,67,False,UDP,source=68)
    probe(CELL,68,True,UDP,source=67)
    probe(V6,546,True,UDP,source=547)
    probe(V6,546,False,UDP)
    probe(LAN,5353,True,UDP)
    probe(LAN,5353,True,UDP,group='224.0.0.251')
    probe(CELL,5353,False,UDP)
    probe(LAN,53,False,UDP)
    probe(CELL,80,False)
    for port in (53,123,44000):probe(CELL,port,True,UDP,outbound=True)
    for port in (443,8001):probe(CELL,port,True,outbound=True)
    probe(V6,443,True,outbound=True)
    probe(REMOTE,81,True,UDP,outbound=True)
    # A failed tunnel must not leak 44Net-sourced traffic through Wi-Fi.
    with endpoint(node,REMOTE[0],0,UDP) as sock:
        try:
            sock.sendto(b'test',(CELL[1],81))
        except PermissionError:
            count+=1
        else:
            raise AssertionError('44Net source escaped on wlan0')
    for port,target in [(80,18080),(8010,18010),(443,8443)]:
        probe(REMOTE,port,True,target=target)
        probe(REMOTE,target,False)
        probe(LAN,target,False)
    for port in (10093,51820):
        probe(REMOTE,port,True,UDP)
        for pair in (LAN,PHONE,CELL):probe(pair,port,False,UDP)
    for port in (81,11093,*range(12000,12008)):probe(REMOTE,port,False,UDP)
    for port in (22,8008,8300,8514,8601,8707):probe(REMOTE,port,False)
    for port in (8008,8010,8300,8514,8601,8707):probe(LAN,port,False)
    for port in (8008,8010,8443,18010,18080):probe(PHONE,port,False)
    for pair in (REMOTE,LAN,PHONE,CELL,OTHER,V6):
        probe(pair,32123,False)
        probe(pair,32123,False,UDP)
    for port in (8008,8010,8300,8514,8601):
        with endpoint(node,'127.0.0.1',port,TCP) as server:
            server.listen()
            with socket.create_connection(('127.0.0.1',port),timeout=1):pass
        count+=1
    # A reload should not disconnect an active trusted session.
    with endpoint(node,LAN[0],443,TCP) as listener, endpoint(peer,LAN[1],0,TCP) as sender:
        listener.listen()
        sender.connect((LAN[0],443))
        select(node)
        with listener.accept()[0] as conn:
            conn.settimeout(1)
            run('nft','-f',RULES)
            sender.sendall(b'ok')
            if conn.recv(2)!=b'ok':raise AssertionError('Session lost on reload')
            count+=1
    # With no trusted address the empty sets must not grant access.
    probe(LAN,443,False)
    probe(REMOTE,51820,False,UDP)
    run('nft','add','element','inet','coto','lan','{','172.20.10.0/24','}')
    run('nft','add','element','inet','coto','node','{',CELL[0],'}')
    probe(CELL,443,True)
    probe(LAN,443,False)
    # Simulate NetworkManager enabling routing. Count a packet on both sides
    # of the forward hook so a missing route cannot masquerade as a drop.
    Path('/proc/sys/net/ipv4/ip_forward').write_text('1\n')
    ip('route','add','203.0.113.1/32','via',OTHER[1])
    for chain,priority in [('before','-6'),('after','0')]:
        run('nft',f'add chain inet coto_meter {chain} {{ type filter hook forward priority {priority}; }}')
        run('nft',f'add rule inet coto_meter {chain} ip daddr 203.0.113.1 counter')
    with endpoint(peer,LAN[1],0,UDP) as sock:
        ip('route','add','203.0.113.1/32','via',LAN[0])
        sock.sendto(b'test',('203.0.113.1',32123))
    select(node)
    for chain,n in [('before',1),('after',0)]:
        if f'counter packets {n} ' not in run('nft','list','chain','inet','coto_meter',chain):
            raise AssertionError('Unexpected forward counter: '+chain)
    print(f'PASS: {count} socket checks, syntax, early boot, reload, meter isolation and forwarding')

if __name__=='__main__':
    with isolated() as args:main(*args)
