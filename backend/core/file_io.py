"""Deterministic JSON serialization and atomic file publication."""

import json
import tempfile
import time
from pathlib import Path


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def retry_windows_file_access(operation):
    # A Windows file handle may briefly deny access or replacement.
    retry_delays = (0.01, 0.02, 0.04, 0.08, 0.16, 0.25)
    for attempt in range(len(retry_delays) + 1):
        try:
            return operation()
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in (5, 32, 33) or attempt == len(retry_delays):
                raise
            time.sleep(retry_delays[attempt])


def atomic_write(path, contents):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False
        ) as stream:
            temporary = Path(stream.name)
            stream.write(contents)
        retry_windows_file_access(lambda: temporary.replace(path))
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                # Preserve the publication error if the temporary file is also locked.
                pass
