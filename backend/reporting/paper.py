"""Publish a PAPER report as JSON and escaped HTML."""

import json

from backend.core.file_io import atomic_write, canonical
from backend.core.paths import ROOT


def publish_paper_report(data, json_path, html_path, *, html_writer=None):
    atomic_write(json_path, json.dumps(data, indent=2, allow_nan=False))
    if html_writer is None:
        write_html(canonical(data), html_path)
    else:
        html_writer.submit(canonical(data), html_path)


def write_html(serialized, path):
    template = (ROOT / "report_template.html").read_text(encoding="utf-8")
    payload = serialized.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    atomic_write(path, template.replace("__REPORT_DATA__", payload))


class LatestHtmlWriter:
    """One active write and one replaceable immutable snapshot. Drain on shutdown."""
    def __init__(self):
        from threading import Condition, Thread

        self.condition = Condition()
        self.pending = None
        self.closing = False
        self.error = None
        self.thread = Thread(target=self._run, name="paper-html")
        self.thread.start()

    def submit(self, payload, path):
        with self.condition:
            if self.error:
                raise RuntimeError("PAPER HTML publication failed") from self.error
            self.pending = (payload, path)
            self.condition.notify()

    def _run(self):
        try:
            while True:
                with self.condition:
                    self.condition.wait_for(lambda: self.pending is not None or self.closing)
                    if self.pending is None:
                        return
                    job, self.pending = self.pending, None
                write_html(*job)
        except Exception as exc:
            with self.condition:
                self.error = exc

    def close(self):
        with self.condition:
            self.closing = True
            self.condition.notify()
        self.thread.join()
        if self.error:
            raise RuntimeError("PAPER HTML publication failed") from self.error
