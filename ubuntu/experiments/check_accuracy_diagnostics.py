"""Offline checks for calibration failure evidence; no traffic is generated."""
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import runpy
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]


class Process:
    def __init__(self,pid,clock,returncode=0,early=False,timeout=False):
        self.pid=pid;self.clock=clock;self.result=returncode;self.early=early;self.timeout=timeout
        self.returncode=None

    def poll(self):
        if self.early and self.clock.now>=2:self.returncode=self.result
        return self.returncode

    def wait(self,timeout=None):
        if self.timeout and self.returncode is None:raise subprocess.TimeoutExpired('iperf3',timeout)
        if self.returncode is None:self.returncode=self.result
        return self.returncode

    def terminate(self):self.returncode=-15
    def kill(self):self.returncode=-9


class AccuracyDiagnosticChecks(unittest.TestCase):
    def exercise(self,mode,runs=1):
        script=runpy.run_path(str(ROOT/'experiments/bandwidth_accuracy.py'));run=script['run']
        good=json.loads((ROOT/'experiments/results/accuracy-20261126T124854Z.json').read_text())['trials'][0]['sender_output']
        clock=SimpleNamespace(now=0)
        def sleep(seconds):clock.now+=seconds
        clock_api=SimpleNamespace(monotonic=lambda:clock.now,time=lambda:1000+clock.now,sleep=sleep)
        calendar=(SimpleNamespace(now=lambda tz:script['datetime'].fromtimestamp(1000,tz))
                  if mode=='same_second_probes' else script['datetime'])
        client_starts=[];snapshots=[]
        def process(args,stdout,**kwargs):
            client='-c' in args
            if client:
                client_starts.append(clock.now)
                if mode=='second_start_failure' and len(client_starts)==2:
                    snapshots.append(json.loads(next((root/'results').glob('accuracy-*.json')).read_text()))
                    raise OSError('Injected second client launch failure')
            if client and mode=='bad_intervals':
                bad=ROOT/'experiments/results/iperf3-diagnostic-20261207T194745Z/accuracy-20261207T194816Z.json'
                stdout.write(json.loads(bad.read_text())['trials'][2]['sender_output'])
            else:
                stdout.write(good if client else 'Server output retained\n')
            stdout.flush()
            return Process(101 if client else 102,clock,
                           returncode=1 if mode in ('client_failure','client_early','server_early') or
                                             (not client and mode=='server_nonzero') else 0,
                           early=(client and mode=='client_early') or (not client and mode=='server_early'),
                           timeout=(client and mode=='client_timeout') or
                                   (not client and mode=='server_stuck'))
        def receiver_cmd(command):
            if mode=='server_not_listening' or mode=='delayed_listener' and clock.now<.9:
                return ''
            return 'LISTEN 0 4096 *:5710 *:*\n'
        source=SimpleNamespace(MAC=lambda:'a',cmd=lambda cmd:'',popen=process)
        target=SimpleNamespace(MAC=lambda:'b',IP=lambda:'10.0.0.16',popen=process,cmd=receiver_cmd)
        calls=SimpleNamespace(count=0)
        def trace(*args):
            calls.count+=1
            path=[1,3,2] if mode=='route_changed' and calls.count>1 else [1,2]
            return dict(complete=True,path=path,priorities=[20]*len(path))
        def api(path):
            if path=='sdn/status' and mode in ('scheduler_pause','old_scheduler_pause'):
                return dict(last_discovery_scheduler_gap=dict(
                    check_started_monotonic=-50 if mode=='old_scheduler_pause' else 0,
                    detected_at_monotonic=-30 if mode=='old_scheduler_pause' else clock.now,
                    gap_seconds=13,revalidation_seconds=.94))
            if path=='topology':return dict(switches=[1,2,3],links=[])
            if path=='sdn/hosts':return dict(hosts=[dict(mac='a'),dict(mac='b')])
            return dict(ports=[] if mode=='missing_bandwidth' else [dict(switch=1,neighbor=2,tx_mbps=5.15)])
        helpers=dict(api=api,flow_tables=lambda switches:{},forwarding_path=trace)
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'results').mkdir()
            with patch.dict(run.__globals__,EXPERIMENTS=root,time=clock_api,datetime=calendar):
                with patch.object(run.__globals__['runpy'],'run_path',return_value=helpers):
                    with patch.object(run.__globals__['shutil'],'which',return_value='iperf3'):
                        with redirect_stdout(io.StringIO()):
                            report=run(dict(h1=source,h16=target),runs=runs)
                            if mode=='same_second_probes':
                                first=Path(report['saved_file']);first_data=first.read_bytes()
                                report=run(dict(h1=source,h16=target),runs=runs)
                                self.assertNotEqual(str(first),report['saved_file'])
                                self.assertEqual(first.read_bytes(),first_data)
                                self.assertEqual(len(list((root/'results').glob('accuracy-*.json'))),2)
            stored=json.loads(Path(report['saved_file']).read_text())
            self.assertEqual(report,stored)
        if mode=='delayed_listener':self.assertGreaterEqual(client_starts[0],.9)
        if mode=='server_not_listening':self.assertFalse(client_starts)
        if mode=='second_start_failure':
            self.assertEqual(snapshots[0]['completed_runs'],1)
            self.assertEqual(snapshots[0]['outcome'],'running')
            self.assertIn('sender_output',snapshots[0]['trials'][0])
        return report

    def test_single_probe_is_labelled_and_does_not_invent_sample_sd(self):
        d=self.exercise('success')
        self.assertEqual(d['requested_runs'],1);self.assertNotIn('error',d)
        self.assertIsNone(d['sd_error_percent']);self.assertEqual(len(d['trials'][0]['samples']),3)

    def test_completed_client_allows_receiver_to_exit_without_termination(self):
        d=self.exercise('success');t=d['trials'][0]
        self.assertIsNone(t['processes_before_cleanup']['server']['returncode'])
        self.assertEqual(t['receiver_natural_returncode'],0)
        self.assertNotIn('server',t['terminated_by_cleanup'])
        self.assertEqual(t['processes_after_cleanup']['server']['returncode'],0)

    def test_stuck_receiver_grace_is_bounded_and_cleanup_remains_explicit(self):
        script=runpy.run_path(str(ROOT/'experiments/bandwidth_accuracy.py'))
        clock=SimpleNamespace(now=0)
        client=Process(101,clock);client.returncode=0
        server=Process(102,clock,timeout=True);trial={}
        script['finish_receiver'](server,client,trial)
        self.assertTrue(trial['receiver_exit_grace_timed_out'])
        self.assertEqual(trial['receiver_exit_grace_seconds'],2)
        self.assertIsNone(server.returncode)
        script['stop'](server)
        self.assertEqual(server.returncode,-15)

    def test_failed_sender_exit_is_preserved_before_cleanup(self):
        d=self.exercise('client_failure');t=d['trials'][0]
        self.assertEqual(d['error_stage'],'client_completion')
        self.assertEqual(t['processes_before_cleanup']['client']['returncode'],1)
        self.assertNotIn('client',t['terminated_by_cleanup']);self.assertIn('server',t['terminated_by_cleanup'])
        self.assertNotIn('error_percent',t);self.assertIn('sender_output',t)

    def test_route_change_saves_observed_path_and_cleanup_origin(self):
        d=self.exercise('route_changed');t=d['trials'][0]
        self.assertEqual(d['error_stage'],'sample_12s')
        self.assertEqual(t['events'][0]['expected_path'],[1,2])
        self.assertEqual(t['events'][0]['observed_path'],[1,3,2])
        self.assertEqual(set(t['terminated_by_cleanup']),{'client','server'})
        self.assertIsNone(t['processes_before_cleanup']['client']['returncode'])
        self.assertEqual(t['processes_after_cleanup']['client']['returncode'],-15)

    def test_missing_bandwidth_is_reported_without_fabricated_samples(self):
        d=self.exercise('missing_bandwidth')
        self.assertIn('Missing bandwidth',d['error']);self.assertEqual(d['error_stage'],'sample_12s')
        self.assertFalse(d['trials'][0]['samples']);self.assertNotIn('mean_error_percent',d)

    def test_early_client_and_server_failures_remain_distinct(self):
        for mode,message in [('client_early','Sender ended early'),('server_early','Receiver exited')]:
            d=self.exercise(mode);self.assertIn(message,d['error']);self.assertEqual(d['error_stage'],'sample_12s')

    def test_scheduler_pause_overlapping_window_is_explicitly_invalid(self):
        d=self.exercise('scheduler_pause')
        self.assertIn('scheduler pause',d['error'])
        self.assertIn('invalid_scheduler_gap',d)
        self.assertNotIn('error_percent',d['trials'][0])
        self.assertFalse(d['trials'][0]['samples'])

    def test_old_pause_before_trial_does_not_invalidate_new_measurement(self):
        d=self.exercise('old_scheduler_pause')
        self.assertNotIn('error',d)
        self.assertEqual(len(d['trials'][0]['samples']),3)

    def test_client_timeout_is_not_hidden_as_a_completed_run(self):
        d=self.exercise('client_timeout')
        self.assertIn('TimeoutExpired',d['error']);self.assertEqual(d['error_stage'],'client_completion')
        self.assertNotIn('error_percent',d['trials'][0]);self.assertIn('client',d['trials'][0]['terminated_by_cleanup'])

    def test_nonzero_receiver_after_successful_client_rejects_the_trial(self):
        d=self.exercise('server_nonzero');t=d['trials'][0]
        self.assertEqual(d['outcome'],'process_failure')
        self.assertEqual(d['failure_code'],'receiver_completion_failed')
        self.assertEqual(d['failure_details']['returncode'],1)
        self.assertEqual(t['processes_after_cleanup']['client']['returncode'],0)
        self.assertNotIn('error_percent',t)

    def test_receiver_grace_timeout_cannot_count_as_a_success(self):
        d=self.exercise('server_stuck')
        self.assertEqual(d['outcome'],'process_failure')
        self.assertTrue(d['failure_details']['exit_grace_timed_out'])
        self.assertEqual(d['completed_runs'],0)

    def test_delayed_listener_is_waited_for_before_client_launch(self):
        d=self.exercise('delayed_listener');self.assertNotIn('error',d)

    def test_listener_timeout_prevents_client_launch_and_preserves_evidence(self):
        d=self.exercise('server_not_listening')
        self.assertEqual(d['failure_code'],'receiver_not_listening')
        self.assertEqual(d['completed_runs'],0)
        self.assertIn('server',d['trials'][0]['terminated_by_cleanup'])

    def test_real_irregular_sender_report_remains_invalid_with_duration_details(self):
        d=self.exercise('bad_intervals')
        self.assertEqual(d['outcome'],'invalid_measurement')
        self.assertEqual(d['failure_code'],'incomplete_sender_intervals')
        self.assertAlmostEqual(d['failure_details']['selected_seconds'],15.424427)
        self.assertEqual(d['failure_details']['minimum_seconds'],18)
        self.assertNotIn('error_percent',d['trials'][0])

    def test_first_completed_trial_is_saved_before_a_second_launch_failure(self):
        d=self.exercise('second_start_failure',runs=2)
        self.assertEqual(d['completed_runs'],1)
        self.assertEqual(len(d['trials']),2)
        self.assertIn('error_percent',d['trials'][0])
        self.assertNotIn('error_percent',d['trials'][1])

    def test_two_probes_do_not_overwrite_the_first_saved_report(self):
        self.exercise('same_second_probes')

    def test_failed_atomic_publish_keeps_previous_complete_json(self):
        script=runpy.run_path(str(ROOT/'experiments/bandwidth_accuracy.py'))
        with tempfile.TemporaryDirectory()as tmp:
            output=Path(tmp)/'accuracy-example.json';output.write_text('{"previous": true}')
            with patch.object(script['os'],'replace',side_effect=OSError('Injected storage failure')):
                with self.assertRaises(OSError):script['save_report']({'trials':[]},output)
            self.assertEqual(json.loads(output.read_text()),{'previous':True})
            self.assertEqual(list(Path(tmp).glob('.accuracy-*.tmp')),[])


if __name__=='__main__':unittest.main()
