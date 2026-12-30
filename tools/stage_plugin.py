"""检查本地发布物，把同版本插件放入全新市场目录。不会修改宿主配置。"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from .build_release import source_files
    from .release_common import MARKET, ROOT, check_wheel, local_path, require, verified_release
else:
    from build_release import source_files
    from release_common import MARKET, ROOT, check_wheel, local_path, require, verified_release


def stage(release: Path, target: Path) -> None:
    destination = local_path(target)
    wheel, files = verified_release(release)
    source = source_files()
    require(all(source["src/plugin/" + k] == v for k, v in files.items()), "插件文件与源码提交不符")
    check_wheel(wheel, source["src/VERSION.json"], source)
    market = json.loads(source[MARKET])
    require(market["name"] == "researcher-local" and len(market["plugins"]) == 1
            and market["plugins"][0]["name"] == "researcher", "本地市场声明错误")
    market["plugins"][0]["source"] = {"source": "local", "path": "./plugins/researcher"}
    require(not os.path.lexists(destination) and not destination.is_relative_to(ROOT), "市场目录必须是仓库之外全新且不含链接的路径")
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".researcher-", dir=destination.parent) as temp:
        pending = Path(temp) / "marketplace"
        config = pending / MARKET
        config.parent.mkdir(parents=True)
        config.write_bytes((json.dumps(market, ensure_ascii=False, indent=2) + "\n").encode())
        for path, content in files.items():
            out = pending / "plugins" / "researcher" / path
            out.parent.mkdir(parents=True, exist_ok=True)
            with out.open("xb") as stream:
                stream.write(content)
        require(not os.path.lexists(destination), "目标已存在")
        pending.rename(destination)
    print(f"已核验并展开 {len(files)} 个插件文件，市场标识为 researcher-local")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--target", type=Path, required=True)
    args = parser.parse_args()
    stage(args.release, args.target)
