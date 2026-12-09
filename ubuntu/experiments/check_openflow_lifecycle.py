"""Real controller-process/OpenFlow lifecycle smoke test, with synthetic switches.

This does not run Mininet, emulate traffic shaping, or measure performance.
It binds no switch listen ports and only connects to the local controller it owns.
"""
import ast
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import tempfile
import threading
import time
import urllib.request
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def api(path):
    with LOCAL.open('http://127.0.0.1:8080/' + path, timeout=2) as response:
        return json.load(response)


def wait_for(check, description, timeout=35):
    end = time.monotonic() + timeout
    last = None
    while time.monotonic() < end:
        try:
            last = check()
            if last:
                return last
        except (OSError, KeyError, ValueError) as exc:
            last = repr(exc)
        time.sleep(.15)
    raise RuntimeError(f'Timed out: {description}; last={last!r}')


def mac_bytes(text):
    return bytes.fromhex(text.replace(':', ''))


def arp_frame(mac, address, target, reply=False, target_mac='ff:ff:ff:ff:ff:ff'):
    source = mac_bytes(mac); destination = mac_bytes(target_mac)
    ethernet = destination + source + struct.pack('!H', 0x0806)
    return ethernet + struct.pack('!HHBBH6s4s6s4s', 1, 0x0800, 6, 4,
                                  2 if reply else 1, source, socket.inet_aton(address),
                                  destination if reply else b'\0'*6, socket.inet_aton(target))


def fields(match):
    length = struct.unpack_from('!H', match, 2)[0]
    result = {}; offset = 4
    while offset < length:
        header = struct.unpack_from('!I', match, offset)[0]
        size = header & 255
        result[(header >> 9) & 127] = match[offset+4:offset+4+size]
        offset += 4 + size
    return result


class Switch:
    def __init__(self, net, dpid, ports):
        self.net, self.dpid, self.ports = net, dpid, ports
        self.sock = None; self.lock = threading.Lock(); self.rules = {}; self.active = True
        self.thread = threading.Thread(target=self.read_loop, daemon=True)

    def send(self, kind, payload=b'', xid=0):
        with self.lock:
            if not self.active or self.sock is None:
                return
            try:
                self.sock.sendall(struct.pack('!BBHI', 4, kind, 8+len(payload), xid) + payload)
            except OSError:
                if not self.net.closing:
                    raise

    def packet_in(self, incoming, frame):
        match = struct.pack('!HHII', 1, 12, 0x80000004, incoming) + b'\0'*4
        body = struct.pack('!IHBBQ', 0xffffffff, len(frame), 0, 0, 0)
        self.send(10, body + match + b'\0'*2 + frame)

    def read_exact(self, count):
        result = b''
        while len(result) < count and self.active:
            try:
                chunk = self.sock.recv(count-len(result))
            except socket.timeout:
                continue
            if not chunk:
                raise EOFError('Controller closed connection')
            result += chunk
        if len(result) != count:
            raise EOFError('Switch stopped')
        return result

    def read_loop(self):
        try:
            while self.active:
                version, kind, length, xid = struct.unpack('!BBHI', self.read_exact(8))
                payload = self.read_exact(length-8)
                if kind == 0:
                    self.send(0)
                elif kind == 2:
                    self.send(3, payload, xid)
                elif kind == 5:
                    self.send(6, struct.pack('!QIBB2xII', self.dpid, 256, 1, 0, 0x4f, 0), xid)
                elif kind == 18:
                    subtype = struct.unpack_from('!H', payload)[0]
                    body = b''
                    if subtype == 13:
                        for number in self.ports:
                            value = (self.net.salt*1000000+self.dpid*256+number) & ((1<<40)-1)
                            mac = b'\x02'+value.to_bytes(5,'big')
                            name = f's{self.dpid}-eth{number}'.encode()[:15].ljust(16,b'\0')
                            body += struct.pack('!I4x6s2x16sIIIIIIII', number, mac, name,
                                                0,0,32,32,32,32,100000,100000)
                    elif subtype == 1:
                        for rule in list(self.rules.values()):
                            priority, match, instructions, started = rule
                            length = 48+len(match)+len(instructions)
                            body += struct.pack('!HBxIIHHHH4xQQQ', length,0,
                                                int(time.monotonic()-started),0,priority,0,0,0,0,0,0)
                            body += match + instructions
                    self.send(19, struct.pack('!HH4x',subtype,0)+body, xid)
                elif kind == 14:
                    command = payload[17]
                    priority = struct.unpack_from('!H',payload,22)[0]
                    match_length = struct.unpack_from('!H',payload,42)[0]
                    padded = (match_length+7)//8*8
                    match = payload[40:40+padded]; criteria = fields(match)
                    key = priority, tuple(sorted(criteria.items()))
                    if command == 0:
                        self.rules[key] = (priority,match,payload[40+padded:],time.monotonic())
                    elif command in (3,4):
                        for old, rule in list(self.rules.items()):
                            current = fields(rule[1])
                            if all(current.get(k)==v for k,v in criteria.items()) and (command==3 or priority==rule[0]):
                                del self.rules[old]
                elif kind == 20:
                    self.send(21, xid=xid)
                elif kind == 13:
                    size = struct.unpack_from('!H',payload,8)[0]
                    actions = payload[16:16+size]; frame = payload[16+size:]; offset = 0
                    while offset < len(actions):
                        action, length = struct.unpack_from('!HH',actions,offset)
                        if action == 0:
                            output = struct.unpack_from('!I',actions,offset+4)[0]
                            self.net.deliver(self.dpid, output, frame)
                        offset += length
        except (OSError, EOFError) as exc:
            if not self.net.closing:
                self.net.errors.append(repr(exc))
        except Exception as exc:
            self.net.errors.append(repr(exc))


class Topology:
    def __init__(self):
        self.switches = []; self.hosts = []; self.links = []; self.counts = {}
        self.build()

    def addSwitch(self,name):
        self.switches.append(name); return name

    def addHost(self,name):
        self.hosts.append(name); return name

    def addLink(self,a,b,**kwargs):
        for node in (a,b): self.counts[node] = self.counts.get(node,0)+1
        self.links.append((a,b,self.counts[a],self.counts[b]))


def topologies():
    tree = ast.parse((ROOT/'vm-source/custom_topology.py').read_text())
    tree.body = [n for n in tree.body if isinstance(n,ast.ClassDef) and n.name in ('MyNetwork','FatTree4')]
    scope = {'Topo':Topology,'LabTCLink':object}
    exec(compile(tree,'topology_fixture','exec'),scope)
    class Custom(Topology):
        def build(self):
            for switch in ('s101','s205','s900'):self.addSwitch(switch)
            self.addHost('h1');self.addHost('h2')
            self.addLink('s101','s205');self.addLink('s205','s900')
            self.addLink('h1','s101');self.addLink('h2','s900')
    return [('grid',scope['MyNetwork']()),('fattree',scope['FatTree4']()),('custom',Custom())]


class Network:
    def __init__(self, topology, salt, subnet):
        self.salt = salt; self.closing = False; self.errors = []; self.links = {}; self.hosts = {}
        self.switches = {int(name[1:]):Switch(self,int(name[1:]),range(1,topology.counts[name]+1))
                         for name in topology.switches}
        self.edge_count = 0
        for a,b,pa,pb in topology.links:
            if a.startswith('s') and b.startswith('s'):
                ia,ib = int(a[1:]),int(b[1:]);self.edge_count += 1
                self.links[(ia,pa)] = (ib,pb);self.links[(ib,pb)] = (ia,pa)
            else:
                host,switch,port = (a,b,pb) if a.startswith('h') else (b,a,pa)
                number=int(host[1:]);mac=f'00:00:00:00:00:{number:02x}'
                self.hosts[(int(switch[1:]),port)] = dict(name=host,mac=mac,ip=subnet+str(number))
        for switch in self.switches.values():
            switch.sock = socket.create_connection(('127.0.0.1',6653),timeout=2)
            switch.sock.settimeout(.2);switch.thread.start()

    def deliver(self, dpid, output, frame):
        if self.closing:return
        edge = self.links.get((dpid,output))
        if edge:
            self.switches[edge[0]].packet_in(edge[1],frame)
            return
        host = self.hosts.get((dpid,output))
        if host and len(frame)>=42 and frame[12:14]==b'\x08\x06':
            opcode=struct.unpack_from('!H',frame,20)[0]
            target=socket.inet_ntoa(frame[38:42])
            if opcode==1 and target==host['ip']:
                probe_mac=':'.join(f'{b:02x}' for b in frame[22:28]);probe_ip=socket.inet_ntoa(frame[28:32])
                response=arp_frame(host['mac'],host['ip'],probe_ip,reply=True,target_mac=probe_mac)
                self.switches[dpid].packet_in(output,response)

    def close(self):
        self.closing=True
        for switch in self.switches.values():
            switch.active=False
            if switch.sock is not None:
                try:switch.sock.shutdown(socket.SHUT_RDWR)
                except OSError:pass
                switch.sock.close()
        for switch in self.switches.values():switch.thread.join(timeout=2)


def main():
    for port in (6653,8080):
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',port))  # Refuse to touch an existing controller.
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    output=ROOT/'experiments/results'/('controller-lifecycle-'+stamp+'.json')
    logfile=output.with_suffix('.log')
    result=dict(test_kind='synthetic_openflow_switches_real_osken_process',mininet=False,
                performance_measurement=False,phases=[],controller_pid=None)
    env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',SDN_POLL_INTERVAL='2',SDN_TOPOLOGY='auto')
    child=None;network=None
    try:
        with logfile.open('w') as log:
            child=subprocess.Popen(['bash',str(ROOT/'run.sh'),'controller'],cwd=ROOT,
                                   env=env,stdout=log,stderr=subprocess.STDOUT)
            result['controller_pid']=child.pid
            wait_for(lambda:api('sdn/status')['switches']==0,'controller startup',timeout=15)
            for generation,(name,topology) in enumerate(topologies(),1):
                network=Network(topology,generation,'192.168.50.' if name=='custom' else '10.0.0.')
                def discovered():
                    status=api('sdn/status')
                    return (status['switches']==len(network.switches) and status['links']==network.edge_count
                            and status['discovery_ready'] and status)
                status=wait_for(discovered,name+' discovery')
                assert status['network_generation']==generation,status
                hosts=list(network.hosts.items());(source_port,source),(target_port,target)=hosts[0],hosts[-1]
                # Repeated bounded ARP covers startup ordering without warm-up traffic.
                def learned():
                    network.switches[source_port[0]].packet_in(source_port[1],arp_frame(source['mac'],source['ip'],target['ip']))
                    flows=api('flows')['flows']
                    flow=next((f for f in flows if f['src_mac']==source['mac'] and f['dst_mac']==target['mac']),None)
                    return flow if flow and flow['installed_path'] else None
                flow=wait_for(learned,name+' ARP and forwarding rules',timeout=15)
                assert flow['installed_priority']==20,flow
                route=flow['installed_path']
                assert route[0]==source_port[0] and route[-1]==target_port[0]
                for a,b in zip(route,route[1:]):
                    assert any(s==a and peer[0]==b for (s,_),peer in network.links.items()),route
                assert child.poll() is None
                assert not network.errors,network.errors
                result['phases'].append(dict(name=name,status=status,path=route,priority=20,
                                             same_controller_pid=child.pid))
                print(name,status['switches'],status['links'],'route',route,'PID',child.pid,flush=True)
                network.close();network=None
                def empty():
                    s=api('sdn/status')
                    return s if (s['switches'],s['links'],s['hosts'])==(0,0,0) and not s['discovery_ready'] else None
                empty_status=wait_for(empty,'empty controller after '+name)
                assert not api('flows')['flows']
                assert not api('sdn/bandwidth')['ports']
                result['phases'][-1]['after_disconnect']=empty_status
            result['passed']=True
    except BaseException as exc:
        result['passed']=False;result['error']=repr(exc)
        raise
    finally:
        if network is not None:network.close()
        if child is not None:
            child.terminate()
            try:child.wait(timeout=5)
            except subprocess.TimeoutExpired:child.kill();child.wait()
        output.write_text(json.dumps(result,indent=2)+'\n')
        print('Saved:',output,flush=True)


if __name__=='__main__':main()
