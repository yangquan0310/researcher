"""用内存中的 Windows 安全描述符验证身份与授权，不依赖管理员权限。"""

import ctypes as ct
from ctypes import wintypes as wt
import os

import pytest

if os.name != "nt":
    pytest.skip("仅在 Windows 检查原生访问控制列表", allow_module_level=True)

from researcher import _windows_acl as acl
from researcher._private_files import create_private_file


@pytest.fixture
def check_descriptor(monkeypatch, tmp_path):
    """只替换文件系统查询，安全描述符、所有者与权限均由系统 API 处理。"""
    api = acl._advapi

    def check(sddl, *, directory=True):
        def read_security(path, kind, parts, owner, group, dacl, sacl, output):
            assert api.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, output, None)
            descriptor = ct.cast(output, ct.POINTER(ct.c_void_p)).contents
            present, defaulted = wt.BOOL(), wt.BOOL()
            assert api.GetSecurityDescriptorOwner(descriptor, owner, ct.byref(defaulted))
            assert api.GetSecurityDescriptorDacl(descriptor, ct.byref(present), dacl, ct.byref(defaulted))
            return 0

        monkeypatch.setattr(api, "GetNamedSecurityInfoW", read_security)
        acl.check_private(tmp_path / "private", directory)

    return check


def test_builtin_administrator_sid_matches_owner_and_trustee(monkeypatch, check_descriptor):
    # LA 是本机内置管理员账户，BA 是管理员组。用系统解析的数字 SID 模拟进程用户。
    sid, text = ct.c_void_p(), wt.LPWSTR()
    assert acl._advapi.ConvertStringSidToSidW("LA", ct.byref(sid))
    try:
        assert acl._advapi.ConvertSidToStringSidW(sid, ct.byref(text))
        numeric = text.value
    finally:
        acl._kernel.LocalFree(text)
        acl._kernel.LocalFree(sid)
    monkeypatch.setattr(acl, "_user_sid", lambda: numeric)
    check_descriptor("O:LAD:P(A;OICI;FA;;;LA)(A;OICI;FA;;;SY)")
    check_descriptor("O:LAD:(A;ID;FA;;;LA)(A;ID;FA;;;SY)", directory=False)
    with pytest.raises(ValueError):
        check_descriptor("O:BAD:P(A;OICI;FA;;;LA)(A;OICI;FA;;;SY)")
    with pytest.raises(ValueError):
        check_descriptor("O:BAD:(A;ID;FA;;;LA)(A;ID;FA;;;SY)", directory=False)
    with pytest.raises(ValueError):
        check_descriptor("O:LAD:P(A;OICI;FA;;;SY)")


@pytest.mark.parametrize("dacl", [
    "P",  # 空访问控制列表
    "PNO_ACCESS_CONTROL",  # NULL DACL 不限制访问
    "P(A;OICINP;FA;;;{user})",  # 禁止后续继承
    "(A;OICI;FA;;;{user})",  # 未阻断来自父目录的继承
    "P(A;OI;FA;;;{user})",  # 子目录无法继承
    "P(A;OICIIO;FA;;;{user})",  # 仅继承，不在当前目录生效
    "P(A;OICI;FA;;;{user})(A;OICI;FR;;;WD)",  # 允许所有人读取
    "P(A;OICI;FA;;;{user})(A;OICI;FR;;;BA)",  # 允许管理员组读取
    "P(D;OICI;FR;;;{user})(A;OICI;FA;;;{user})",  # 非允许类型的规则
])
def test_rejects_unsafe_directory_aces(check_descriptor, dacl):
    user = acl._user_sid()
    with pytest.raises(ValueError):
        check_descriptor(f"O:{user}D:" + dacl.format(user=user))


def test_private_file_rejects_another_inherited_principal(check_descriptor):
    user = acl._user_sid()
    with pytest.raises(ValueError):
        check_descriptor(f"O:{user}D:(A;ID;FA;;;{user})(A;ID;FR;;;WD)", directory=False)


@pytest.fixture
def private_home(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    directory = tmp_path / ".researcher"
    acl.create_directory(directory)
    return directory


def test_staged_file_requests_token_user_at_creation(private_home, monkeypatch):
    # 普通账户的默认所有者也可能正好是用户，故在真实创建前核对传给系统的描述符。
    create = acl._kernel.CreateFileW
    created = []

    def inspect(path, access, share, attrs, disposition, flags, template):
        security = ct.cast(attrs, ct.POINTER(acl._Attributes)).contents
        assert not security.bInheritHandle
        assert share == 0
        assert disposition == 1  # CREATE_NEW
        owner, defaulted, user = ct.c_void_p(), wt.BOOL(), ct.c_void_p()
        assert acl._advapi.GetSecurityDescriptorOwner(
            ct.c_void_p(security.lpSecurityDescriptor), ct.byref(owner), ct.byref(defaulted)
        )
        assert owner.value and not defaulted
        assert acl._advapi.ConvertStringSidToSidW(acl._user_sid(), ct.byref(user))
        try:
            assert acl._advapi.EqualSid(owner, user)
        finally:
            acl._kernel.LocalFree(user)
        created.append(path)
        return create(path, access, share, attrs, disposition, flags, template)

    monkeypatch.setattr(acl._kernel, "CreateFileW", inspect)
    content = '{"manage":{"wiki_root":"~/资料库"}}' + "\n"
    create_private_file("config.json", content)
    assert len(created) == 1
    target = private_home / "config.json"
    assert list(private_home.iterdir()) == [target]
    assert target.read_bytes() == content.encode("utf-8")
    acl.check_private(target, directory=False)


def test_staging_collision_preserves_existing_file(private_home, monkeypatch):
    import secrets

    monkeypatch.setattr(secrets, "token_hex", lambda n: "occupied")
    existing = private_home / ".new-occupied"
    existing.write_bytes(b"previous")
    with pytest.raises(OSError):
        create_private_file("config.json", "{}")
    assert list(private_home.iterdir()) == [existing]
    assert existing.read_bytes() == b"previous"


def test_success_does_not_remove_a_reused_staging_name(private_home, monkeypatch):
    rename = os.rename

    def publish(staged, path):
        rename(staged, path)
        staged.write_bytes(b"other writer")

    monkeypatch.setattr(os, "rename", publish)
    create_private_file("config.json", "{}")
    assert (private_home / "config.json").read_bytes() == b"{}"
    assert [p.read_bytes() for p in private_home.glob(".new-*")] == [b"other writer"]


@pytest.mark.parametrize("step", ["msvcrt.open_osfhandle", "os.fdopen"])
def test_staging_failure_closes_handle_and_removes_new_file(private_home, monkeypatch, step):
    def fail(*args, **kwargs):
        raise OSError("模拟打开失败")

    monkeypatch.setattr(step, fail)
    with pytest.raises(OSError, match="模拟打开失败"):
        create_private_file("config.json", "{}")
    assert not list(private_home.iterdir())


def test_staged_file_permissions_are_checked_before_writing(private_home, monkeypatch):
    check = acl.check_private

    def reject_file(path, directory):
        check(path, directory)
        if not directory:
            assert path.stat().st_size == 0
            raise ValueError("模拟权限不安全")

    monkeypatch.setattr(acl, "check_private", reject_file)
    with pytest.raises(ValueError, match="模拟权限不安全"):
        create_private_file("config.json", "{}")
    assert not list(private_home.iterdir())
