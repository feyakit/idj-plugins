#!/usr/bin/env python3
"""发布前的确定性自检门：subscription.json 必须与仓内插件包逐条对得上。

为什么需要
----------
subscription.json 是「上游清单 upstream.json」和「仓内插件包」两路合成的。
只要任何一路落后，就会发布出「清单写 1.0.17、包里其实是 1.0.9」这种混合结果——
App 会按清单显示版本号，装到的却是旧代码，而且点「检查更新」看不出问题。
所以构建完必须断言两条路一致，不一致就让 CI fail，不静默发布。

检查项（任一不满足 => 退出码 1）
--------------------------------
1. 清单里每个本地路径条目（packages/ 或 own/）：
   文件存在、可解析、bundle.manifest.id == 条目 id、bundle.manifest.version == 条目 version。
   **版本不一致是 error，不是 warn**（历史实现只 warn，导致旧包照发）。
2. 每个 packages/*.idjplugin 都必须在清单里有一条版本匹配的条目（上游新增包不会被漏发）。
3. own/ 里的自有插件必须仍由 own/ 那份提供（manifest 指回 packages/ 即视为版本回退），
   且 version 与 own bundle 一致、integrity.files 与 files 内容一致。
4. 清单 id 集合 == 上游 id 集合 ∪ extra.json 的 id 集合 − extra.json.remove（不许悄悄丢条目）。

用法
----
  python3 scripts/verify-subscription.py            # 校验，通过打印摘要
  python3 scripts/verify-subscription.py --root .
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sys


class Gate:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.notes: list[str] = []

    def error(self, msg: str) -> None:
        self.errors.append(msg)

    def note(self, msg: str) -> None:
        self.notes.append(msg)


def load(path: str, gate: Gate, required: bool = True) -> dict:
    if not os.path.exists(path):
        if required:
            gate.error(f"缺少文件 {path}")
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        gate.error(f"{path} 无法解析：{exc}")
        return {}
    if not isinstance(data, dict):
        gate.error(f"{path} 顶层必须是对象")
        return {}
    return data


def sha256_b64(text: str) -> str:
    return "sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii")


def bundle_of(path: str, gate: Gate) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            bundle = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        gate.error(f"{path} 不是合法插件包：{exc}")
        return {}
    if not isinstance(bundle.get("manifest"), dict):
        gate.error(f"{path} 缺少 manifest 段")
        return {}
    return bundle


def check_entries(root: str, entries: list[dict], gate: Gate) -> dict[str, dict]:
    """1) 清单条目与包文件必须版本一致。返回 id -> 条目。"""
    by_id: dict[str, dict] = {}
    for entry in entries:
        pid = str(entry.get("id") or "")
        manifest = str(entry.get("manifest") or "")
        if not pid or not manifest:
            gate.error(f"清单条目缺 id/manifest：{entry!r}")
            continue
        if pid in by_id:
            gate.error(f"id 重复：{pid}")
            continue
        by_id[pid] = entry
        if manifest.startswith(("http://", "https://")):
            gate.note(f"{pid}: manifest 是外部 URL，跳过本地一致性检查")
            continue
        full = os.path.join(root, manifest)
        if not os.path.exists(full):
            gate.error(f"{pid}: manifest 指向的文件不存在 {manifest}")
            continue
        bundle = bundle_of(full, gate)
        if not bundle:
            continue
        bm = bundle["manifest"]
        if str(bm.get("id")) != pid:
            gate.error(f"{manifest}: 包 id={bm.get('id')!r} 与清单 id={pid!r} 不一致")
        if str(bm.get("version")) != str(entry.get("version")):
            gate.error(
                f"{manifest}: 包版本 {bm.get('version')!r} 与清单版本 {entry.get('version')!r} 不一致"
                "（清单与插件包不同步，拒绝发布）"
            )
        integrity = (bm.get("integrity") or {}).get("files") or {}
        raw_files = bundle.get("files")
        files: dict = raw_files if isinstance(raw_files, dict) else {}
        for fname, code in integrity.items():
            src = files.get(fname)
            if not isinstance(src, str):
                gate.error(f"{manifest}: integrity 声明了 {fname} 但 files 里没有")
            elif sha256_b64(src) != code:
                gate.error(f"{manifest}: {fname} 的 sha256 与 integrity 不符")
    return by_id


def check_packages_coverage(root: str, by_id: dict[str, dict], gate: Gate) -> None:
    """2) packages/ 每个镜像包都必须被清单覆盖且版本一致。"""
    pkg_dir = os.path.join(root, "packages")
    if not os.path.isdir(pkg_dir):
        gate.error("缺少 packages/ 目录（先跑 scripts/sync-upstream.py）")
        return
    files = sorted(f for f in os.listdir(pkg_dir) if f.endswith(".idjplugin"))
    if not files:
        gate.error("packages/ 里没有 .idjplugin 包")
        return
    for fname in files:
        rel = f"packages/{fname}"
        bundle = bundle_of(os.path.join(pkg_dir, fname), gate)
        if not bundle:
            continue
        pid = str(bundle["manifest"].get("id"))
        entry = by_id.get(pid)
        if entry is None:
            gate.error(f"{rel}: 包 id={pid} 在清单里没有条目（会被漏发）")
            continue
        if str(entry.get("manifest")) == f"own/{fname}":
            continue  # 自有覆盖，交给 check_own 校验
        if str(entry.get("manifest")) != rel:
            gate.error(f"{rel}: 清单里该 id 指向 {entry.get('manifest')}，与镜像包路径不一致")


def check_own(root: str, by_id: dict[str, dict], gate: Gate) -> list[str]:
    """3) own/ 自有插件不许回退成上游包。"""
    own_dir = os.path.join(root, "own")
    if not os.path.isdir(own_dir):
        gate.error("缺少 own/ 目录")
        return []
    files = sorted(f for f in os.listdir(own_dir) if f.endswith(".idjplugin"))
    if not files:
        gate.error("own/ 里没有 .idjplugin 包")
        return []
    names: list[str] = []
    for fname in files:
        rel = f"own/{fname}"
        names.append(fname)
        bundle = bundle_of(os.path.join(own_dir, fname), gate)
        if not bundle:
            continue
        pid = str(bundle["manifest"].get("id"))
        entry = by_id.get(pid)
        if entry is None:
            gate.error(f"{rel}: 自有插件 {pid} 在清单里没有条目（已被丢弃）")
            continue
        if str(entry.get("manifest")) != rel:
            gate.error(
                f"{rel}: 清单里 {pid} 指回 {entry.get('manifest')}，自有修复被上游版本覆盖（回退）"
            )
    return names


def check_id_set(entries: list[dict], upstream: dict, extra: dict, gate: Gate) -> None:
    """4) 清单 id 集合必须等于 上游 ∪ extra − remove。"""
    if not upstream.get("plugins"):
        gate.error("upstream.json 没有 plugins，无法核对 id 集合")
        return
    expected = {str(p.get("id")) for p in upstream["plugins"] if isinstance(p, dict) and p.get("id")}
    expected |= {str(p.get("id")) for p in (extra.get("plugins") or []) if isinstance(p, dict) and p.get("id")}
    expected -= {str(x) for x in (extra.get("remove") or [])}
    actual = {str(e.get("id")) for e in entries}
    for pid in sorted(expected - actual):
        gate.error(f"清单缺少条目：{pid}")
    for pid in sorted(actual - expected):
        gate.error(f"清单里多出条目：{pid}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="校验 subscription.json 与仓内插件包一致")
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)
    gate = Gate()

    sub = load(os.path.join(root, "subscription.json"), gate)
    upstream = load(os.path.join(root, "upstream.json"), gate)
    extra = load(os.path.join(root, "extra.json"), gate, required=False)
    entries = sub.get("plugins") if isinstance(sub.get("plugins"), list) else []
    if not entries:
        gate.error("subscription.json 里没有 plugins")
        return 1

    by_id = check_entries(root, entries, gate)
    check_packages_coverage(root, by_id, gate)
    own_names = check_own(root, by_id, gate)
    check_id_set(entries, upstream, extra, gate)

    for n in gate.notes:
        print(f"NOTE  {n}")
    if gate.errors:
        for e in gate.errors:
            print(f"ERROR {e}", file=sys.stderr)
        print(f"自检未通过：{len(gate.errors)} 个错误，禁止发布", file=sys.stderr)
        return 1

    print(
        f"自检通过：清单 {len(entries)} 条 = 镜像 {len(os.listdir(os.path.join(root, 'packages')))} 个包 "
        f"+ 自有覆盖 {len(own_names)} 个（{', '.join(own_names)}）；版本与 integrity 全部一致"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
