"""Periodic local health check with bounded, explicit recovery actions."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def command(args, timeout=15):
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=timeout)


def audio_probe():
    from config import Config
    payload = json.dumps({
        "cookie_file": Config.EFFECTIVE_COOKIE_FILE or "",
        "test_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    })
    result = subprocess.run(
        [sys.executable, "-m", "monitoring.audio_probe"], input=payload,
        cwd=ROOT, capture_output=True, text=True, timeout=50,
    )
    try:
        return bool(json.loads(result.stdout).get("ok"))
    except (ValueError, AttributeError):
        return False


def check(state, now):
    previous = dict(state)
    state.update(checked_at=now, actions=[], issues=[])
    log = ROOT / "logs/bot.log"
    if log.exists():
        with log.open("rb") as stream:
            stat = os.fstat(stream.fileno())
            identity = [stat.st_dev, stat.st_ino]
            # Start at EOF on initial installation, then follow fresh log data.
            offset = previous.get("offset", stat.st_size)
            if previous.get("log_id", identity) != identity or offset > stat.st_size:
                offset = 0
            stream.seek(offset)
            text = stream.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
            state.update(offset=stream.tell(), log_id=identity)
    else:
        text = ""
        state["issues"].append("log_missing")

    state["new_errors"] = sum(" ERROR " in line or "Traceback" in line for line in text.splitlines())
    solver_error = "addOnDispose" in text or ("[jsc]" in text and "Error solving" in text)
    if state["new_errors"]:
        state["issues"].append("new_log_errors")
    if solver_error:
        state["issues"].append("youtube_solver")

    # Check the actual process, since an empty tmux shell is not a running bot.
    processes = command(["ps", "-eo", "args="]).stdout.splitlines()
    running = any(
        line.strip().split() and "python" in Path(line.strip().split()[0]).name
        and (line.strip().endswith(" main.py") or line.strip().endswith("/main.py"))
        for line in processes
    )
    state["bot_running"] = running
    cooldown = now - previous.get("last_recovery", 0) >= 900
    if not running:
        state["issues"].append("bot_down")
        if cooldown:
            state["last_recovery"] = now
            result = command(["bash", "scripts/pytonazz-bot", "restart"], timeout=30)
            state["actions"].append("bot_start" if result.returncode == 0 else "bot_start_failed")

    try:
        with urllib.request.urlopen("http://127.0.0.1:5000/", timeout=5) as response:
            state["dashboard_http"] = response.status
    except urllib.error.HTTPError as exc:
        state["dashboard_http"] = exc.code
    except (OSError, urllib.error.URLError):
        state["dashboard_http"] = 0
    if state["dashboard_http"] not in (200, 302):
        state["issues"].append("dashboard_unavailable")

    pending = solver_error or previous.get("solver_pending", False)
    state["solver_pending"] = pending
    idle = command(["ps", "-C", "ffmpeg", "-o", "pid="]).returncode != 0
    if running and pending and idle and cooldown and now - previous.get("last_solver_check", 0) >= 3600:
        state["last_solver_check"] = now
        healthy = audio_probe()
        if not healthy:
            # Only generated yt-dlp JS cache entries, never cookies or bot data.
            cache = Path(os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache"))) / "yt-dlp/challenge-solver"
            for entry in cache.glob("player,*.json"):
                entry.unlink(missing_ok=True)
            (cache / "lib.json").unlink(missing_ok=True)
            state["actions"].append("solver_cache_cleared")
            healthy = audio_probe()
        state["solver_pending"] = not healthy
        if healthy:
            state["last_recovery"] = now
            result = command(["bash", "scripts/pytonazz-bot", "restart"], timeout=30)
            state["actions"].append("solver_restart" if result.returncode == 0 else "solver_restart_failed")
        else:
            state["issues"].append("audio_probe_failed")
    return state


def main():
    import fcntl
    folder = ROOT / "logs"
    folder.mkdir(exist_ok=True)
    with (folder / "health.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        path = folder / "health.json"
        try:
            state = json.loads(path.read_text()) if path.exists() else {}
        except (ValueError, OSError):
            state = {}
        try:
            state = check(state, time.time())
        except (OSError, subprocess.TimeoutExpired) as exc:
            state.update(checked_at=time.time(), issues=["health_check_failed"], error=type(exc).__name__)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(state, indent=2) + "\n")
        temporary.replace(path)
        print(json.dumps(state))


if __name__ == "__main__":
    main()
