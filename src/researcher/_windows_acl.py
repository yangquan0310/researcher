"""用 Windows 安全描述符创建和检查 Researcher 私有目录和文件。"""

from __future__ import annotations

from contextlib import contextmanager
import ctypes as ct
from ctypes import wintypes as wt
from functools import lru_cache
import msvcrt
import os
from pathlib import Path
import secrets

_advapi = ct.WinDLL("advapi32", use_last_error=True)
_kernel = ct.WinDLL("kernel32", use_last_error=True)
_POINTER = ct.c_void_p
_TOKEN_QUERY = 0x0008
_OWNER_AND_DACL = 0x0001 | 0x0004
_SDDL_REVISION = 1
_SE_FILE_OBJECT = 1
_SE_DACL_PROTECTED = 0x1000
_ACL_SIZE_INFORMATION = 2
_ACCESS_ALLOWED_ACE_TYPE = 0
_INHERIT_BOTH = 0x01 | 0x02  # OBJECT_INHERIT_ACE | CONTAINER_INHERIT_ACE
_INHERITED_ACE = 0x10
_WIN_LOCAL_SYSTEM_SID = 22
_GENERIC_WRITE = 0x40000000
_CREATE_NEW = 1
_FILE_ATTRIBUTE_NORMAL = 0x80
_INVALID_HANDLE_VALUE = wt.HANDLE(-1).value


class _AllowedAce(ct.Structure):
    _fields_ = [
        ("kind", ct.c_ubyte),
        ("flags", ct.c_ubyte),
        ("size", wt.WORD),
        ("mask", wt.DWORD),
        ("sid", wt.DWORD),  # 可变长度 SID 的起点
    ]


class _Attributes(ct.Structure):
    _fields_ = [
        ("nLength", wt.DWORD),
        ("lpSecurityDescriptor", _POINTER),
        ("bInheritHandle", wt.BOOL),
    ]


_kernel.CreateFileW.argtypes = [
    wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.POINTER(_Attributes), wt.DWORD, wt.DWORD, wt.HANDLE,
]
_kernel.CreateFileW.restype = wt.HANDLE


def _checked(ok):
    if not ok:
        raise OSError("无法设置或读取用户配置的访问权限")


@lru_cache(maxsize=1)
def _user_sid() -> str:
    """从当前进程令牌获取用户 SID，避免依赖用户名或外部命令。"""
    token, size = wt.HANDLE(), wt.DWORD()
    _kernel.GetCurrentProcess.restype = wt.HANDLE
    _checked(_advapi.OpenProcessToken(wt.HANDLE(_kernel.GetCurrentProcess()), _TOKEN_QUERY, ct.byref(token)))
    try:
        # TokenUser 由指向用户 SID 的指针和一组标志组成。
        _advapi.GetTokenInformation(token, 1, None, 0, ct.byref(size))
        _checked(size.value)
        info = ct.create_string_buffer(size.value)
        _checked(_advapi.GetTokenInformation(token, 1, info, size, ct.byref(size)))
        sid, text = _POINTER.from_buffer(info), wt.LPWSTR()
        _checked(_advapi.ConvertSidToStringSidW(sid, ct.byref(text)))
        try:
            return text.value
        finally:
            _kernel.LocalFree(text)
    finally:
        _kernel.CloseHandle(token)


@contextmanager
def _security_attributes(sddl: str):
    descriptor = _POINTER()
    _checked(_advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        sddl, _SDDL_REVISION, ct.byref(descriptor), None,
    ))
    try:
        attrs = _Attributes(ct.sizeof(_Attributes), descriptor, False)
        yield ct.byref(attrs)
    finally:
        _kernel.LocalFree(descriptor)


def create_directory(path: Path) -> None:
    """首次创建即限制访问，文件和子目录继承相同的两条允许规则。"""
    user = _user_sid()
    with _security_attributes(f"O:{user}D:P(A;OICI;FA;;;{user})(A;OICI;FA;;;SY)") as attrs:
        _checked(_kernel.CreateDirectoryW(str(path), attrs))


def create_temporary_file(root: Path) -> tuple[int, Path]:
    """显式指定用户所有者，DACL 从已核验的私有目录继承。"""
    path = root / (".new-" + secrets.token_hex(16))
    with _security_attributes(f"O:{_user_sid()}") as attrs:
        handle = _kernel.CreateFileW(
            str(path), _GENERIC_WRITE, 0, attrs, _CREATE_NEW, _FILE_ATTRIBUTE_NORMAL, None,
        )
        _checked(handle and handle != _INVALID_HANDLE_VALUE)
    try:
        # 转换成功后由文件描述符接管句柄，不再通过路径重新打开。
        fd = msvcrt.open_osfhandle(handle, os.O_BINARY | os.O_WRONLY | os.O_NOINHERIT)
    except BaseException:
        _kernel.CloseHandle(wt.HANDLE(handle))
        path.unlink(missing_ok=True)
        raise
    return fd, path


def _check_rules(dacl, user, directory: bool) -> None:
    if not dacl.value or not _advapi.IsValidAcl(dacl):
        raise ValueError("用户配置访问控制列表无效")
    # ACL_SIZE_INFORMATION 依次返回规则数、使用字节数和剩余字节数。
    info = (wt.DWORD * 3)()
    _checked(_advapi.GetAclInformation(dacl, info, ct.sizeof(info), _ACL_SIZE_INFORMATION))
    has_user = False
    for index in range(info[0]):
        entry = _POINTER()
        _checked(_advapi.GetAce(dacl, index, ct.byref(entry)))
        rule = _AllowedAce.from_address(entry.value)
        offset = _AllowedAce.sid.offset
        if rule.kind != _ACCESS_ALLOWED_ACE_TYPE or rule.size < offset + 8:
            raise ValueError("用户配置访问规则无效")
        sid = ct.byref(rule, offset)
        if not _advapi.IsValidSid(sid) or rule.size != offset + _advapi.GetLengthSid(sid):
            raise ValueError("用户配置访问主体无效")
        if _advapi.EqualSid(sid, user):
            has_user = True
        elif not _advapi.IsWellKnownSid(sid, _WIN_LOCAL_SYSTEM_SID):
            raise ValueError("用户配置仅允许当前用户和 SYSTEM 访问")
        if (rule.flags & ~_INHERITED_ACE) != (_INHERIT_BOTH if directory else 0):
            raise ValueError("用户配置继承权限不安全")
    if not has_user:
        raise ValueError("用户配置缺少当前用户的访问规则")


def check_private(path: Path, directory: bool) -> None:
    """直接比较二进制 SID，避免 SDDL 将内置账户缩写后误判身份。"""
    owner, dacl, descriptor, user = _POINTER(), _POINTER(), _POINTER(), _POINTER()
    code = _advapi.GetNamedSecurityInfoW(
        str(path), _SE_FILE_OBJECT, _OWNER_AND_DACL,
        ct.byref(owner), None, ct.byref(dacl), None, ct.byref(descriptor),
    )
    _checked(code == 0)
    try:
        _checked(_advapi.ConvertStringSidToSidW(_user_sid(), ct.byref(user)))
        control, revision = wt.WORD(), wt.DWORD()
        _checked(_advapi.GetSecurityDescriptorControl(descriptor, ct.byref(control), ct.byref(revision)))
        if (not owner.value or not _advapi.IsValidSid(owner) or not _advapi.EqualSid(owner, user)
                or (directory and not (control.value & _SE_DACL_PROTECTED))):
            raise ValueError("用户配置所有者或继承权限不安全")
        _check_rules(dacl, user, directory)
    finally:
        _kernel.LocalFree(user)
        _kernel.LocalFree(descriptor)
