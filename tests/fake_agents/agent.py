"""A fake coding agent for tests: `python agent.py <kind> <event> <cwd>` reads the hooks file that
`sqr install` wrote for that agent (under the HOME/CODEX_HOME/... of the environment), runs the
hook command for the event the way the agent does (a shell, the agent's JSON on stdin) and prints
what the hook printed. No model, no network except the hook's own."""

import json
import os
import subprocess
import sys
from pathlib import Path

kind, event, cwd = sys.argv[1:4]
home = Path(os.environ["HOME"])
SID = "5b0c1a9e-1d2e-4f30-8a55-0123456789ab"

if kind == "codex":
    hooks_file = Path(os.environ["CODEX_HOME"]) / "hooks.json"
    data = json.loads(hooks_file.read_text())["hooks"]
    name = {"start": "SessionStart", "end": "SessionEnd"}[event]
    command = data[name][0]["hooks"][0]["command"]
    payload = {
        "session_id": SID,
        "transcript_path": None,
        "cwd": cwd,
        "source": "startup",
        "hook_event_name": name,
        "model": "gpt",
    }
elif kind == "gemini":
    hooks_file = Path(os.environ["GEMINI_CLI_HOME"]) / ".gemini" / "settings.json"
    data = json.loads(hooks_file.read_text())["hooks"]
    name = {"start": "SessionStart", "end": "SessionEnd"}[event]
    command = data[name][0]["hooks"][0]["command"]
    payload = {
        "session_id": SID,
        "transcript_path": "",
        "cwd": cwd,
        "hook_event_name": name,
        "timestamp": "2026-12-23T10:00:00Z",
        "source": "startup",
    }
else:  # copilot
    hooks_file = Path(os.environ["COPILOT_HOME"]) / "hooks" / "sqr.json"
    data = json.loads(hooks_file.read_text())["hooks"]
    name = {"start": "sessionStart", "end": "sessionEnd"}[event]
    command = data[name][0]["bash"]
    payload = {"sessionId": SID, "timestamp": 1766484000000, "cwd": cwd, "source": "new"}

proc = subprocess.run(
    command,
    shell=True,
    input=json.dumps(payload),
    capture_output=True,
    text=True,
    encoding="utf-8",
    cwd=cwd,
)
sys.stdout.write(proc.stdout)
sys.stderr.write(proc.stderr)
sys.exit(proc.returncode)
