"""Publish a PAPER report as JSON and escaped HTML."""

import json

from backend.core.file_io import atomic_write, canonical
from backend.core.paths import ROOT


def publish_paper_report(data, json_path, html_path):
    atomic_write(json_path, json.dumps(data, indent=2, allow_nan=False))
    template = (ROOT / "report_template.html").read_text(encoding="utf-8")
    payload = canonical(data).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    atomic_write(html_path, template.replace("__REPORT_DATA__", payload))
