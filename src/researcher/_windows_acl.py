"""用 Windows 安全描述符创建和检查 Researcher 私有目录。"""

from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
from functools import lru_cache
from pathlib import Path
import re

_advapi = ct.WinDLL("advapi32", use_last_error=True)
_kernel = ct.WinDLL("kernel32", use_last_error=True)
_POINTER = ct.c_void_p
_TOKEN_QUERY = 0x0008
_OWNER_AND_DACL = 0x0001 | 0x0004
_SDDL_REVISION = 1
_SE_FILE_OBJECT = 1


class _Attributes(ct.Structure):
    _fields_ = [
        ("nLength", wt.DWORD),
        ("lpSecurityDescriptor", _POINTER),
        ("bInheritHandle", wt.BOOL),
    ]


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


def create_directory(path: Path) -> None:
    """首次创建即限制访问，文件和子目录继承相同的两条允许规则。"""
    user = _user_sid()
    sddl = f"O:{user}D:P(A;OICI;FA;;;{user})(A;OICI;FA;;;SY)"
    descriptor = _POINTER()
    _checked(_advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        sddl, _SDDL_REVISION, ct.byref(descriptor), None,
    ))
    try:
        attrs = _Attributes(ct.sizeof(_Attributes), descriptor, False)
        _checked(_kernel.CreateDirectoryW(str(path), ct.byref(attrs)))
    finally:
        _kernel.LocalFree(descriptor)


def _descriptor(path: Path) -> str:
    owner, dacl, descriptor = _POINTER(), _POINTER(), _POINTER()
    code = _advapi.GetNamedSecurityInfoW(
        str(path), _SE_FILE_OBJECT, _OWNER_AND_DACL,
        ct.byref(owner), None, ct.byref(dacl), None, ct.byref(descriptor),
    )
    _checked(code == 0)
    try:
        _checked(dacl.value)
        text = wt.LPWSTR()
        _checked(_advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW(
            descriptor, _SDDL_REVISION, _OWNER_AND_DACL, ct.byref(text), None,
        ))
        try:
            return text.value
        finally:
            _kernel.LocalFree(text)
    finally:
        _kernel.LocalFree(descriptor)


def check_private(path: Path, directory: bool) -> None:
    """只接受当前用户拥有的文件和目录，限制继承和访问主体。"""
    user = _user_sid()
    owner, _, acl = _descriptor(path).partition("D:")
    flags, _, _ = acl.partition("(")
    rules = re.findall(r"\(([^()]*)\)", acl)
    if owner != f"O:{user}" or not rules or (directory and "P" not in flags):
        raise ValueError("用户配置所有者或继承权限不安全")
    for rule in rules:
        fields = rule.split(";")
        if len(fields) != 6 or fields[0] != "A" or fields[5] not in {user, "SY"}:
            raise ValueError("用户配置仅允许当前用户和 SYSTEM 访问")
        if directory and not ("CI" in fields[1] and "OI" in fields[1]):
            raise ValueError("用户目录必须向文件和子目录继承私有权限")
