"""Bounded manual Mininet check: grid -> fat-tree -> custom -> grid, one controller.

Run with sudo from the Ubuntu terminal. Refuses existing OVS bridges/controllers.
No mn -c, link cuts, iperf traffic, or dependency installation.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pwd
import socket
import subprocess
import time
from datetime import datetime, timezone
from functools import partial
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
LOCAL = build_opener(ProxyHandler({}))


def api(path):
    with LOCAL.open('http://127.0.0.1:8080/'+path,timeout=3) as response:
        return json.load(response)


def wait_for(check, child, label, timeout=50):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        if child.poll() is not None:
            raise RuntimeError('Controller exited while waiting for '+label)
        try:
            value=check()
            if value:return value
        except (OSError,KeyError,ValueError):pass
        time.sleep(.25)
    raise RuntimeError('Timed out waiting for '+label)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--topologies',nargs='+',choices=['grid','fattree','custom','grid_again'],
                        default=['grid','fattree','custom','grid_again'],
                        help='Ordered cases; use grid fattree for the bounded adoption check')
    args=parser.parse_args()
    if os.geteuid()!=0 or not os.environ.get('SUDO_USER'):
        parser.error('Run using sudo from your normal Ubuntu terminal.')
    account=pwd.getpwnam(os.environ['SUDO_USER'])
    manager=Path(account.pw_dir)/'sdn-lab/.venv/bin/osken-manager'
    if not manager.is_file():raise SystemExit('Existing OS-Ken environment was not found.')
    bridges=subprocess.check_output(['ovs-vsctl','--timeout=3','list-br'],text=True).split()
    if bridges:raise SystemExit('Existing OVS bridges found; close the current lab first: '+str(bridges))
    for port in (6653,8080):
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',port))

    from mininet.net import Mininet
    from mininet.node import OVSSwitch,RemoteController
    from mininet.topo import Topo
    source=ROOT/'vm-source/custom_topology.py'
    spec=importlib.util.spec_from_file_location('sdn_topology',source)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)

    class Custom(Topo):
        def build(self):
            switches=[self.addSwitch('s'+str(n),dpid=f'{n:016x}') for n in (101,205,900)]
            h1=self.addHost('h1',ip='192.168.50.1/24',mac='00:00:00:00:00:01')
            h2=self.addHost('h2',ip='192.168.50.2/24',mac='00:00:00:00:00:02')
            for a,b in zip(switches,switches[1:]):
                self.addLink(a,b,cls=module.LabTCLink,bw=100,delay='2ms')
            self.addLink(h1,switches[0]);self.addLink(h2,switches[-1])

    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    output=ROOT/'experiments/results'/('mininet-lifecycle-'+stamp+'.json')
    logfile=output.with_suffix('.log')
    result=dict(test_kind='real_mininet_topology_switching',performance_measurement=False,
                controller_pid=None,phases=[],passed=False,root=str(ROOT),
                requested_topologies=args.topologies,
                source_sha256={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest()
                               for p in [ROOT/'run.sh',ROOT/'vm-source/rest_api_controller.py',source]})
    child=net=None
    try:
        with logfile.open('w') as log:
            env=dict(os.environ,SDN_TOPOLOGY='auto',SDN_LINK_CAPACITY_MBPS='100',
                     SDN_ROUTING_MODE='balanced',SDN_POLL_INTERVAL='5',
                     SDN_CONGESTION_PERCENT='70',PYTHONDONTWRITEBYTECODE='1')
            child=subprocess.Popen([str(manager),'--observe-links','--ofp-tcp-listen-port','6653',
                                    str(ROOT/'vm-source/rest_api_controller.py')],
                                   cwd=ROOT,env=env,user=account.pw_uid,group=account.pw_gid,
                                   extra_groups=[],stdout=log,stderr=subprocess.STDOUT)
            result['controller_pid']=child.pid
            actual=[arg.decode()for arg in (Path('/proc')/str(child.pid)/'cmdline').read_bytes().split(b'\0')if arg]
            result['actual_controller_cmdline']=actual
            result['controller_source']=str(ROOT/'vm-source/rest_api_controller.py')
            if result['controller_source'] not in actual:
                raise RuntimeError('Actual controller process does not use this project source')
            wait_for(lambda:api('sdn/status')['switches']==0,child,'controller startup')
            cases=[('grid',module.MyNetwork,6,7,6),('fattree',module.FatTree4,20,32,16),
                   ('custom',Custom,3,2,2),('grid_again',module.MyNetwork,6,7,6)]
            available={case[0]:case for case in cases}
            cases=[available[name]for name in args.topologies]
            for generation,(name,topology,switches,links,hosts) in enumerate(cases,1):
                row=dict(name=name,expected=dict(switches=switches,links=links,hosts=hosts))
                result['phases'].append(row)
                print('\nStarting',name,'with the same controller PID',child.pid,flush=True)
                net=Mininet(topo=topology(),build=False,controller=None,
                            switch=partial(OVSSwitch,protocols='OpenFlow13'),autoSetMacs=True)
                net.addController('c0',controller=RemoteController,ip='127.0.0.1',port=6653)
                net.build();net.start()
                def discovered():
                    s=api('sdn/status')
                    return s if s['switches']==switches and s['links']==links and s['discovery_ready'] else None
                row['before_ping']=wait_for(discovered,child,name+' discovery')
                if row['before_ping']['network_generation']!=generation:
                    raise RuntimeError('Unexpected controller network generation')
                # Keep startup and warm connectivity separate; no hidden retries.
                row['cold_ping_loss_percent']=net.pingAll(timeout='2')
                row['warm_ping_loss_percent']=net.pingAll(timeout='2')
                row['after_ping']=api('sdn/status')
                row['flows']=api('flows');row['bandwidth']=api('sdn/bandwidth')
                if row['warm_ping_loss_percent']!=0:
                    raise RuntimeError('Warm connectivity failed on '+name)
                if row['after_ping']['hosts']!=hosts:
                    raise RuntimeError('Expected hosts were not all learned on '+name)
                net.stop();net=None
                def empty():
                    s=api('sdn/status')
                    return s if (s['switches'],s['links'],s['hosts'])==(0,0,0) else None
                row['after_disconnect']=wait_for(empty,child,name+' disconnection')
                if api('flows')['flows'] or api('sdn/bandwidth')['ports']:
                    raise RuntimeError('Old measurements survived network teardown')
                row['same_controller_pid']=child.pid
                print('Passed',name,'cold loss',row['cold_ping_loss_percent'],
                      'warm loss',row['warm_ping_loss_percent'],flush=True)
            result['passed']=True
    except BaseException as exc:
        result['error']=repr(exc)
        raise
    finally:
        try:
            if net is not None:net.stop()
        finally:
            if child is not None:
                child.terminate()
                try:child.wait(timeout=5)
                except subprocess.TimeoutExpired:child.kill();child.wait()
            output.write_text(json.dumps(result,indent=2)+'\n')
            for path in (output,logfile):
                if path.exists():os.chown(path,account.pw_uid,account.pw_gid)
            print('Saved:',output,flush=True)
            print('Controller log:',logfile,flush=True)


if __name__=='__main__':main()
