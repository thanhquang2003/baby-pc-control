import sys
import threading
import time
import uuid

import pytest

from babycontrol import app_blocking
from babycontrol.admin import AdminSession, AuthError
from babycontrol.blocklist import effective_blocklist
from babycontrol.config import Config, app_blocking_enabled, load_config, save_config


@pytest.fixture
def configured(tmp_path):
    config = Config(blocked_apps=["steam.exe"], blocked_sites=["example.com"])
    config.set_password("mật khẩu")
    save_config(config, tmp_path)
    return tmp_path


def test_switch_preserves_the_lists(configured):
    session = AdminSession(configured)
    assert app_blocking_enabled(configured)
    with pytest.raises(AuthError):
        session.set_app_blocking(False)
    assert session.login("mật khẩu")
    session.set_app_blocking(False)
    config = load_config(configured)
    assert effective_blocklist(config, False, app_blocking_enabled(configured)) == (
        [], ["example.com"])
    assert config.blocked_apps == ["steam.exe"]
    session.set_app_blocking(True)
    assert effective_blocklist(config, False, app_blocking_enabled(configured)) == (
        ["steam.exe"], ["example.com"])


def test_lock_screen_requests_require_current_parent_password(configured):
    apply = app_blocking.apply_request
    assert apply(b"0wrong", configured) == app_blocking.DENIED
    assert apply(b"2wrong", configured) == app_blocking.DENIED
    assert apply(b"0\xff", configured) == app_blocking.DENIED
    assert app_blocking_enabled(configured)
    assert apply("0mật khẩu".encode(), configured) == app_blocking.SAVED
    assert not app_blocking_enabled(configured)
    assert apply(b"1wrong", configured) == app_blocking.DENIED
    assert not app_blocking_enabled(configured)
    assert apply("1mật khẩu".encode(), configured) == app_blocking.SAVED
    assert app_blocking_enabled(configured)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows named pipe")
def test_windows_service_channel(configured, monkeypatch):
    import pywintypes
    import win32api
    import win32con
    import win32pipe
    import win32security

    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        sid, _ = win32security.GetTokenInformation(token, win32security.TokenUser)
    finally:
        token.Close()
    owner = win32security.ConvertSidToStringSid(sid)
    name = rf"\\.\pipe\BabyControl.Test.{uuid.uuid4()}"
    monkeypatch.setattr(app_blocking, "PIPE_NAME", name)
    monkeypatch.setattr(app_blocking, "SERVICE_OWNER", owner)
    apply = app_blocking.apply_request
    monkeypatch.setattr(app_blocking, "apply_request", lambda request: apply(request, configured))
    stop = threading.Event()
    worker = threading.Thread(target=app_blocking.serve_app_blocking, args=(stop,))
    worker.start()
    try:
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            try:
                win32pipe.WaitNamedPipe(name, 100)
                break
            except pywintypes.error:
                time.sleep(0.05)
        assert app_blocking.request_app_blocking(False, "mật khẩu") == app_blocking.SAVED
        assert not app_blocking_enabled(configured)
    finally:
        stop.set()
        worker.join(3)
        assert not worker.is_alive()
