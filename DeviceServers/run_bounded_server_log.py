"""Run a device server with a single size-limited Python stdout/stderr log."""

import io
import os
import runpy
import sys
import traceback
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from threading import Lock


class BoundedLog(io.TextIOBase):
    encoding = "utf-8"
    errors = "backslashreplace"

    def __init__(self, path, max_bytes):
        if max_bytes <= 0:
            raise ValueError("Log size limit must be positive")
        self._file = open(path, "ab", buffering=0)
        self._max_bytes = max_bytes
        self._lock = Lock()

    def write(self, text):
        data = text.encode(self.encoding, self.errors)
        with self._lock:
            if self._file.seek(0, os.SEEK_END) + len(data) > self._max_bytes:
                self._file.truncate(0)
            self._file.write(data[-self._max_bytes:])
        return len(text)

    def writable(self):
        return True

    def close(self):
        self._file.close()
        super().close()


def main():
    log_path, max_bytes, script, *args = sys.argv[1:]
    script = Path(script).resolve()
    sys.argv[:] = [str(script), *args]
    sys.path[0] = str(script.parent)
    with BoundedLog(log_path, int(max_bytes)) as log:
        with redirect_stdout(log), redirect_stderr(log):
            try:
                runpy.run_path(str(script), run_name="__main__")
            except Exception:
                traceback.print_exc()
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
