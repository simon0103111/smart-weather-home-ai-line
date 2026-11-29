"""Lightweight Windows anti-sleep keeper while VirtualBox Ubuntu VM is running."""

from __future__ import annotations

import ctypes
import os
import signal
import time

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


def set_keep_awake(enable: bool) -> None:
    if os.name != "nt":
        return
    try:
        flags = (ES_CONTINUOUS | ES_SYSTEM_REQUIRED) if enable else ES_CONTINUOUS
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except Exception:
        pass


def main() -> None:
    running = True

    def _stop(signum: int, frame: object) -> None:
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    set_keep_awake(True)
    try:
        while running:
            time.sleep(30)
            set_keep_awake(True)
    finally:
        set_keep_awake(False)


if __name__ == "__main__":
    main()
