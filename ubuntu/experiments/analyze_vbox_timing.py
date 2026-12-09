"""Correlate an existing VirtualBox host log with recorded guest diagnostics.

Read-only inputs. Relative log times are calibrated against its UTC Log opened
entry and independently checked against KVM wall-clock initialization entries.
Heartbeat recovery is evidence of delayed guest response, not proof of a
particular host resource or security feature causing the delay.
"""
from pathlib import Path
from datetime import datetime,timezone
import argparse,hashlib,json,re

def relative_seconds(line):
    match=re.match(r'(\d+):(\d+):(\d+\.\d+)',line)
    return int(match[1])*3600+int(match[2])*60+float(match[3])

def utc(epoch):
    return datetime.fromtimestamp(epoch,timezone.utc).isoformat()

def analyze(log,results):
    raw=log.read_bytes();lines=raw.decode(errors='replace').splitlines()
    opened=next(line for line in lines if 'Log opened 'in line)
    stamp=opened.split('Log opened ',1)[1].strip()
    stamp=re.sub(r'(\.\d{6})\d+Z',r'\1Z',stamp)
    origin=datetime.fromisoformat(stamp.replace('Z','+00:00')).timestamp()-relative_seconds(opened)
    anchors=[];heartbeats=[];lag_events=[];states=[]
    for number,line in enumerate(lines,1):
        if 'Enabled wall-clock struct.'in line:
            m=re.search(r'u32Sec=(\d+) u32Nano=(\d+)',line)
            if m:
                derived=int(m[1])+int(m[2])/1e9-relative_seconds(line)
                anchors.append(dict(line=number,origin_unix=derived,difference_from_header_seconds=derived-origin))
        if 'GuestHeartBeat: Guest is alive (gone 'in line:
            duration=int(re.search(r'gone ([\d ]+) ns',line)[1].replace(' ',''))/1e9
            end=origin+relative_seconds(line)
            heartbeats.append(dict(line=number,recovered_unix=end,recovered_utc=utc(end),heartbeat_missing_seconds=duration,raw_line=line))
        if 'TM: Giving up catch-up attempt'in line:
            lag_events.append(dict(line=number,utc=utc(origin+relative_seconds(line)),raw_line=line))
        if 'Changing the VM state from 'in line:
            states.append(dict(line=number,unix=origin+relative_seconds(line),raw_line=line))
    correlations=[]
    for folder in sorted(results.glob('iperf3-diagnostic-*')):
        try:
            diagnostic=json.loads((folder/'diagnostic.json').read_text())
            accuracy=json.loads((folder/Path(diagnostic['accuracy_file']).name).read_text())
            end=accuracy.get('error_monotonic') or accuracy['trials'][-1]['finished_monotonic']
            observations=[json.loads(line)for line in(folder/'observations.jsonl').read_text().splitlines()]
            active=[row for row in observations if accuracy['started_monotonic']<=row['monotonic']<=end]
            left,right=max(zip(active,active[1:]),key=lambda pair:pair[1]['monotonic']-pair[0]['monotonic'])
            seconds=right['monotonic']-left['monotonic']
            nearest=min(heartbeats,key=lambda event:abs(event['recovered_unix']-right['unix']))
        except (OSError,ValueError,KeyError,IndexError):continue
        delta=nearest['recovered_unix']-right['unix']
        correlations.append(dict(batch=folder.name,passed=diagnostic['passed'],completed_runs=diagnostic['completed_runs'],largest_guest_observer_gap_seconds=seconds,guest_observer_gap_unix=[left['unix'],right['unix']],guest_observer_resumed_utc=utc(right['unix']),nearest_host_heartbeat=nearest,host_heartbeat_recovery_minus_guest_observer_seconds=delta,temporal_match=seconds>=2 and abs(delta)<=2,vm_state_changes_during_calibration=[state for state in states if accuracy['started_unix']<=state['unix']<=right['unix']]))
    def evidence(needle):
        return [dict(line=n,raw_line=line)for n,line in enumerate(lines,1)if needle in line]
    return dict(host_log_name=log.name,host_log_sha256=hashlib.sha256(raw).hexdigest(),host_log_bytes=len(raw),relative_log_origin_utc=utc(origin),wall_clock_anchor_checks=anchors,heartbeats=heartbeats,correlations=correlations,execution_evidence={key:evidence(needle)for key,needle in [('fallback','Attempting fall back to NEM'),('hypervisor','WHvCapabilityCodeHypervisorPresent'),('slow_mode','Snail execution mode is active'),('mode_warning','not able to run at its full potential'),('startup_memory','Host RAM:'),('vm_memory','  RamSize '),('vm_cpus','  NumCPUs '),('cpu_cap','CpuExecutionCap'),('memory_integrity','Memory Integrity')]},virtual_timer_lag_events=lag_events,limits=['Heartbeat loss is not proof of intentional pause, a specific scheduler defect, memory paging, or a security-feature root cause.','Startup free RAM is a historical snapshot, not host memory usage at the later errors.','Virtual timer catch-up lag is not a direct duration of a VM freeze.','No guest/host settings were changed, no new traffic test was run, and no metrics from different batches were pooled.'])

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('log',type=Path)
    parser.add_argument('--results',type=Path,default=Path(__file__).resolve().parent/'results')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();report=analyze(args.log,args.results)
    args.output.write_text(json.dumps(report,indent=2)+'\n')
    print('Saved derived analysis:',args.output)
    for match in report['correlations']:
        if match['temporal_match']:
            print(match['batch'],'guest gap',round(match['largest_guest_observer_gap_seconds'],3),'host recovery delta',round(match['host_heartbeat_recovery_minus_guest_observer_seconds'],3),'seconds')
