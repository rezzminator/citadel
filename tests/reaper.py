"""Ends every process of a test run once the run is gone: `reaper.py MARK`, MARK the `NAME=value` the run puts in the
environment its processes inherit, however deep or detached. stdin reports EOF at the run's death, however it died."""

import contextlib
import os
import signal
import subprocess
import sys
import time


def marked(mark: str) -> list[int]:
    if not os.path.isdir("/proc/self"):  # macOS: `ps -E` shows the environment behind the command
        listed = subprocess.run(["ps", "-axEww", "-o", "pid=,command="], capture_output=True, text=True, check=True).stdout
        # this reaper's own command line holds the mark
        return [pid for line in listed.splitlines() if mark in line.split() and (pid := int(line.split()[0])) != os.getpid()]
    found = []
    for name in filter(str.isdigit, os.listdir("/proc")):
        with contextlib.suppress(OSError), open(f"/proc/{name}/environ", "rb") as environment:
            if mark.encode() in environment.read().split(b"\0"):
                found.append(int(name))
    return found


def main() -> None:
    sys.stdin.read()
    for _ in range(50):  # again: one of them may have started another meanwhile
        if not (found := marked(sys.argv[1])):
            break
        for pid in found:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.kill(pid, signal.SIGKILL)
        time.sleep(0.1)


if __name__ == "__main__":
    main()
