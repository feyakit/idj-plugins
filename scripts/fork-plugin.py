#!/usr/bin/env python3
"""把一个官方插件「分叉」到 own/，用于自己改代码（例如修 missav 的站点验证）。

它做三件事：
1. 复制 packages/<name>.idjplugin -> own/<name>.idjplugin
2. 把 manifest.update.url 改成本仓地址（否则 App「检查更新」会被拉回上游）
3. 重算 integrity.files 的 sha256（改了 main.js 必须重算，否则 App 校验不过）

最后打印可以直接贴进 extra.json 的条目（同 id 会覆盖官方条目）。

用法：
  python3 scripts/fork-plugin.py missav
  python3 scripts/fork-plugin.py missav --base-url https://feyakit.github.io/idj-plugins
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sys

DEFAULT_BASE_URL = "https://feyakit.github.io/idj-plugins"


def sha256_b64(text: str) -> str:
    return "sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="把官方插件复制到 own/ 以便自己维护")
    ap.add_argument("name", help="插件文件名（不带 .idjplugin），例如 missav")
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ap.add_argument("--out-dir", default="own")
    ap.add_argument("--base-url", default=DEFAULT_BASE_URL)
    args = ap.parse_args(argv)

    root = os.path.abspath(args.root)
    fname = args.name if args.name.endswith(".idjplugin") else f"{args.name}.idjplugin"
    src = os.path.join(root, "packages", fname)
    if not os.path.exists(src):
        print(f"找不到 {src}", file=sys.stderr)
        return 1

    with open(src, encoding="utf-8") as fh:
        bundle = json.load(fh)
    manifest = bundle.get("manifest")
    files = bundle.get("files")
    if not isinstance(manifest, dict) or not isinstance(files, dict):
        print(f"{fname} 不是合法的 .idjplugin", file=sys.stderr)
        return 1

    out_rel = f"{args.out_dir.strip('/')}/{fname}"
    manifest["update"] = {"url": f"{args.base_url.rstrip('/')}/{out_rel}"}
    integrity = manifest.setdefault("integrity", {})
    integrity["files"] = {name: sha256_b64(src_text) for name, src_text in files.items() if isinstance(src_text, str)}

    dst = os.path.join(root, out_rel)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(bundle, ensure_ascii=False, indent=2) + "\n")

    entry = {
        "id": manifest.get("id"),
        "name": manifest.get("name"),
        "version": manifest.get("version"),
        "type": manifest.get("type", "video"),
        "adult": bool(manifest.get("adult", False)),
        "description": manifest.get("description", ""),
        "manifest": out_rel,
    }
    print(f"已写出 {out_rel}（update.url={manifest['update']['url']}）")
    print("把下面这条加到 extra.json 的 plugins 里（同 id 会覆盖官方条目）：")
    print(json.dumps(entry, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
