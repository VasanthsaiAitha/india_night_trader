"""Exercise dashboard session actions over HTTP with synthetic quote files."""

import importlib.util
import json
import socket
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from night_trader import ROOT, atomic_write, main, timestamp


@unittest.skipUnless(
    importlib.util.find_spec("fastapi") and importlib.util.find_spec("uvicorn"),
    "Install requirements.txt to test dashboard controls",
)
class SessionControlTests(unittest.TestCase):
    def test_double_start_pause_exit_resume_and_graceful_stop(self):
        import uvicorn
        from report_api import app
        from concurrent.futures import ThreadPoolExecutor

        def faster_watch(args, *, stop_event):
            return main([*args, "--poll-seconds", "1"], stop_event=stop_event)

        def wait_for(check):
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                if check():
                    return
                time.sleep(.05)
            self.fail("Timed out waiting for the watcher")

        config_body = json.loads((ROOT / "config.example.json").read_bytes())
        demo = json.loads((ROOT / "data/demo_quotes.jsonl").read_bytes().splitlines()[1])
        first = timestamp(demo["observed_at"])

        with tempfile.TemporaryDirectory() as folder, socket.socket() as listener:
            root = Path(folder)
            config, feed, output = root / "config.json", root / "feed.json", root / "session"
            config.write_text(json.dumps(config_body))
            listener.bind(("127.0.0.1", 0))
            base = f"http://127.0.0.1:{listener.getsockname()[1]}/api"
            settings = {f"NIGHT_TRADER_SESSION_{key}": str(value) for key, value in (
                ("CONFIG", config), ("FEED", feed), ("OUTPUT", output)
            )}

            def request(path, method="GET", headers=None):
                try:
                    with urlopen(Request(base + path, method=method, headers=headers or {}), timeout=4) as response:
                        return response.status, json.loads(response.read())
                except HTTPError as error:
                    with error:
                        return error.code, json.loads(error.read())

            def action(name):
                return request(f"/session/{name}", "POST", {"X-Paper-Control": "1"})

            def fills_are(sides):
                code, report = request("/report")
                return code == 200 and [fill["side"] for fill in report["fills"]] == sides

            server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
            worker = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            with patch.dict("os.environ", settings), patch("paper_session.main", side_effect=faster_watch), (
                patch("paper_session.datetime", wraps=datetime)
            ) as control_clock, patch("night_trader.datetime", wraps=datetime) as engine_clock:
                def quote(step, *, exit_a=False, enable_b=False):
                    observed = first + timedelta(seconds=step)
                    control_clock.now.return_value = engine_clock.now.return_value = observed
                    quotes = []
                    for quote_row in demo["quotes"]:
                        row = dict(quote_row, timestamp=observed.isoformat())
                        if row["symbol"] == "DEMO_A" and exit_a:
                            row.update(bid=104.5, ask=104.6)
                        if row["symbol"] == "DEMO_B":
                            row.update(bid=199.5, ask=199.7) if enable_b else row.update(bid=201, ask=201.1)
                        quotes.append(row)
                    atomic_write(feed, json.dumps({
                        "id": f"demo-{step}", "observed_at": observed.isoformat(), "quotes": quotes,
                    }))

                quote(0)
                worker.start()
                try:
                    wait_for(lambda: server.started)
                    self.assertEqual(request("/session/start", "POST")[0], 403)
                    with ThreadPoolExecutor(max_workers=2) as clicks:
                        self.assertEqual(sorted(status for status, _ in clicks.map(action, ["start", "start"])), [200, 409])
                    wait_for(lambda: fills_are(["BUY"]))
                    self.assertTrue(action("pause")[1]["paused"])
                    quote(1, exit_a=True, enable_b=True)
                    wait_for(lambda: fills_are(["BUY", "SELL"]))
                    self.assertFalse(action("resume")[1]["paused"])
                    quote(2, exit_a=True, enable_b=True)
                    wait_for(lambda: fills_are(["BUY", "SELL", "BUY"]))
                    self.assertEqual(action("stop")[1]["state"], "stopping")
                    wait_for(lambda: request("/session")[1]["state"] == "stopped")
                    code, report = request("/report")
                    self.assertEqual(code, 200)
                    self.assertEqual(set(report["state"]["positions"]), {"DEMO_B"})
                    self.assertEqual(report["state"]["session_outcome"]["status"], "incomplete")
                    self.assertTrue((output / "report.html").is_file())
                finally:
                    server.should_exit = True
                    worker.join(timeout=15)
                self.assertFalse(worker.is_alive(), "FastAPI did not stop")
