"""Process-wide memory metrics using standard operating-system interfaces."""

def memory_sample() -> dict:
    """Return OS working set and private commit on Windows, peak RSS on Unix."""
    import sys
    if sys.platform != "win32":
        import resource
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return {"peak_rss_bytes": rss if sys.platform == "darwin" else rss * 1024}

    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [(name, wintypes.DWORD) for name in ("size", "faults")] + [
            (name, ctypes.c_size_t) for name in (
                "peak_working", "working", "peak_paged_pool", "paged_pool", "peak_nonpaged_pool",
                "nonpaged_pool", "pagefile", "peak_pagefile", "private",
            )
        ]

    counters = Counters()
    counters.size = ctypes.sizeof(counters)
    process = ctypes.windll.kernel32.GetCurrentProcess
    process.restype = wintypes.HANDLE
    read = ctypes.windll.psapi.GetProcessMemoryInfo
    read.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    if not read(process(), ctypes.byref(counters), counters.size):
        raise ctypes.WinError()
    return {"working_set_bytes": counters.working, "private_commit_bytes": counters.private,
            "peak_working_set_bytes": counters.peak_working}
