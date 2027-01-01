"""Read live Codex windows and compare existing current-thread usage metadata."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID


def local_time(seconds):
    try:
        return datetime.fromtimestamp(seconds, timezone.utc).astimezone().isoformat(timespec="seconds")
    except (OSError, ValueError, OverflowError):
        return None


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


def active_rollout():
    """Locate only the active UUIDv7 session. Never pick the newest conversation."""
    raw = os.environ.get("CODEX_THREAD_ID", "")
    if len(raw) != 36:
        return None
    try:
        uid = UUID(raw)
        if str(uid) != raw.lower() or uid.version != 7:
            return None
        day = datetime.fromtimestamp((uid.int >> 80) / 1000, timezone.utc).date()
    except (ValueError, OSError, OverflowError):
        return None
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    if not home.is_absolute():
        return None
    root = (home / "sessions").resolve()
    # The filename uses local time, while the UUID timestamp is UTC.
    matches = []
    for offset in (0, -1, 1):
        folder = root / (day + timedelta(days=offset)).strftime("%Y/%m/%d")
        if folder.resolve() != folder:
            continue
        for path in folder.glob(f"rollout-*-{uid}.jsonl"):
            if not path.is_symlink() and path.is_file():
                matches.append(path)
    return matches[0] if len(matches) == 1 else None


def usage_events(stream):
    """Extract only Codex token-count events. Ignore chat, tool output and other products."""
    while True:
        line = stream.readline(65536)
        if not line:
            return
        if not line.endswith(b"\n"):
            # Skip large records in bounded chunks, including an incomplete final line.
            while line and not line.endswith(b"\n"):
                line = stream.readline(65536)
            continue
        if b'"token_count"' not in line or b'"rate_limits"' not in line:
            continue
        try:
            obj = json.loads(line)
            if not isinstance(obj, dict) or obj.get("type") != "event_msg":
                continue
            event = obj.get("payload")
            if not isinstance(event, dict) or event.get("type") != "token_count":
                continue
            limits = event.get("rate_limits")
            if not isinstance(limits, dict) or limits.get("limit_id") != "codex":
                continue
            stamp = obj["timestamp"]
            if not isinstance(stamp, str):
                continue
            at = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            if at.tzinfo is None:
                continue
        except (ValueError, KeyError, RecursionError, OverflowError):
            continue
        normalized = {}
        for name in ("primary", "secondary"):
            w = limits.get(name)
            if isinstance(w, dict):
                normalized[name] = dict(usedPercent=w.get("used_percent"),
                                        windowDurationMins=w.get("window_minutes"),
                                        resetsAt=w.get("resets_at"))
        yield at, limits.get("plan_type"), windows({"rateLimits": normalized})


def compare(current, checked_at, events):
    """Return the latest early increase today per window if the live reading agrees."""
    previous, increases = {}, {}
    for stamp, plan, rows in events:
        if stamp > checked_at or checked_at - stamp > timedelta(days=1):
            continue
        for row in rows:
            name = row["window"]
            old = previous.get(name)
            if old and stamp <= old[0]:
                continue
            if (not row["minutes"] or not row["scheduledRefresh"]
                    or datetime.fromisoformat(row["scheduledRefresh"]) <= stamp):
                previous.pop(name, None)
                increases.pop(name, None)
                continue
            previous[name] = (stamp, plan, row)
            if not old:
                continue
            before, old_plan, prior = old
            deadline = datetime.fromisoformat(prior["scheduledRefresh"])
            if plan != old_plan or row["minutes"] != prior["minutes"] or stamp >= deadline:
                increases.pop(name, None)
                continue
            if (row["remainingPercent"] > prior["remainingPercent"]
                    and before.astimezone().date() == checked_at.astimezone().date()):
                increases[name] = {
                    "window": name, "minutes": row["minutes"],
                    "from": before.astimezone().isoformat(timespec="seconds"),
                    "to": stamp.astimezone().isoformat(timespec="seconds"),
                    "beforePercent": prior["remainingPercent"],
                    "afterPercent": row["remainingPercent"],
                    "previousRefresh": prior["scheduledRefresh"],
                }
    confirmed, comparable = [], []
    for live in current:
        name = live["window"]
        if name not in previous or not live["scheduledRefresh"]:
            continue
        stamp, _, latest = previous[name]
        expiry = datetime.fromisoformat(latest["scheduledRefresh"])
        current_expiry = datetime.fromisoformat(live["scheduledRefresh"])
        # Empty windows may move forward slightly between the two reads.
        tolerance = 120 if latest["remainingPercent"] == 100 else 2
        if (live["minutes"] == latest["minutes"] and checked_at < min(expiry, current_expiry)
                and abs((expiry - current_expiry).total_seconds()) <= tolerance
                and live["remainingPercent"] <= latest["remainingPercent"]):
            if name in increases:
                confirmed.append(increases[name])
            else:
                comparable.append(dict(window=name, minutes=latest["minutes"],
                                       at=stamp.astimezone().isoformat(timespec="seconds"),
                                       remainingPercent=latest["remainingPercent"]))
    return {"earlyIncreases": confirmed, "comparableReadings": comparable}


def check(current_only=False):
    current = read_usage()
    if not current:
        raise RuntimeError("No Codex window")
    now = datetime.now(timezone.utc)
    result = {"checkedAt": now.astimezone().isoformat(timespec="seconds"), "codex": current}
    if current_only:
        return result
    try:
        path = active_rollout()
        if path:
            with path.open("rb") as stream:
                result.update(compare(current, now, usage_events(stream)))
    except (OSError, ValueError, RuntimeError, OverflowError):
        pass  # A missing or incompatible log should never conceal the live balance.
    return result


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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--current-only", action="store_true", help="Skip local session metadata")
    try:
        print(json.dumps(check(parser.parse_args().current_only)))
    except (AttributeError, OSError, RuntimeError, ValueError, OverflowError):
        sys.exit("Codex usage unavailable. Check the public announcement separately.")
