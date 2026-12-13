import sys
from time import sleep


def wait_for_parent_signal() -> None:
    if sys.platform != "win32":
        sys.stdin.buffer.read(1)
        return

    import ctypes
    import msvcrt
    from ctypes import wintypes

    # A blocking CRT read on Windows can stall native module initialization in another thread.
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    peek = kernel32.PeekNamedPipe
    peek.argtypes = [
        wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
        wintypes.LPDWORD, wintypes.LPDWORD, wintypes.LPDWORD,
    ]
    peek.restype = wintypes.BOOL
    handle = msvcrt.get_osfhandle(sys.stdin.fileno())
    available = wintypes.DWORD()
    while peek(handle, None, 0, None, ctypes.byref(available), None) and not available.value:
        sleep(0.10)
