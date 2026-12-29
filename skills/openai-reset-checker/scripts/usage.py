"""Print only usage windows for the current Codex CLI login. Python 3.9+."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from datetime import datetime, timezone


def local_time(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).astimezone().isoformat(timespec="seconds")


def windows(result):
    """Keep the Codex bucket separate from other products and credit details."""
    buckets = result.get("rateLimitsByLimitId")
    if buckets is not None and not isinstance(buckets, dict):
        return []
    limits = buckets.get("codex") if buckets else result.get("rateLimits")
    if not isinstance(limits, dict) or limits.get("limitId") not in (None, "codex"):
        return []
    rows = []
    for name in ("primary", "secondary"):
        window = limits.get(name)
        if not isinstance(window, dict):
            continue
        used = window.get("usedPercent")
        if type(used) not in (int, float) or not 0 <= used <= 100:
            continue
        minutes = window.get("windowDurationMins")
        reset = window.get("resetsAt")
        rows.append({
            "window": name,
            "minutes": minutes if type(minutes) is int and minutes > 0 else None,
            "remainingPercent": round(100 - used, 2),
            "scheduledRefresh": local_time(reset) if type(reset) is int and reset > 0 else None,
        })
    return rows


def stop_server(process):
    # Closing stdin lets the app server exit, including through an npm shim.
    # A stalled server may never read EOF, so give it a short grace period.
    try:
        process.stdin.close()
    except OSError:
        pass
    try:
        process.wait(timeout=4)
    except subprocess.TimeoutExpired:
        process.kill()


def read_usage():
    # Ignore the working directory when resolving the CLI on Windows.
    if os.name == "nt":
        os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
    cli = shutil.which("codex")
    if not cli:
        raise RuntimeError("Codex CLI unavailable")
    with tempfile.TemporaryDirectory() as cwd, subprocess.Popen(
        [cli, "app-server"], cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
    ) as process:
        def send(message):
            process.stdin.write(json.dumps(message).encode() + b"\n")
            process.stdin.flush()

        def request(number, method, params):
            send({"id": number, "method": method, "params": params})
            for line in process.stdout:
                reply = json.loads(line)
                if reply.get("id") == number and "method" not in reply:
                    if isinstance(reply.get("result"), dict):
                        return reply["result"]
                    break
            raise RuntimeError("Codex usage unavailable")

        timeout = threading.Timer(20, stop_server, args=(process,))
        timeout.start()
        try:
            request(1, "initialize", {"clientInfo": {
                "name": "openai_reset_checker", "title": "OpenAI Reset Checker", "version": "1.0.0"
            }})
            send({"method": "initialized", "params": {}})
            return windows(request(2, "account/rateLimits/read", {}))
        finally:
            timeout.cancel()
            timeout.join()
            stop_server(process)


if __name__ == "__main__":
    try:
        current = read_usage()
        if not current:
            raise RuntimeError("No Codex window")
        print(json.dumps({
            "checkedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
            "codex": current,
        }))
    except (AttributeError, OSError, RuntimeError, ValueError, OverflowError):
        sys.exit("Codex usage unavailable. Check the public announcement separately.")
