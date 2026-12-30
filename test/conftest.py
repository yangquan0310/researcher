"""测试进程仅使用隔离的用户目录，禁用真实网络连接。"""

import os
import socket
import tempfile

import pytest

_HOME = tempfile.TemporaryDirectory(prefix="researcher-tests-")
for _name in tuple(os.environ):
    if _name.startswith(("ZOTERO_", "SEMANTIC_SCHOLAR_", "SUMMARIZE_", "WFDATA_", "WIKI_", "RESEARCHER_")) and _name != "RESEARCHER_PACKAGE_ROOT":
        os.environ.pop(_name)
os.environ.update(HOME=_HOME.name, USERPROFILE=_HOME.name)


def _offline(*args, **kwargs):
    raise AssertionError("离线回归测试禁用真实网络")


@pytest.fixture(autouse=True)
def _isolate_network(monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", _offline)
    monkeypatch.setattr(socket.socket, "connect_ex", _offline)
    monkeypatch.setattr(socket, "create_connection", _offline)
