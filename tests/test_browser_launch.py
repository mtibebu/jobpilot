"""A second Chrome on JobPilot's profile hangs; detect it instead, and clear locks left by a dead process."""
import os
import socket

import pytest

from jobpilot.sources.browser_boards import BOARDS, BrowserBusy, check_profile_lock


def _lock(d, pid):
    os.symlink(f"{socket.gethostname()}-{pid}", d / "SingletonLock")
    os.symlink("/tmp/x", d / "SingletonSocket")


def test_live_lock_reports_busy(tmp_path):
    _lock(tmp_path, os.getpid())                         # this test process is certainly alive
    with pytest.raises(BrowserBusy, match=f"kill {os.getpid()}"):
        check_profile_lock(tmp_path)
    assert (tmp_path / "SingletonLock").is_symlink()     # never removes a live lock


def test_stale_lock_is_cleared(tmp_path):
    _lock(tmp_path, 999_999_9)
    check_profile_lock(tmp_path)
    assert not (tmp_path / "SingletonLock").is_symlink() and not (tmp_path / "SingletonSocket").is_symlink()


def test_no_lock_is_fine(tmp_path):
    check_profile_lock(tmp_path)


def test_linkedin_and_indeed_skip_api_responses():
    assert not BOARDS["linkedin"].read_api_responses and not BOARDS["indeed"].read_api_responses
    assert BOARDS["lennysjobs"].read_api_responses
