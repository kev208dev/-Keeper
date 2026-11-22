import os
import shutil
import signal
import socket
import subprocess
import threading
import time
from pathlib import Path
from urllib.request import urlopen

import pytest

ROOT = Path(__file__).resolve().parents[3]
pytestmark = pytest.mark.skipif(not shutil.which("lsof"), reason="Mac demo lifecycle requires lsof")


@pytest.fixture
def running_demo(tmp_path):
    """Run the actual launcher in an isolated tree; never touch the user's demo DB."""
    scripts = tmp_path / "scripts"
    server = tmp_path / "owner-app/server"
    python = server / ".venv/bin/python"
    scripts.mkdir()
    python.parent.mkdir(parents=True)
    (tmp_path / "owner-app/dist").mkdir()
    for name in ["start-demo.sh", "stop-demo.sh"]:
        shutil.copy2(ROOT / "scripts" / name, scripts / name)
    (scripts / "demo_data.py").write_text("# Isolated fixture: no demo data to initialize.\n")
    python.write_text(f'#!/usr/bin/env bash\nexec "{ROOT / "owner-app/server/.venv/bin/python"}" "$@"\n')
    python.chmod(0o755)
    (server / "asgi.py").write_text('''
import asyncio
from pathlib import Path
from fastapi import FastAPI
app = FastAPI()
@app.get('/health')
def health():
    return {'ok': True}
@app.get('/slow')
async def slow():
    Path('slow.started').touch()
    await asyncio.sleep(5.5)
    return {'finished': True}
''')
    with socket.socket() as port_probe:
        port_probe.bind(("127.0.0.1", 0))
        port = port_probe.getsockname()[1]
    env = dict(os.environ, KEEPER_PORT=str(port))
    started = subprocess.run(["bash", scripts / "start-demo.sh"], env=env, capture_output=True, text=True, timeout=20)
    assert started.returncode == 0, started.stdout + started.stderr
    pid = int((tmp_path / ".demo/server.pid").read_text())
    try:
        yield tmp_path, server, scripts, port, env
    finally:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass


def test_stop_finds_the_owned_listener_when_the_pid_file_is_stale(running_demo):
    root, _server, scripts, port, env = running_demo
    (root / ".demo/server.pid").write_text("999999999\n")

    result = subprocess.run(["bash", scripts / "stop-demo.sh"], env=env, capture_output=True, text=True, timeout=25)

    assert result.returncode == 0, result.stdout + result.stderr
    listeners = subprocess.run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"], capture_output=True, text=True)
    assert listeners.stdout.strip() == ""


def test_stop_allows_an_in_flight_model_length_request_to_finish(running_demo):
    _root, server, scripts, port, env = running_demo
    results = []

    def request():
        with urlopen(f"http://127.0.0.1:{port}/slow", timeout=15) as response:
            results.append(response.status)

    thread = threading.Thread(target=request, daemon=True)
    thread.start()
    deadline = time.monotonic() + 5
    while not (server / "slow.started").exists() and time.monotonic() < deadline:
        time.sleep(.02)
    assert (server / "slow.started").exists()

    result = subprocess.run(["bash", scripts / "stop-demo.sh"], env=env, capture_output=True, text=True, timeout=25)
    thread.join(timeout=10)

    assert result.returncode == 0, result.stdout + result.stderr
    assert results == [200]
