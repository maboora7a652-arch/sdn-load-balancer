"""Bounded localhost diagnostic, independent of Mininet and the controller."""
from pathlib import Path
import json,time,threading,subprocess,socket,os
from datetime import datetime,timezone

root=Path('/home/fouad/sdn-review-20261207-174946')
folder=root/'experiments/results'/('loopback-timing-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
folder.mkdir(exist_ok=False)
done=threading.Event();gap_events=[];trials=[];previous=None

def monitor():
    previous=None
    with (folder/'timing.jsonl').open('w') as stream:
        while not done.is_set():
            row=dict(unix=time.time(),monotonic=time.monotonic(),raw=time.clock_gettime(time.CLOCK_MONOTONIC_RAW),boottime=time.clock_gettime(time.CLOCK_BOOTTIME),load=os.getloadavg())
            row['cpu_stat']=Path('/proc/stat').read_text().splitlines()[0]
            row['pressure']={kind:Path('/proc/pressure'/Path(kind)).read_text().strip() for kind in ['cpu','io','memory']}
            if previous is not None:
                row['sampler_gap_seconds']=row['monotonic']-previous
                if row['sampler_gap_seconds']>1:
                    gap_events.append(dict(unix=row['unix'],gap_seconds=row['sampler_gap_seconds']))
            stream.write(json.dumps(row)+'\n');stream.flush();previous=row['monotonic'];done.wait(.2)

def stop(proc):
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:proc.wait(timeout=3)
        except subprocess.TimeoutExpired:proc.kill();proc.wait()

thread=threading.Thread(target=monitor,daemon=True);thread.start()
print('FOLDER',folder,flush=True)
error=None
try:
    for i in range(1,6):
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        server=client=None
        trial=dict(trial=i,started_unix=time.time(),started_monotonic=time.monotonic(),port=port)
        trials.append(trial)
        print('Starting loopback trial',i,flush=True)
        with (folder/f'server-{i}.json').open('w') as rx,(folder/f'client-{i}.json').open('w') as tx:
            try:
                server=subprocess.Popen(['iperf3','-s','-1','-J','-B','127.0.0.1','-p',str(port)],stdout=rx,stderr=subprocess.STDOUT)
                time.sleep(.3)
                if server.poll() is not None:raise RuntimeError('Local server exited before client')
                client=subprocess.Popen(['iperf3','-c','127.0.0.1','-p',str(port),'-u','-b','5000000','-l','1400','-i','1','-t','30','-J'],stdout=tx,stderr=subprocess.STDOUT)
                trial['client_rc']=client.wait(timeout=60)
                try:trial['server_rc']=server.wait(timeout=2)
                except subprocess.TimeoutExpired:trial['server_exit_timeout']=True
            finally:
                trial['terminated_by_cleanup']=[name for name,proc in [('client',client),('server',server)] if proc is not None and proc.poll() is None]
                stop(client);stop(server)
                trial['client_final_rc']=None if client is None else client.poll()
                trial['server_final_rc']=None if server is None else server.poll()
                trial['finished_monotonic']=time.monotonic()
        output=json.loads((folder/f'client-{i}.json').read_text())
        if 'error' in output:raise RuntimeError(output['error'])
        intervals=[s['sum']for s in output['intervals']]
        selected=[s for s in intervals if s['start']>=4.9 and s['end']<=25.1 and 0<s['end']-s['start']<2]
        trial['steady_selected_duration_seconds']=sum(s['end']-s['start']for s in selected)
        trial['max_iperf_interval_seconds']=max(s['end']-s['start']for s in intervals)
        trial['irregular_intervals']=[s for s in intervals if s['end']-s['start']>=2]
        print('Finished',i,'client/server',trial['client_final_rc'],trial['server_final_rc'],'max interval',trial['max_iperf_interval_seconds'],'selected seconds',trial['steady_selected_duration_seconds'],flush=True)
        time.sleep(.5)
except BaseException as exc:
    error=repr(exc);print('ERROR',error,flush=True)
finally:
    done.set();thread.join(timeout=3)
    report=dict(test_kind='localhost_udp_iperf3_and_guest_timing_probe',mininet=False,controller=False,runs=5,duration_seconds=30,requested_bps=5000000,trials=trials,error=error,sampler_gap_events=gap_events,limits='Diagnostic outside Mininet. No controller/C4 monitoring errors are measured, no pooling with coursework batches, and absence of a stall does not exclude an intermittent VM/host problem.')
    (folder/'result.json').write_text(json.dumps(report,indent=2)+'\n')
    print('SAVED',folder/'result.json','GAPS',gap_events,flush=True)
