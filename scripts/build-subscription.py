#!/usr/bin/env python3
"""合并 upstream.json + extra.json，生成客户端使用的 subscription.json。

设计约束
--------
* 只用 Python 标准库，保证 GitHub runner 上零依赖可跑。
* 输出必须**确定性**：不含时间戳，上游没变就不产生 diff。
* subscription.json 里只写 {name, plugins}，不塞自定义字段，避免客户端解析出错；
  同步元数据放 upstream.meta.json / sync-status.json。

用法
----
  python3 scripts/build-subscription.py            # 生成 subscription.json
  python3 scripts/build-subscription.py --check    # 只校验不写文件（有问题退出码 1）
  python3 scripts/build-subscription.py --root . --base-url https://example.com
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys

DEFAULT_NAME = "i短剧插件订阅源（feyakit）"
DEFAULT_BASE_URL = "https://feyakit.github.io/idj-plugins"
KNOWN_TYPES = {"video", "comic", "shortdrama", "music"}
REQUIRED_FIELDS = ("id", "name", "version", "type", "manifest")


class Report:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def error(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)

    def emit(self) -> None:
        for w in self.warnings:
            print(f"WARN  {w}", file=sys.stderr)
        for e in self.errors:
            print(f"ERROR {e}", file=sys.stderr)


def load_json(path: str, report: Report, required: bool) -> dict:
    if not os.path.exists(path):
        if required:
            report.error(f"缺少文件 {path}")
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        report.error(f"{path} 读取失败：{exc}")
        return {}
    if not isinstance(data, dict):
        report.error(f"{path} 顶层必须是对象")
        return {}
    return data


def sha256_b64(text: str) -> str:
    import base64

    return "sha256-" + base64.b64encode(
        hashlib.sha256(text.encode("utf-8")).digest()
    ).decode("ascii")


def is_remote(manifest: str) -> bool:
    return manifest.startswith(("http://", "https://"))


def check_bundle(root: str, manifest_path: str, entry: dict, base_url: str, report: Report) -> None:
    """校验仓库内的 .idjplugin：id 一致、integrity 与文件内容一致、update.url 指向本仓。"""
    full = os.path.join(root, manifest_path)
    if not os.path.exists(full):
        report.error(f"{entry['id']}: manifest 指向的文件不存在 {manifest_path}")
        return
    try:
        with open(full, encoding="utf-8") as fh:
            bundle = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        report.error(f"{manifest_path} 不是合法的 .idjplugin JSON：{exc}")
        return
    if not isinstance(bundle, dict) or not isinstance(bundle.get("manifest"), dict):
        report.error(f"{manifest_path} 缺少 manifest 段")
        return
    bm = bundle["manifest"]
    files = bundle.get("files") if isinstance(bundle.get("files"), dict) else {}

    if bm.get("id") != entry["id"]:
        report.error(
            f"{manifest_path}: bundle id={bm.get('id')!r} 与订阅条目 id={entry['id']!r} 不一致"
        )
    if str(bm.get("version")) != str(entry["version"]):
        # 版本不一致 = 清单和包不同步（典型：拉包落后于 upstream.json）。
        # 发布出去 App 会显示新版本号却装到旧代码，且点「检查更新」也看不出问题，所以直接失败。
        report.error(
            f"{manifest_path}: bundle 版本 {bm.get('version')} 与订阅条目版本 {entry['version']} 不一致"
            "（清单与插件包不同步，拒绝生成）"
        )

    integrity = (bm.get("integrity") or {}).get("files") or {}
    for fname, code in integrity.items():
        src = files.get(fname)
        if not isinstance(src, str):
            report.error(f"{manifest_path}: integrity 声明了 {fname} 但 files 里没有")
            continue
        if sha256_b64(src) != code:
            report.error(f"{manifest_path}: {fname} 的 sha256 与 integrity 不符（改过代码就要重算）")

    update_url = ((bm.get("update") or {}).get("url")) or ""
    expected = f"{base_url.rstrip('/')}/{manifest_path}"
    mirrored = manifest_path.startswith("packages/")
    if mirrored:
        # packages/ 是官方镜像，保留上游 update.url 是有意的：官方插件照旧从上游更新
        return
    if update_url != expected:
        report.warn(
            f"{manifest_path}: update.url={update_url or '(空)'} 不等于本仓地址 {expected}；"
            "用 App 内「检查更新」时可能被拉回上游/旧版本"
        )


def merge(upstream: dict, extra: dict, report: Report) -> tuple[list[dict], dict]:
    stats = {"upstream": 0, "added": 0, "overridden": 0, "removed": 0}
    ordered: dict[str, dict] = {}

    for entry in upstream.get("plugins") or []:
        if not isinstance(entry, dict) or not entry.get("id"):
            report.error("upstream.json 里存在缺少 id 的条目")
            continue
        ordered[str(entry["id"])] = dict(entry)
        stats["upstream"] += 1

    remove = extra.get("remove") or []
    if not isinstance(remove, list):
        report.error("extra.json 的 remove 必须是 id 数组")
        remove = []
    remove_set = {str(x) for x in remove}

    extra_entries = extra.get("plugins") or []
    if not isinstance(extra_entries, list):
        report.error("extra.json 的 plugins 必须是数组")
        extra_entries = []

    upstream_ids = set(ordered)
    for entry in extra_entries:
        if not isinstance(entry, dict) or not entry.get("id"):
            report.error("extra.json 里存在缺少 id 的条目")
            continue
        pid = str(entry["id"])
        if pid in ordered:
            # 字段级覆盖：extra 里写了哪个字段就覆盖哪个，没写的沿用官方值
            merged = dict(ordered[pid])
            merged.update({k: v for k, v in entry.items() if k != "id"})
            ordered[pid] = merged
            stats["overridden"] += 1
        else:
            ordered[pid] = dict(entry)
            stats["added"] += 1
            if pid in remove_set:
                report.warn(f"extra.json 里 id={pid} 同时出现在 plugins 与 remove，按 remove 处理")

    for pid in remove_set:
        if pid in ordered:
            del ordered[pid]
            stats["removed"] += 1
            continue
        if pid not in upstream_ids:
            report.warn(f"remove 列表里的 {pid} 既不在官方列表也不在 extra 里，忽略")

    return list(ordered.values()), stats


def validate(entries: list[dict], root: str, base_url: str, report: Report) -> None:
    seen: set[str] = set()
    for entry in entries:
        pid = str(entry.get("id", ""))
        if pid in seen:
            report.error(f"id 重复：{pid}")
        seen.add(pid)
        for field in REQUIRED_FIELDS:
            if not entry.get(field):
                report.error(f"{pid or '(无 id)'}: 缺少字段 {field}")
        manifest = str(entry.get("manifest") or "")
        if not manifest:
            continue
        if is_remote(manifest):
            report.warn(f"{pid}: manifest 是外部 URL（{manifest}），不随本仓同步")
            continue
        if entry.get("type") and str(entry["type"]) not in KNOWN_TYPES:
            report.warn(f"{pid}: 未知 type={entry['type']}")
        check_bundle(root, manifest, entry, base_url, report)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="合并 upstream.json + extra.json -> subscription.json")
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ap.add_argument("--base-url", default=DEFAULT_BASE_URL, help="本仓 Pages 根地址")
    ap.add_argument("--name", default="", help="订阅名（默认取 extra.json 的 name，否则内置名）")
    ap.add_argument("--check", action="store_true", help="只校验，不写 subscription.json")
    args = ap.parse_args(argv)

    root = os.path.abspath(args.root)
    report = Report()

    upstream = load_json(os.path.join(root, "upstream.json"), report, required=True)
    extra = load_json(os.path.join(root, "extra.json"), report, required=False)

    if not upstream.get("plugins"):
        report.error("upstream.json 没有 plugins（先跑 scripts/sync-upstream.py）")

    entries, stats = merge(upstream, extra, report)
    validate(entries, root, args.base_url, report)

    name = args.name or str(extra.get("name") or "") or DEFAULT_NAME
    subscription = {"name": name, "plugins": entries}

    # cms（采集站）条目：官方没有就留空，不输出该键以保持与上游一致的形状
    cms: list[dict] = []
    seen_api: set[str] = set()
    for src, label in ((upstream, "upstream.json"), (extra, "extra.json")):
        items = src.get("cms") or []
        if not isinstance(items, list):
            report.error(f"{label} 的 cms 必须是数组")
            continue
        for c in items:
            if not isinstance(c, dict) or not c.get("api"):
                report.error(f"{label} 的 cms 条目缺少 api")
                continue
            api = str(c["api"])
            if api in seen_api:
                continue
            seen_api.add(api)
            cms.append(dict(c))
    if cms:
        subscription["cms"] = cms

    text = json.dumps(subscription, ensure_ascii=False, indent=2) + "\n"

    report.emit()
    print(
        f"官方 {stats['upstream']} 条 / 新增 {stats['added']} / 覆盖 {stats['overridden']} "
        f"/ 移除 {stats['removed']} => 共 {len(entries)} 条，name={name}"
    )

    if report.errors:
        print(f"校验未通过（{len(report.errors)} 个错误），未写入 subscription.json", file=sys.stderr)
        return 1

    out = os.path.join(root, "subscription.json")
    if args.check:
        old = ""
        if os.path.exists(out):
            with open(out, encoding="utf-8") as fh:
                old = fh.read()
        print("check only：" + ("内容一致" if old == text else "subscription.json 需要重新生成"))
        return 0

    if os.path.exists(out):
        with open(out, encoding="utf-8") as fh:
            if fh.read() == text:
                print("subscription.json 无变化")
                return 0
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(text)
    print(f"已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
