"""Real local iperf3 process checks, without Mininet or controller metrics."""
from pathlib import Path
from datetime import datetime,timezone
import hashlib,json,os,runpy,shutil,socket,subprocess,sys,time

ROOT=Path(__file__).resolve().parents[1]


class LocalHost:
    def cmd(self,command):
        return subprocess.check_output(command,shell=True,text=True,stderr=subprocess.STDOUT)


def main():
    if not all(shutil.which(name)for name in ['iperf3','ss']):
        raise SystemExit('Existing iperf3 and ss are required; nothing is installed.')
    script=runpy.run_path(str(ROOT/'experiments/bandwidth_accuracy.py'))
    folder=ROOT/'experiments/results'/('iperf-startup-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    folder.mkdir(exist_ok=False)
    report=dict(test_kind='real_local_iperf3_process_startup',mininet=False,
                controller=False,calibration=False,cases=[],passed=False,
                source_sha256=hashlib.sha256((ROOT/'experiments/bandwidth_accuracy.py').read_bytes()).hexdigest())
    owned=[];host=LocalHost()
    try:
        with socket.socket()as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        with (folder/'receiver.json').open('w')as rx,(folder/'sender.json').open('w')as tx:
            start=time.monotonic()
            # Real server deliberately starts after the previous fixed0.6s wait.
            server=subprocess.Popen([sys.executable,'-c',
                'import os,sys,time;time.sleep(1.1);os.execvp(sys.argv[1],sys.argv[1:])',
                'iperf3','-s','-1','-J','-B','127.0.0.1','-p',str(port)],stdout=rx,stderr=subprocess.STDOUT)
            owned.append(server);time.sleep(.6)
            old_would_proceed=server.poll()is None
            listening_at_old_deadline=bool(host.cmd("ss -H -ltn 'sport = :%d'"%port).strip())
            assert old_would_proceed and not listening_at_old_deadline
            script['wait_receiver_ready'](host,server,port)
            ready=time.monotonic()
            client=subprocess.Popen(['iperf3','-c','127.0.0.1','-p',str(port),'-u','-b','5000000',
                                     '-l','1400','-i','1','-t','1','-J'],stdout=tx,stderr=subprocess.STDOUT)
            owned.append(client);assert client.wait(timeout=10)==0
            trial={};script['finish_receiver'](server,client,trial);assert server.poll()==0
            report['cases'].append(dict(case='delayed_real_listener',old_alive_check_would_proceed=True,
                listener_missing_at_old_deadline=True,actual_ready_after_seconds=ready-start,
                client_returncode=client.returncode,server_returncode=server.returncode))
        data=json.loads((folder/'sender.json').read_text());assert 'error'not in data and data.get('end')
        for label,command,timeout,expected in [
            ('server_exits_before_listening',[sys.executable,'-c','import sys;sys.exit(7)'],1,'receiver_start_failed'),
            ('alive_but_never_listens',[sys.executable,'-c','import time;time.sleep(5)'],.3,'receiver_not_listening')]:
            proc=subprocess.Popen(command,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);owned.append(proc)
            started=time.monotonic()
            try:script['wait_receiver_ready'](host,proc,port,timeout=timeout)
            except script['CalibrationFailure']as exc:
                assert exc.code==expected
                report['cases'].append(dict(case=label,code=exc.code,elapsed_seconds=time.monotonic()-started))
            else:raise AssertionError('Invalid server was accepted')
            finally:script['stop'](proc)
        report['passed']=True
    except BaseException as exc:
        report['error']=repr(exc)
        raise
    finally:
        for proc in owned:script['stop'](proc)
        report['all_owned_processes_exited']=all(proc.poll()is not None for proc in owned)
        (folder/'result.json').write_text(json.dumps(report,indent=2)+'\n')
        print('Saved:',folder/'result.json',flush=True)
        print('Passed:',report['passed'],'Mininet:',False,'calibration:',False,flush=True)
    return 0


if __name__=='__main__':raise SystemExit(main())
