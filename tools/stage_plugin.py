"""检查本地发布物，把同版本插件放入全新市场目录。不会修改宿主配置。"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from .build_release import source_files
    from .release_common import (MARKET, PLUGIN_DIR, PLUGIN_FILES, ROOT, check_market, check_wheel,
                                 local_path, plugin_source, require, verified_release)
else:
    from build_release import source_files
    from release_common import (MARKET, PLUGIN_DIR, PLUGIN_FILES, ROOT, check_market, check_wheel,
                                local_path, plugin_source, require, verified_release)


def write_market(root: Path, manifest: bytes, plugin: dict[str, bytes]) -> None:
    """只展开已核验的市场清单和归档成员，不从工作区复制文件。"""
    require(plugin.keys() == PLUGIN_FILES, "插件文件与允许清单不一致")
    root.mkdir(mode=0o700)
    config = root / MARKET
    config.parent.mkdir(parents=True)
    config.write_bytes(manifest)
    for path, data in plugin.items():
        out = root / PLUGIN_DIR / path
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("xb") as stream:
            stream.write(data)


def stage(release: Path, target: Path) -> None:
    destination = local_path(target)
    wheel, files = verified_release(release)
    source = source_files()
    require(plugin_source(source) == files, "插件文件与源码提交不符")
    check_wheel(wheel, source["src/VERSION.json"], source)
    market = check_market(source[MARKET])
    market["name"] = "researcher-local"
    market["interface"]["displayName"] = "Researcher Local"
    require(not os.path.lexists(destination) and not destination.is_relative_to(ROOT), "市场目录必须是仓库之外全新且不含链接的路径")
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".researcher-", dir=destination.parent) as temp:
        pending = Path(temp) / "marketplace"
        write_market(pending, (json.dumps(market, ensure_ascii=False, indent=2) + "\n").encode(), files)
        require(not os.path.lexists(destination), "目标已存在")
        pending.rename(destination)
    print(f"已核验并展开 {len(files)} 个插件文件，市场标识为 researcher-local")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", type=Path, required=True)
    parser.add_argument("--target", type=Path, required=True)
    args = parser.parse_args()
    stage(args.release, args.target)
