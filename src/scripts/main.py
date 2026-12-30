"""兼容旧开发命令。独立安装请使用 researcher。"""

from pathlib import Path
import sys


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from researcher.main import main

    raise SystemExit(main())
