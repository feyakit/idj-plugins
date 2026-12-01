#!/usr/bin/env python3
"""把官方订阅同步到本仓（仅标准库）。

做两件事：
1. 下载官方 subscription.json，原样写进 upstream.json（官方原样副本，不手改），
   同时写 upstream.meta.json 记录来源/时间/哈希/条目数。
2. 下载官方仓库 tarball，把 packages/*.idjplugin 镜像到本仓 packages/，
   官方删掉的包本地也删掉 —— packages/ 是纯镜像，自己的插件放 own/。

用法：
  python3 scripts/sync-upstream.py                 # 全量同步
  python3 scripts/sync-upstream.py --skip-packages # 只同步 subscription.json
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import sys
import tarfile
import urllib.request
from datetime import datetime, timezone

UA = "feyakit-idj-plugins-sync/1.0 (+https://github.com/feyakit/idj-plugins)"
DEFAULT_SUB_URL = "https://my-name-is-alan.github.io/idj-plugins/subscription.json"
DEFAULT_TARBALL_URL = "https://codeload.github.com/my-name-is-alan/idj-plugins/tar.gz/refs/heads/main"


def fetch(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def write_if_changed(path: str, data: bytes) -> bool:
    if os.path.exists(path):
        with open(path, "rb") as fh:
            if fh.read() == data:
                return False
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    return True


def sync_subscription(root: str, url: str) -> dict:
    raw = fetch(url)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SystemExit(f"官方 subscription.json 解析失败：{exc}")
    plugins = data.get("plugins")
    if not isinstance(plugins, list) or not plugins:
        raise SystemExit("官方 subscription.json 里没有 plugins，拒绝覆盖本地副本")

    text = raw.decode("utf-8").rstrip("\n") + "\n"
    payload = text.encode("utf-8")
    changed = write_if_changed(os.path.join(root, "upstream.json"), payload)

    types: dict[str, int] = {}
    for p in plugins:
        t = str((p or {}).get("type") or "unknown")
        types[t] = types.get(t, 0) + 1
    meta_path = os.path.join(root, "upstream.meta.json")
    meta = {
        "source": url,
        "upstreamName": data.get("name"),
        # 只在内容真的变了才刷新时间，避免每天一次的纯时间戳提交
        "fetchedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sha256": hashlib.sha256(payload).hexdigest(),
        "plugins": len(plugins),
        "types": dict(sorted(types.items())),
    }
    if changed or not os.path.exists(meta_path):
        write_if_changed(
            meta_path, (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        )
    else:
        with open(meta_path, encoding="utf-8") as fh:
            old = json.load(fh)
        meta = {**old, "sha256": meta["sha256"], "plugins": meta["plugins"], "types": meta["types"]}
    print(
        f"upstream.json {'已更新' if changed else '无变化'}：{len(plugins)} 条 {types}"
        f"（上次内容变更 {meta.get('fetchedAt')}）"
    )
    return meta


def sync_packages(root: str, tarball_url: str) -> None:
    blob = fetch(tarball_url, timeout=180)
    pkg_dir = os.path.join(root, "packages")
    os.makedirs(pkg_dir, exist_ok=True)

    seen: set[str] = set()
    added = updated = 0
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tf:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            parts = member.name.split("/")
            if len(parts) < 3 or parts[-2] != "packages" or not parts[-1].endswith(".idjplugin"):
                continue
            fname = os.path.basename(parts[-1])
            fh = tf.extractfile(member)
            if fh is None:
                continue
            data = fh.read()
            # 只接受合法 JSON，坏包不入库
            try:
                json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                print(f"跳过非法包 {fname}", file=sys.stderr)
                continue
            target = os.path.join(pkg_dir, fname)
            existed = os.path.exists(target)
            if write_if_changed(target, data):
                if existed:
                    updated += 1
                else:
                    added += 1
            seen.add(fname)

    removed = 0
    for fname in sorted(os.listdir(pkg_dir)):
        if fname.endswith(".idjplugin") and fname not in seen:
            os.remove(os.path.join(pkg_dir, fname))
            removed += 1

    print(f"packages/: 新增 {added} / 更新 {updated} / 删除 {removed} / 共 {len(seen)} 个包")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="同步官方 i短剧插件订阅到本仓")
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ap.add_argument("--sub-url", default=DEFAULT_SUB_URL)
    ap.add_argument("--tarball-url", default=DEFAULT_TARBALL_URL)
    ap.add_argument("--skip-packages", action="store_true")
    args = ap.parse_args(argv)

    root = os.path.abspath(args.root)
    sync_subscription(root, args.sub_url)
    if not args.skip_packages:
        sync_packages(root, args.tarball_url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
