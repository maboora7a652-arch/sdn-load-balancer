"""Compare steady UDP sender payload rate with the first inter-switch TX port."""
import json
import os
import re
import runpy
import shutil
import statistics
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

# Legacy Mininet exec(open(...)) calls have no __file__; runpy supplies it.
EXPERIMENTS = Path(globals().get("__file__", Path.cwd() / "experiments/bandwidth_accuracy.py")).resolve().parent


class CalibrationFailure(RuntimeError):
    def __init__(self, category, code, message, details=None):
        super().__init__(message)
        self.category, self.code, self.details = category, code, details or {}


class InvalidSenderReport(ValueError):
    category = "invalid_measurement"
    code = "incomplete_sender_intervals"

    def __init__(self, details):
        self.details = details
        super().__init__("Incomplete sender interval report: %.6fs of regular intervals; "
                         "need 18s in the existing 5-25s window" % details["selected_seconds"])


def sender_mbps(tool, output, diagnostics=None):
    if tool == "iperf3":
        report = json.loads(output)
        if "error" in report:
            raise ValueError(report["error"])
        intervals = [(i["sum"]["start"], i["sum"]["end"], i["sum"]["bits_per_second"] / 1e6)
                     for i in report["intervals"]]
    else:
        if "Server Report:" not in output:
            raise ValueError("No iperf receiver report")
        intervals = [(float(a), float(b), float(rate)) for a, b, rate in re.findall(
            r"\]\s*([\d.]+)\s*-\s*([\d.]+)\s+sec\s+[\d.]+\s+\S+\s+([\d.]+)\s+Mbits/sec",
            output.split("Server Report:")[0])]
    selected = [(b - a, rate) for a, b, rate in intervals
                if a >= 4.9 and b <= 25.1 and 0 < b - a < 2]
    duration = sum(t for t, _ in selected)
    summary = dict(selected_seconds=duration, minimum_seconds=18,
                   long_intervals=[dict(start=a, end=b, seconds=b-a)
                                   for a, b, _ in intervals if b-a >= 2])
    if diagnostics is not None:
        diagnostics.update(summary)
    if duration < 18:
        raise InvalidSenderReport(summary)
    return sum(t * rate for t, rate in selected) / duration


def stop(proc):
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()



def finish_receiver(server, client, trial):
    # A one-off server may still be writing its final report after the client
    # exits successfully. Do not manufacture an interrupt during that exit race.
    if server is None or client is None or client.poll() != 0 or server.poll() is not None:
        return
    trial["receiver_exit_grace_seconds"] = 2
    try:
        trial["receiver_natural_returncode"] = server.wait(timeout=2)
    except subprocess.TimeoutExpired:
        # Cleanup remains bounded and still records any process it terminates.
        trial["receiver_exit_grace_timed_out"] = True


def wait_receiver_ready(host, server, port, timeout=3):
    """Observe the TCP listener without connecting to a one-off iperf3 server."""
    deadline = time.monotonic() + timeout
    last_output = ""
    while True:
        code = server.poll()
        if code is not None:
            raise CalibrationFailure("process_failure", "receiver_start_failed",
                                     "Receiver failed to start (exit %s)" % code)
        # Numeric port comes from the local bounded trial index, never shell input.
        last_output = host.cmd("ss -H -ltn 'sport = :%d'" % int(port))
        if any(line.split() and line.split()[0] == "LISTEN"
               for line in last_output.splitlines()):
            if server.poll() is None:
                return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise CalibrationFailure("process_failure", "receiver_not_listening",
                                     "Receiver did not listen on TCP port %s within %.1fs" % (port, timeout),
                                     dict(last_listener_output=last_output))
        time.sleep(min(.1, remaining))


def save_report(report, output):
    """Publish a complete JSON snapshot between trials, never a partial write."""
    report["completed_runs"] = sum("error_percent" in t for t in report["trials"])
    report["saved_file"] = str(output)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent,
                                         prefix=".accuracy-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(report, stream, indent=2)
            stream.write("\n")
        temporary.chmod(0o644)
        os.replace(temporary, output)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def port_reading(api, route, deadline):
    while True:
        records = api("sdn/bandwidth")["ports"]
        reading = next((p for p in records if p["switch"] == route[0]
                        and p.get("neighbor") == route[1]), None)
        if reading is not None:
            return reading
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            available = [(p["switch"], p.get("neighbor")) for p in records]
            raise CalibrationFailure("invalid_measurement", "missing_bandwidth",
                "Missing bandwidth for S%s -> S%s; available ports: %s"
                % (route[0], route[1], available))
        time.sleep(min(1, remaining))


def run(network, resume=None, target_name="h16", runs=5, output_dir=None):
    if not isinstance(runs, int) or not 1 <= runs <= 5:
        raise ValueError("runs must be between 1 and 5; coursework batches use 5")
    root = EXPERIMENTS
    helpers = runpy.run_path(str(root / "grid_demo.py"))
    api = helpers["api"]
    tool = "iperf3" if shutil.which("iperf3") else "iperf"
    if not shutil.which(tool):
        print("No local iperf executable found.")
        return
    src, dst = network["h1"], network[target_name]
    src.cmd("ping -n -c 1 -W 2 " + dst.IP())

    def current_path():
        launch = report.get("active_client_launch_monotonic")
        if launch is not None:
            gap = api("sdn/status").get("last_discovery_scheduler_gap")
            if (isinstance(gap, dict)
                    and gap["detected_at_monotonic"] >= launch
                    and gap["check_started_monotonic"] <= launch + 25):
                report["invalid_scheduler_gap"] = gap
                raise CalibrationFailure("invalid_measurement", "discovery_scheduler_gap",
                    "Discovery scheduler pause overlapped the calibration window; "
                    "measurement invalid, not an iperf3 process failure", gap)
        for attempt in range(3):
            topo = api("topology")
            hosts = {h["mac"]: h for h in api("sdn/hosts")["hosts"]}
            a, b = src.MAC().lower(), dst.MAC().lower()
            tables = helpers["flow_tables"](topo["switches"])
            route = helpers["forwarding_path"](tables, topo["links"], a, b, hosts[a], hosts[b])
            if route["complete"] and len(route["path"]) >= 2:
                return route["path"]
            report["last_incomplete_route"] = dict(
                monotonic=time.monotonic(), topology=topo, source=hosts[a], target=hosts[b],
                forwarding=route, flow_tables=tables)
            if attempt < 2:
                time.sleep(0.5)
        raise ValueError("No complete inter-switch route after 3 reads; "
                         "see last_incomplete_route in saved JSON")

    report = dict(tool=tool, requested_bps=5000000, source="h1", target=target_name,
                  requested_runs=runs, started_unix=time.time(),
                  started_monotonic=time.monotonic(), trials=[], stage="preflight", outcome="running")
    if resume:
        previous = json.loads((root / "results" / resume).read_text(encoding="utf-8"))
        if any(previous.get(k) != report[k] for k in ("tool", "requested_bps", "source", "target")):
            raise ValueError("Previous workload or tool differs")
        if not previous.get("error"):
            raise ValueError("Expected an interrupted run")
        report["resumed_from"] = resume
        report["trials"] = [t for t in previous["trials"] if "error_percent" in t]
    destination = Path(output_dir) if output_dir is not None else root / "results"
    destination.mkdir(parents=True, exist_ok=True)
    # Reserve a unique name even for two probes started in the same second.
    with tempfile.NamedTemporaryFile(dir=destination,
            prefix=datetime.now(timezone.utc).strftime("accuracy-%Y%m%dT%H%M%SZ-"),
            suffix=".json", delete=False) as reserved:
        output = Path(reserved.name)
    save_report(report, output)
    print(tool, "· H1 -> %s · %d x 30-second UDP runs at 5 Mbps" % (target_name.upper(), runs), flush=True)
    try:
        for index in range(len(report["trials"]), runs):
            report.update(active_trial=index + 1, stage="route_before_trial")
            report.pop("active_client_launch_monotonic", None)
            src.cmd("ping -n -c 2 -W 2 " + dst.IP())
            route = current_path()
            port = str(5710 + index)
            trial = dict(path=route, samples=[], started_unix=time.time(),
                         started_monotonic=time.monotonic(), events=[], outcome="running")
            report["stage"] = "receiver_start"
            print("Trial %d/%d: path %s; starting receiver" % (index + 1, runs, route), flush=True)
            report["trials"].append(trial)
            server = client = None
            with tempfile.TemporaryFile(mode="w+t") as rx, tempfile.TemporaryFile(mode="w+t") as tx:
                try:
                    args = ["-1"] if tool == "iperf3" else ["-u"]
                    server = dst.popen([tool, "-s", "-p", port] + args,
                                       stdout=rx, stderr=subprocess.STDOUT)
                    if tool == "iperf3":
                        wait_receiver_ready(dst, server, port)
                        trial["receiver_ready_monotonic"] = time.monotonic()
                    else:
                        time.sleep(0.6)
                        if server.poll() is not None:
                            raise CalibrationFailure("process_failure", "receiver_start_failed",
                                                     "Receiver failed to start")
                    args = ["-J"] if tool == "iperf3" else ["-f", "m"]
                    cmd = [tool, "-c", dst.IP(), "-p", port, "-u", "-b", "5000000",
                           "-l", "1400", "-i", "1", "-t", "30"] + args
                    report["stage"] = "client_start"
                    start = time.monotonic()
                    trial.update(client_command=cmd, client_launch_monotonic=start,
                                 client_launch_unix=time.time())
                    client = src.popen(cmd, stdout=tx, stderr=subprocess.STDOUT)
                    report["active_client_launch_monotonic"] = start
                    # Preserve the existing 12/17/22s sampling schedule.
                    # Controller measurement timestamps are retained when available;
                    # process launch is not proof of immediate iperf traffic start.
                    for offset in (12, 17, 22):
                        report["stage"] = "sample_%ds" % offset
                        time.sleep(max(0, start + offset - time.monotonic()))
                        if client.poll() is not None:
                            raise CalibrationFailure("process_failure", "sender_ended_early", "Sender ended early")
                        if server.poll() is not None:
                            raise CalibrationFailure("process_failure", "receiver_ended_early", "Receiver exited before sampling")
                        sampled_path = current_path()
                        trial["events"].append(dict(monotonic=time.monotonic(),
                            stage=report["stage"], expected_path=route, observed_path=sampled_path))
                        if sampled_path[:2] != route[:2]:
                            raise CalibrationFailure("invalid_measurement", "first_link_changed",
                                                     "Measured first link changed during sampling")
                        reading = port_reading(api, route, min(start + offset + 3, start + 25))
                        elapsed = time.monotonic() - start
                        if elapsed > 25:
                            raise CalibrationFailure("invalid_measurement", "late_controller_reading", "Late controller reading")
                        trial["samples"].append(dict(elapsed=elapsed, path=sampled_path,
                                                     read_monotonic=time.monotonic(), **reading))
                    report["stage"] = "client_completion"
                    if client.wait(timeout=60) != 0:
                        raise CalibrationFailure("process_failure", "sender_failed", "Sender failed")
                finally:
                    trial["stage_before_cleanup"] = report["stage"]
                    trial["processes_before_cleanup"] = {
                        "client": None if client is None else dict(pid=client.pid, returncode=client.poll()),
                        "server": None if server is None else dict(pid=server.pid, returncode=server.poll())}
                    if tool == "iperf3":
                        finish_receiver(server, client, trial)
                    trial["terminated_by_cleanup"] = [name for name, proc in
                        (("client", client), ("server", server))
                        if proc is not None and proc.poll() is None]
                    stop(client)
                    stop(server)
                    trial["processes_after_cleanup"] = {
                        "client": None if client is None else dict(pid=client.pid, returncode=client.poll()),
                        "server": None if server is None else dict(pid=server.pid, returncode=server.poll())}
                    trial["finished_monotonic"] = time.monotonic()
                    trial["finished_unix"] = time.time()
                    tx.seek(0)
                    rx.seek(0)
                    trial.update(sender_output=tx.read(), receiver_output=rx.read())
            report["stage"] = "receiver_completion"
            if tool == "iperf3" and (trial.get("receiver_exit_grace_timed_out")
                                      or trial["processes_after_cleanup"]["server"]["returncode"] != 0):
                raise CalibrationFailure("process_failure", "receiver_completion_failed",
                    "Receiver did not finish successfully after client completion",
                    dict(returncode=trial["processes_after_cleanup"]["server"]["returncode"],
                         exit_grace_timed_out=trial.get("receiver_exit_grace_timed_out", False)))
            report["stage"] = "final_path"
            try:
                trial["final_path"] = current_path()
            except (KeyError, ValueError, OSError) as exc:
                trial["final_path_warning"] = repr(exc)
            report["stage"] = "calculate_error"
            trial["sender_interval_diagnostics"] = {}
            measured = sender_mbps(tool, trial["sender_output"], trial["sender_interval_diagnostics"])
            monitored = statistics.mean(p["tx_mbps"] for p in trial["samples"])
            error = 100 * abs(monitored - measured) / measured
            trial.update(sender_mbps=measured, controller_tx_mbps=monitored, error_percent=error,
                         outcome="measured")
            save_report(report, output)
            print("Run %d/%d: sender %.3f Mbps | controller %.3f Mbps | error %.2f%%" %
                  (index + 1, runs, measured, monitored, error), flush=True)
        errors = [t["error_percent"] for t in report["trials"]]
        report.update(mean_error_percent=statistics.mean(errors),
                      sd_error_percent=statistics.stdev(errors) if len(errors) > 1 else None,
                      stage="complete", outcome="complete")
        print("Completed %d/%d runs; mean error %.2f%%" %
              (len(errors), runs, report["mean_error_percent"]), flush=True)
        if report["sd_error_percent"] is not None:
            print("Sample SD %.2f percentage points" % report["sd_error_percent"], flush=True)
    except (Exception, KeyboardInterrupt) as exc:
        report["error"] = repr(exc)
        report["error_stage"] = report["stage"]
        report["error_monotonic"] = time.monotonic()
        report["error_unix"] = time.time()
        category = getattr(exc, "category", None)
        if category is None:
            category = ("interrupted" if isinstance(exc, KeyboardInterrupt) else
                        "process_failure" if isinstance(exc, subprocess.TimeoutExpired) else
                        "invalid_measurement" if report.get("last_incomplete_route") and
                           report["stage"] == "route_before_trial" else "test_error")
        report.update(outcome=category, failure_code=getattr(exc, "code", type(exc).__name__),
                      failure_details=getattr(exc, "details", {}))
        if report["trials"] and "error_percent" not in report["trials"][-1]:
            report["trials"][-1]["outcome"] = category
        print("%s in %s (trial %s): %s" %
              (category.upper(), report["stage"], report.get("active_trial"), str(exc)), flush=True)
    finally:
        save_report(report, output)
        print("Saved:", output, flush=True)
    return report


if "net" in globals():
    run(net, globals().get("resume"), globals().get("target", "h16"))
