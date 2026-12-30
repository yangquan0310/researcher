"""Researcher 共享业务库及本地执行入口。"""

import json
from pathlib import Path

_PACKAGE = Path(__file__).resolve().parent
DATA_DIR = _PACKAGE
if _PACKAGE.parent.name == "src" and not (_PACKAGE / "VERSION.json").exists():
    DATA_DIR = _PACKAGE.parent

__version__ = json.loads((DATA_DIR / "VERSION.json").read_text(encoding="utf-8"))["version"]
