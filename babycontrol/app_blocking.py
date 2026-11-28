"""Local service channel for changing the app switch from the kiosk."""
from __future__ import annotations

import time

from .config import ConfigCorrupt, load_config, set_app_blocking

PIPE_NAME = r"\\.\pipe\BabyControl.AppBlocking"
SERVICE_OWNER = "S-1-5-18"
MAX_REQUEST = 4096
TIMEOUT = 2
POLL = 0.05
SAVED = b"saved"
DENIED = b"denied"
FAILED = b"failed"


def apply_request(request: bytes, base=None) -> bytes:
    if not 2 <= len(request) <= MAX_REQUEST or request[:1] not in (b"0", b"1"):
        return DENIED
    try:
        password = request[1:].decode("utf-8")
        if not load_config(base).verify_password(password):
            return DENIED
        set_app_blocking(request[:1] == b"1", base)
    except UnicodeDecodeError:
        return DENIED
    except (ConfigCorrupt, OSError, ValueError):
        return FAILED
    return SAVED


def request_app_blocking(enabled: bool, password: str) -> bytes:
    import pywintypes
    import ntsecuritycon
    import win32con
    import win32file
    import win32pipe
    import win32security
    import winerror

    request = (b"1" if enabled else b"0") + password.encode("utf-8")
    if not 2 <= len(request) <= MAX_REQUEST:
        return DENIED
    try:
        # Exact access omits FILE_CREATE_PIPE_INSTANCE (included in GENERIC_WRITE).
        access = (win32con.SYNCHRONIZE | win32con.READ_CONTROL
                  | ntsecuritycon.FILE_READ_ATTRIBUTES | ntsecuritycon.FILE_WRITE_ATTRIBUTES
                  | ntsecuritycon.FILE_READ_DATA | ntsecuritycon.FILE_WRITE_DATA)
        flags = win32con.SECURITY_SQOS_PRESENT | win32file.SECURITY_IDENTIFICATION
        pipe = win32file.CreateFile(
            PIPE_NAME, access, 0, None, win32file.OPEN_EXISTING, flags, None
        )
        try:
            descriptor = win32security.GetSecurityInfo(
                pipe, win32security.SE_FILE_OBJECT, win32security.OWNER_SECURITY_INFORMATION)
            owner = win32security.ConvertSidToStringSid(descriptor.GetSecurityDescriptorOwner())
            if owner != SERVICE_OWNER:
                return FAILED
            win32pipe.SetNamedPipeHandleState(
                pipe, win32pipe.PIPE_READMODE_MESSAGE | win32pipe.PIPE_NOWAIT, None, None)
            error, written = win32file.WriteFile(pipe, request)
            if error or written != len(request):
                return FAILED
            deadline = time.monotonic() + TIMEOUT
            while time.monotonic() < deadline:
                try:
                    error, response = win32file.ReadFile(pipe, 16)
                    return response if not error else FAILED
                except pywintypes.error as exc:
                    if exc.winerror != winerror.ERROR_NO_DATA:
                        return FAILED
                time.sleep(POLL)
        finally:
            pipe.Close()
    except pywintypes.error:
        pass
    return FAILED


def serve_app_blocking(stopping) -> None:
    import pywintypes
    import win32file
    import win32pipe
    import win32security
    import winerror

    security = pywintypes.SECURITY_ATTRIBUTES()
    security.SECURITY_DESCRIPTOR = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        f"O:{SERVICE_OWNER}D:P(A;;GA;;;{SERVICE_OWNER})(A;;0x00120183;;;IU)", 1)
    pipe = win32pipe.CreateNamedPipe(
        PIPE_NAME, win32pipe.PIPE_ACCESS_DUPLEX | win32pipe.FILE_FLAG_FIRST_PIPE_INSTANCE,
        win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_READMODE_MESSAGE
        | win32pipe.PIPE_NOWAIT | win32pipe.PIPE_REJECT_REMOTE_CLIENTS,
        1, 64, MAX_REQUEST, 0, security,
    )
    try:
        while not stopping.is_set():
            try:
                result = win32pipe.ConnectNamedPipe(pipe, None)
            except pywintypes.error as exc:
                result = exc.winerror
            if result in (0, winerror.ERROR_PIPE_LISTENING):
                stopping.wait(POLL)
                continue
            try:
                if result == winerror.ERROR_PIPE_CONNECTED:
                    _handle_connection(pipe, stopping)
                elif result != winerror.ERROR_NO_DATA:
                    raise OSError(result, "ConnectNamedPipe")
            finally:
                win32pipe.DisconnectNamedPipe(pipe)
    finally:
        pipe.Close()


def _handle_connection(pipe, stopping) -> None:
    import pywintypes
    import win32file
    import winerror

    deadline = time.monotonic() + TIMEOUT
    replied = False
    while not stopping.is_set() and time.monotonic() < deadline:
        try:
            error, request = win32file.ReadFile(pipe, MAX_REQUEST)
        except pywintypes.error as exc:
            if exc.winerror != winerror.ERROR_NO_DATA:
                return
            stopping.wait(POLL)
            continue
        if error or replied:
            return
        response = apply_request(request)
        try:
            error, written = win32file.WriteFile(pipe, response)
        except pywintypes.error as exc:
            if exc.winerror in (winerror.ERROR_NO_DATA, winerror.ERROR_BROKEN_PIPE,
                                winerror.ERROR_PIPE_NOT_CONNECTED):
                return
            raise
        if error or written != len(response):
            return
        # Keep the connection until the client has read the reply and closed it.
        replied = True
        deadline = time.monotonic() + TIMEOUT
