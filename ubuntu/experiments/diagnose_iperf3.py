"""One bounded, recorded iperf3 calibration on a fresh Mininet network.

Default: Fat-tree H1 -> H16, five 30-second UDP runs at 5 Mbps.
Stop on the first invalid measurement; do not retry or combine old batches.
Run with sudo from a normal Ubuntu terminal after closing the current lab.
"""
import argparse
from datetime import datetime,timezone
from functools import partial
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pwd
import runpy
import shutil
import signal
import socket
import subprocess
import threading
import time
from urllib.request import ProxyHandler,build_opener

ROOT=Path(__file__).resolve().parents[1]
LOCAL=build_opener(ProxyHandler({}))


def api(path):
    with LOCAL.open('http://127.0.0.1:8080/'+path,timeout=1.5) as response:
        return json.load(response)


def wait_for(check,child,label,timeout=50):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        if child.poll() is not None:raise RuntimeError('Controller exited during '+label)
        try:
            value=check()
            if value:return value
        except (OSError,ValueError,KeyError):pass
        time.sleep(.25)
    raise RuntimeError('Timed out waiting for '+label)


def guest_timing_snapshot():
    # Read-only guest evidence: clocks, aggregate CPU scheduling and pressure.
    # These do not establish a Windows/VirtualBox root cause on their own.
    result={'monotonic_raw':time.clock_gettime(time.CLOCK_MONOTONIC_RAW),
            'boottime':time.clock_gettime(time.CLOCK_BOOTTIME)}
    for label,path in [('cpu_stat','/proc/stat'),('cpu_pressure','/proc/pressure/cpu'),
                       ('io_pressure','/proc/pressure/io'),('memory_pressure','/proc/pressure/memory')]:
        try:
            lines=Path(path).read_text().splitlines()
            if label=='cpu_stat':
                lines=[line for line in lines if line.startswith(('cpu ', 'ctxt ', 'procs_running ', 'procs_blocked '))]
            result[label]=lines
        except OSError as exc:result[label+'_error']=repr(exc)
    return result


def collect_kernel_timing_messages(folder,report):
    # Executed by the root diagnostic, only for this run's time range.
    # Do not read user/application journals or change journal permissions.
    if not shutil.which('journalctl'):
        report['kernel_timing_messages_unavailable']='journalctl not installed'
        return
    try:
        completed=subprocess.run(['journalctl','-k','--since','@'+str(report['started_unix']),
                                  '--until','@'+str(time.time()),'--no-pager','-q',
                                  '--output','short-unix','-n','200'],
                                 capture_output=True,text=True,timeout=3)
        import re
        selected=[line for line in completed.stdout.splitlines() if re.search(
            r'clocksource|\btsc\b|watchdog|lockup|blocked for|out of memory|oom-kill|thermal|suspend|resume|vbox',line,re.I)]
        (folder/'kernel-timing.log').write_text('\n'.join(selected)+'\n')
        report['kernel_timing_messages_count']=len(selected)
        report['kernel_timing_journal_returncode']=completed.returncode
        if completed.stderr:report['kernel_timing_journal_note']=completed.stderr.strip()[:500]
    except (OSError,subprocess.TimeoutExpired) as exc:
        report['kernel_timing_messages_unavailable']=repr(exc)


def collect_sample(pair,child):
    row=dict(unix=time.time(),monotonic=time.monotonic(),guest_timing=guest_timing_snapshot())
    for name,path in [('status','sdn/status'),('topology','topology'),('bandwidth','sdn/bandwidth'),('flows','flows')]:
        try:
            value=api(path)
            if name=='flows':
                value=dict(flow_scope=value.get('flow_scope'),total_flows=value.get('total_flows'),
                           flows=[f for f in value.get('flows',[]) if
                                  (f.get('src_mac'),f.get('dst_mac')) in (pair,tuple(reversed(pair)))])
            row[name]=value
        except (OSError,ValueError) as exc:row[name+'_error']=repr(exc)
    row['load_average']=os.getloadavg()
    try:row['controller_proc_stat']=(Path('/proc')/str(child.pid)/'stat').read_text()
    except OSError as exc:row['controller_proc_error']=repr(exc)
    row['finished_monotonic']=time.monotonic()
    return row


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--topology',choices=['fattree','grid'],default='fattree')
    parser.add_argument('--runs',type=int,choices=[1,5],default=5,
                        help='1 is a diagnostic probe; 5 is a fresh coursework batch')
    args=parser.parse_args()
    if os.geteuid()!=0 or not os.environ.get('SUDO_USER'):
        parser.error('Use sudo from your normal Ubuntu terminal.')
    account=pwd.getpwnam(os.environ['SUDO_USER'])
    manager=Path(account.pw_dir)/'sdn-lab/.venv/bin/osken-manager'
    if not manager.is_file() or not shutil.which('iperf3'):
        raise SystemExit('Existing osken-manager and iperf3 are required; nothing is installed automatically.')
    bridges=subprocess.check_output(['ovs-vsctl','--timeout=3','list-br'],text=True).split()
    if bridges:raise SystemExit('Existing OVS bridges: close the current lab first: '+str(bridges))
    for port in (6653,8080):
        with socket.socket() as sock:sock.bind(('127.0.0.1',port))
    from mininet.net import Mininet
    from mininet.node import RemoteController,OVSSwitch
    spec=importlib.util.spec_from_file_location('diagnostic_topology',ROOT/'vm-source/custom_topology.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    topo=module.FatTree4 if args.topology=='fattree' else module.MyNetwork
    switches,links,target=(20,32,'h16') if args.topology=='fattree' else (6,7,'h6')
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    folder=ROOT/'experiments/results'/('iperf3-diagnostic-'+stamp);folder.mkdir(exist_ok=False)
    report=dict(test_kind='real_mininet_iperf3_diagnostic',topology=args.topology,source='h1',target=target,
                requested_runs=args.runs,requested_bps=5000000,duration_seconds=30,
                poll_seconds=5,started_unix=time.time(),started_monotonic=time.monotonic(),
                passed=False,pcap_scope='local OpenFlow and the two experiment host interfaces only')
    report['source_sha256']={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in
                            [ROOT/'vm-source/rest_api_controller.py',ROOT/'vm-source/custom_topology.py',
                             ROOT/'experiments/bandwidth_accuracy.py',ROOT/'experiments/diagnose_iperf3.py']}
    report['iperf3_version']=subprocess.check_output(['iperf3','--version'],text=True,stderr=subprocess.STDOUT)
    config=folder/'logging.ini';config.write_text('''[loggers]
keys=root
[handlers]
keys=console
[formatters]
keys=timed
[logger_root]
level=INFO
handlers=console
[handler_console]
class=StreamHandler
level=INFO
formatter=timed
args=(sys.stderr,)
[formatter_timed]
format=%(created).6f %(levelname)s %(name)s %(message)s
''')
    child=net=thread=None;captures=[];streams=[];stop=threading.Event();success=False
    print('Diagnostic folder:',folder,flush=True)
    print('One fresh network; UDP 5 Mbps, 30 s per run; stop at the first failed measurement.',flush=True)

    def capture(label,host=None):
        executable=shutil.which('tcpdump')
        if not executable:
            report.setdefault('capture_unavailable',[]).append(label);return
        errors=(folder/(label+'.capture.log')).open('w');streams.append(errors)
        command=[executable,'-n','-U','-Z','root','-i',str(host.defaultIntf()) if host else 'lo',
                 '-s','128' if host else '0','-w',str(folder/(label+'.pcap'))]
        command+=['arp or (tcp portrange 5710-5714) or (udp portrange 5710-5714)'] if host else ['tcp port 6653']
        proc=host.popen(command,stdout=subprocess.DEVNULL,stderr=errors) if host else subprocess.Popen(command,stdout=subprocess.DEVNULL,stderr=errors)
        captures.append((label,proc));time.sleep(.2)
        if proc.poll() is not None:report.setdefault('capture_errors',[]).append(dict(label=label,returncode=proc.returncode))

    try:
        log=(folder/'controller.log').open('w');streams.append(log)
        env=dict(os.environ,SDN_TOPOLOGY='auto',SDN_LINK_CAPACITY_MBPS='100',SDN_ROUTING_MODE='balanced',
                 SDN_POLL_INTERVAL='5',SDN_CONGESTION_PERCENT='70',SDN_TRACE_DETECTION='0',PYTHONDONTWRITEBYTECODE='1')
        child=subprocess.Popen([str(manager),'--observe-links','--ofp-tcp-listen-port','6653',
                                '--log-config-file',str(config),str(ROOT/'vm-source/rest_api_controller.py')],
                               cwd=ROOT,env=env,user=account.pw_uid,group=account.pw_gid,extra_groups=[],
                               stdout=log,stderr=subprocess.STDOUT)
        report['controller_pid']=child.pid
        wait_for(lambda:api('sdn/status')['switches']==0,child,'controller startup')
        capture('openflow')
        net=Mininet(topo=topo(),build=False,controller=None,
                    switch=partial(OVSSwitch,protocols='OpenFlow13'),autoSetMacs=True)
        net.addController('c0',controller=RemoteController,ip='127.0.0.1',port=6653)
        net.build();net.start()
        def discovered():
            s=api('sdn/status')
            return s if s['switches']==switches and s['links']==links and s['discovery_ready'] else None
        report['discovered']=wait_for(discovered,child,'topology discovery')
        report['first_ping_loss_percent']=net.pingAll(timeout='2')
        report['warm_ping_loss_percent']=net.pingAll(timeout='2')
        if report['warm_ping_loss_percent']!=0:raise RuntimeError('Warm ping failed; no traffic test started')
        capture('sender',net['h1']);capture('receiver',net[target])
        pair=(net['h1'].MAC().lower(),net[target].MAC().lower())
        def recorder():
            with (folder/'observations.jsonl').open('w') as stream:
                while not stop.is_set():
                    stream.write(json.dumps(collect_sample(pair,child))+'\n');stream.flush()
                    stop.wait(1)
        thread=threading.Thread(target=recorder,daemon=True);thread.start()
        report['before_calibration']=collect_sample(pair,child)
        # Establish baseline counter intervals before launching the measurement.
        def baseline():
            status=api('sdn/status');rows=api('sdn/bandwidth')['ports']
            directions={(p['switch'],p['neighbor']) for p in rows if p.get('neighbor')}
            return bool(status['discovery_ready'] and len(directions)==2*links)
        wait_for(baseline,child,'initial port counter baselines',timeout=20)
        helpers=runpy.run_path(str(ROOT/'experiments/bandwidth_accuracy.py'))
        measurement=helpers['run'](net,target_name=target,runs=args.runs,output_dir=folder)
        report['accuracy_file']=measurement['saved_file']
        report['after_calibration']=collect_sample(pair,child)
        completed=[t for t in measurement['trials'] if 'error_percent' in t]
        report['completed_runs']=len(completed)
        report['calibration_outcome']=measurement.get('outcome')
        if measurement.get('error'):
            report['failure_code']=measurement.get('failure_code')
            report['failure_details']=measurement.get('failure_details',{})
            raise RuntimeError('Calibration stopped at %s: %s' %
                               (measurement.get('error_stage'),measurement['error']))
        if len(completed)!=args.runs:raise RuntimeError('Requested runs were not all completed')
        if any(t['error_percent']>=10 for t in completed):raise RuntimeError('A monitoring error was not below 10%; raw data retained')
        report['mean_error_percent']=measurement['mean_error_percent']
        report['sd_error_percent']=measurement['sd_error_percent']
        report['passed']=True;success=True
        print('PASS: completed %d/%d fresh runs; each monitoring error <10%%.' % (len(completed),args.runs),flush=True)
    except BaseException as exc:
        report['error']=repr(exc);report['error_unix']=time.time();report['error_monotonic']=time.monotonic()
        if child is not None and child.poll() is None:
            report['snapshot_before_cleanup']=collect_sample(
                ('00:00:00:00:00:01','00:00:00:00:00:'+('10' if target=='h16' else '06')),child)
        label={'invalid_measurement':'INVALID MEASUREMENT',
               'process_failure':'IPERF PROCESS FAILED',
               'interrupted':'INTERRUPTED'}.get(report.get('calibration_outcome'),'STOPPED')
        print(label+':',repr(exc),'— keeping partial results; no automatic retry.',flush=True)
    finally:
        stop.set()
        if thread is not None:thread.join(timeout=8);report['sampler_stopped']=not thread.is_alive()
        report['captures']=[]
        for label,proc in captures:
            if proc.poll() is None:
                proc.send_signal(signal.SIGINT)
                try:proc.wait(timeout=3)
                except subprocess.TimeoutExpired:proc.kill();proc.wait()
            report['captures'].append(dict(label=label,returncode=proc.returncode))
        try:
            if net is not None:net.stop()
        except Exception as exc:report['network_cleanup_error']=repr(exc)
        if child is not None:
            child.terminate()
            try:child.wait(timeout=5)
            except subprocess.TimeoutExpired:child.kill();child.wait()
        for stream in streams:stream.close()
        collect_kernel_timing_messages(folder,report)
        report['finished_unix']=time.time();report['finished_monotonic']=time.monotonic()
        (folder/'diagnostic.json').write_text(json.dumps(report,indent=2)+'\n')
        for path in folder.rglob('*'):os.chown(path,account.pw_uid,account.pw_gid)
        os.chown(folder,account.pw_uid,account.pw_gid)
        print('Saved diagnostic:',folder/'diagnostic.json',flush=True)
        print('Controller, observations, client/server output and available packet traces are saved together.',flush=True)
    return 0 if success else 1


if __name__=='__main__':raise SystemExit(main())
