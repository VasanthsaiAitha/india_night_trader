import json
import tempfile
import unittest
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

from kotak_paper_feed import create_publisher, normalize_depth, run_depth_feed
from night_trader import ROOT, PaperEngine, timestamp


class KotakPaperFeedTests(unittest.IsolatedAsyncioTestCase):
    async def test_live_message_shape_through_snapshot_and_paper_engine(self):
        class Feed:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def subscribe_depth(self, tokens):
                self.tokens = tokens

            async def __aiter__(self):
                yield quotes[0]
                self_test.assertEqual(json.loads(snapshot.read_bytes())["feed_status"], "disconnected")
                yield quotes[1]
                paper = json.loads(snapshot.read_bytes())
                self_test.assertEqual(paper["quotes"][0]["timestamp"], at.isoformat())
                self_test.assertEqual(paper["quotes"][0]["received_at"], received.isoformat())
                self_test.assertEqual(engine.process(paper, received), "processed")
                self_test.assertEqual(len(engine.report_data()["fills"]), 1)

        config = json.loads((ROOT / "config.example.json").read_bytes())
        config["data_label"] = "external"
        at = timestamp("2026-12-02T09:15:01+05:30")
        received = at + timedelta(milliseconds=250)
        positions = [(99.7, 99.8), (200, 201)]
        quotes = [
            SimpleNamespace(instrument_token=code, exchange_segment="nse_cm",
                            last_update_time=int(at.timestamp()), last_trade_time=0,
                            buy=[SimpleNamespace(price=0, quantity=0), SimpleNamespace(price=bid, quantity=50)],
                            sell=[SimpleNamespace(price=ask, quantity=50)])
            for code, (bid, ask) in zip(("1", "2"), positions)
        ]
        self.assertIsNone(normalize_depth(SimpleNamespace(last_update_time=0)))
        self.assertIsNone(normalize_depth(SimpleNamespace(last_update_time=int(at.timestamp()) * 1000)))
        self_test = self
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            config_path, tokens, snapshot = folder / "config.json", folder / "tokens.json", folder / "latest.json"
            config_path.write_text(json.dumps(config))
            tokens.write_text(json.dumps({"1": "DEMO_A", "2": "DEMO_B"}))
            publisher = create_publisher(config_path, tokens, snapshot)
            feed = Feed()
            settings = {}

            def connect(**kwargs):
                settings.update(kwargs)
                return feed

            client = SimpleNamespace(create_websocket=connect)
            log = []
            clock = iter([at - timedelta(seconds=1), received, received, received + timedelta(seconds=1)])
            with closing(PaperEngine(config, folder / "state.sqlite3")) as engine:
                published = await run_depth_feed(client, publisher, lambda *pair: pair, SimpleNamespace,
                                                 record=log.append, now=lambda: next(clock))
            self.assertEqual(published, 1)
            self.assertEqual(feed.tokens, [("nse_cm", "1"), ("nse_cm", "2")])
            self.assertEqual(settings, {"max_reconnect_attempts": 0})
            self.assertEqual(json.loads(snapshot.read_bytes())["feed_status"], "disconnected")
            self.assertIn("First fresh complete paper snapshot published.", log)
