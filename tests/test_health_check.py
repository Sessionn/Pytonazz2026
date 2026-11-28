"""Bounded monitor recovery without network, real processes or bot data."""
import json
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from monitoring import health_check as health

with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    (root / "logs").mkdir()
    (root / "logs/bot.log").write_text("")
    calls = []
    def command(args, timeout=15):
        calls.append(args)
        return SimpleNamespace(stdout="", returncode=0)
    response = SimpleNamespace(status=200)
    with patch.object(health, "ROOT", root), patch.object(health, "command", command), patch.object(
        health.urllib.request, "urlopen"
    ) as urlopen:
        urlopen.return_value.__enter__.return_value = response
        now = time.time()
        state = health.check({}, now)
        assert state["actions"] == ["bot_start"]
        state = health.check(state, now + 120)
        assert state["actions"] == []
        assert sum(args[0] == "bash" for args in calls) == 1

        def running(args, timeout=15):
            if args[:2] == ["ps", "-eo"]:
                return SimpleNamespace(stdout="python3 main.py", returncode=0)
            return SimpleNamespace(stdout="", returncode=0)
        with patch.object(health, "command", running), patch.object(health, "audio_probe") as probe:
            (root / "logs/bot.log").write_text(" ERROR [jsc] Error solving addOnDispose")
            state = health.check(state, now + 2000)
            assert state["solver_pending"]
            assert state["actions"] == []
            probe.assert_not_called()  # FFmpeg active: never interrupt playback.
print("OK: health recovery cooldown and playback protection")
