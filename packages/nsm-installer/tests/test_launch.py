"""The packaged exe's own start (launch.py): what the programs it starts get."""
import ctypes
import os
import subprocess
import sys

import pytest

from nsm_installer import launch


def throttling(proc):
    """A process's power throttling as set: (who decides: 0 Windows, 1 the setting; throttled: 1)."""
    state = (ctypes.c_uint32 * 3)(1, 0, 0)
    get = ctypes.WinDLL("kernel32", use_last_error=True).GetProcessInformation
    get.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    assert get(int(proc._handle), 4, state, ctypes.sizeof(state)), ctypes.get_last_error()
    return state[1], state[2]


@pytest.mark.skipif(os.name != "nt", reason="Windows' power throttling")
def test_a_program_we_start_is_never_throttled(monkeypatch):
    def started():
        proc = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
        try:
            return throttling(proc)
        finally:
            proc.communicate(b"\n", timeout=30)
    assert started() == (0, 0)
    monkeypatch.setattr(subprocess.Popen, "__init__", subprocess.Popen.__init__)     # put back after the test
    launch.programs_we_start()
    assert started() == (1, 0)
