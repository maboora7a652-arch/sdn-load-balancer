"""Isolated runtime pause/revalidation check with synthetic OpenFlow switches.

Temporarily stops only the disposable controller child created by this test.
Does not pause the VM, run Mininet, modify OVS, or touch an existing controller.
"""
from datetime import datetime,timezone
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import signal
import socket
import struct
import subprocess
import time

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('pause_wire',ROOT/'experiments/check_openflow_lifecycle.py')
wire=importlib.util.module_from_spec(spec);spec.loader.exec_module(wire)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--topology',choices=['custom','fattree'],default='custom')
    parser.add_argument('--guarded-only',action='store_true')
    args=parser.parse_args()
    for port in (6653,8080):
        with socket.socket() as sock:sock.bind(('127.0.0.1',port))
    baseline=ROOT/'experiments/fixtures/controller-before-lldp-revalidation.py'
    current=ROOT/'vm-source/rest_api_controller.py'
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    folder=ROOT/'experiments/results'/('discovery-pause-'+stamp);folder.mkdir(exist_ok=False)
    results=dict(test_kind='synthetic_openflow_real_osken_child_pause',mininet=False,
                 vm_paused=False,pause_seconds=12,topology=args.topology,cases=[],passed=False)
    env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',SDN_TOPOLOGY='auto',
             SDN_POLL_INTERVAL='2',SDN_LINK_CAPACITY_MBPS='100')
    child=network=None
    try:
        cases=[('original_checker_pause',baseline,True,False),
               ('revalidated_checker_pause',current,True,False),
               ('revalidated_checker_real_missing_replies',current,True,True),
               ('port_status_down_without_pause',current,False,True)]
        if args.guarded_only:cases=cases[1:3]
        for index,(label,source,pause,cut) in enumerate(cases,1):
            row=dict(label=label,source_sha256=hashlib.sha256(source.read_bytes()).hexdigest())
            results['cases'].append(row)
            logfile=folder/(label+'.log')
            with logfile.open('w') as log:
                child=subprocess.Popen([str(Path.home()/'sdn-lab/.venv/bin/osken-manager'),'--observe-links',
                                        '--ofp-tcp-listen-port','6653',str(source)],cwd=ROOT,env=env,
                                       stdout=log,stderr=subprocess.STDOUT)
                row['owned_controller_pid']=child.pid
                wire.wait_for(lambda:wire.api('sdn/status')['switches']==0,label+' startup',timeout=15)
                network=wire.Network(wire.topologies()[1 if args.topology=='fattree' else 2][1],index,'192.168.50.')
                wire.wait_for(lambda:wire.api('sdn/status')['links']==network.edge_count and wire.api('sdn/status')['discovery_ready'],label+' discovery',timeout=20)
                row['before']=wire.api('sdn/status')
                edge=next(iter(network.links.items()))
                cut_pair={edge[0][0],edge[1][0]}
                if cut:
                    network.links.pop(edge[0]);network.links.pop(edge[1])
                if pause:
                    os.kill(child.pid,signal.SIGSTOP)
                    try:time.sleep(12)
                    finally:os.kill(child.pid,signal.SIGCONT)
                    time.sleep(2.5)
                else:
                    dpid,port=edge[0]
                    value=(network.salt*1000000+dpid*256+port)&((1<<40)-1)
                    desc=struct.pack('!I4x6s2x16sIIIIIIII',port,b'\x02'+value.to_bytes(5,'big'),
                                     ('s%d-eth%d'%(dpid,port)).encode().ljust(16,b'\0'),
                                     0,1,32,32,32,32,100000,100000)
                    network.switches[dpid].send(12,struct.pack('!B7x',2)+desc)
                    wire.wait_for(lambda:wire.api('sdn/status')['links']==network.edge_count-1,'PortStatus link deletion',timeout=3)
                row['after']=wire.api('sdn/status')
                text=logfile.read_text()
                row['link_removals_before_teardown']=text.count('Link removed:')
                row['revalidation_events']=text.count('LLDP_REVALIDATE')
                row['tracebacks_before_teardown']=text.count('Traceback')
                row['edges_after']=wire.api('topology')['links']
                if label=='original_checker_pause':
                    assert row['link_removals_before_teardown']>0,'Original checker did not reproduce false expiration'
                elif not cut:
                    assert row['after']['links']==network.edge_count and row['link_removals_before_teardown']==0,row
                    assert row['revalidation_events']>=1,row
                else:
                    assert row['after']['links']==network.edge_count-1,row
                    assert all({e['source'],e['destination']}!=cut_pair for e in row['edges_after']),row
                assert not network.errors,network.errors
                assert row['tracebacks_before_teardown']==0,row
                print('PASS',label,'links',row['after']['links'],'removals',row['link_removals_before_teardown'],
                      'revalidations',row['revalidation_events'],flush=True)
                network.close();network=None
                child.terminate();child.wait(timeout=5);child=None
            time.sleep(.3)
        results['passed']=True
    except BaseException as exc:
        results['error']=repr(exc)
        raise
    finally:
        if network is not None:network.close()
        if child is not None:
            try:os.kill(child.pid,signal.SIGCONT)
            except ProcessLookupError:pass
            child.terminate()
            try:child.wait(timeout=5)
            except subprocess.TimeoutExpired:child.kill();child.wait()
        (folder/'result.json').write_text(json.dumps(results,indent=2)+'\n')
        print('Saved:',folder/'result.json',flush=True)


if __name__=='__main__':main()
