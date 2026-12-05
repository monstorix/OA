#!/usr/bin/env python3
"""WangEditor-Next 本地 vendor 维护：检查 / 更新 / 校验。

编辑页只加载 ``static/vendor/wangeditor/`` 下的本地文件，不依赖任何 CDN。
上游发布新版本后，用本脚本拉取 npm 官方 tarball，校验完整性，原子替换文件，
并把版本、来源和 sha256 记录到 ``VENDOR.json``。

用法::

    python3 tools/vendor_wangeditor.py check
    python3 tools/vendor_wangeditor.py update                 # 升到 latest
    python3 tools/vendor_wangeditor.py update --to 6.7.1
    python3 tools/vendor_wangeditor.py update --to 6.4.1      # 回滚到旧版
    python3 tools/vendor_wangeditor.py update --dry-run       # 只看计划
    python3 tools/vendor_wangeditor.py verify

退出码：0 正常；1 有更新 / 本地文件与清单不一致；2 网络或参数错误。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import re
import sys
import tarfile
import urllib.error
import urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENDOR_DIR = os.path.join(ROOT, "static", "vendor", "wangeditor")
MANIFEST = os.path.join(VENDOR_DIR, "VENDOR.json")
TEMPLATES = os.path.join(ROOT, "templates")

PACKAGE = "@wangeditor-next/editor"
REGISTRY = "https://registry.npmjs.org"
SOURCE = "https://github.com/wangeditor-next/wangEditor-next"
# 本地文件名 -> npm 包内路径
FILES = {
    "index.js": "dist/index.js",
    "style.css": "dist/css/style.css",
    "LICENSE": "LICENSE",
}
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")
CDN_RE = re.compile(
    r"https?://(?:cdn\.jsdelivr\.net/npm|unpkg\.com)/(?:@wangeditor-next/editor|wangeditor)[^\s\"'<>]*",
    re.I,
)


def _fail(message: str) -> int:
    print("✗ " + message, file=sys.stderr)
    return 2


def _load_json(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _read_manifest() -> dict:
    if not os.path.exists(MANIFEST):
        return {}
    return _load_json(MANIFEST)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _http_get(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "oa-vendor-wangeditor/1.0",
            "Accept": "application/json, application/octet-stream, */*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _registry_meta() -> dict:
    return json.loads(_http_get(REGISTRY + "/" + PACKAGE.replace("/", "%2F")).decode("utf-8"))


def _version_meta(meta: dict, version: str) -> dict:
    versions = meta.get("versions") or {}
    if version not in versions:
        raise KeyError(version)
    return versions[version]


def _check_integrity(blob: bytes, integrity: str) -> None:
    """按 npm dist.integrity（sha512-base64）校验 tarball。"""
    if not integrity:
        return
    for token in integrity.split():
        if not token.startswith("sha512-"):
            continue
        expected = token[len("sha512-"):]
        actual = base64.b64encode(hashlib.sha512(blob).digest()).decode("ascii")
        if actual != expected:
            raise ValueError("tarball sha512 与 npm 提供的 integrity 不一致")
        return
    raise ValueError("npm 元数据中没有可用的 sha512 integrity")


def _extract_files(blob: bytes, version: str, vm: dict) -> dict[str, bytes]:
    meta = vm.get("dist") or {}
    _check_integrity(blob, meta.get("integrity", ""))
    out: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tf:
        for local_name, remote_name in FILES.items():
            member_name = "package/" + remote_name
            try:
                member = tf.getmember(member_name)
            except KeyError as exc:
                raise ValueError("tarball 缺少 %s" % member_name) from exc
            fh = tf.extractfile(member)
            if fh is None:
                raise ValueError("无法读取 %s" % member_name)
            out[local_name] = fh.read()

    # 轻量内容校验：防止下错包或发布产物结构变化
    js = out["index.js"].decode("utf-8", "replace")
    if "createEditor" not in js or "createToolbar" not in js or "wangEditor" not in js:
        raise ValueError("index.js 未包含 wangEditor 的 createEditor/createToolbar 导出")
    css = out["style.css"].decode("utf-8", "replace")
    if "--w-e-textarea-bg-color" not in css:
        raise ValueError("style.css 不像 WangEditor 样式表")
    if not out["LICENSE"].strip():
        raise ValueError("LICENSE 为空")
    return out


def _atomic_write(path: str, data: bytes) -> None:
    tmp = path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def _write_vendor(files: dict[str, bytes], version: str, vm: dict) -> dict:
    manifest = {
        "package": PACKAGE,
        "version": version,
        "registry": REGISTRY,
        "source": SOURCE,
        "license": (vm.get("license") or "MIT"),
        "updated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "files": {
            name: {
                "source": FILES[name],
                "sha256": _sha256_bytes(data),
                "bytes": len(data),
            }
            for name, data in files.items()
        },
    }

    os.makedirs(VENDOR_DIR, exist_ok=True)
    backup: dict[str, bytes | None] = {}
    for name in files:
        path = os.path.join(VENDOR_DIR, name)
        if os.path.exists(path):
            with open(path, "rb") as fh:
                backup[name] = fh.read()
        else:
            backup[name] = None
    try:
        for name, data in files.items():
            _atomic_write(os.path.join(VENDOR_DIR, name), data)
        _atomic_write(
            MANIFEST,
            (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8"),
        )
    except Exception:
        # 任意一步失败都把目录恢复到更新前，避免半套文件
        for name, old in backup.items():
            path = os.path.join(VENDOR_DIR, name)
            if old is None:
                if os.path.exists(path):
                    os.remove(path)
            else:
                _atomic_write(path, old)
        raise
    return manifest


def _verify_local() -> list[str]:
    problems: list[str] = []
    manifest = _read_manifest()
    if not manifest:
        return ["缺少 %s（先执行 update）" % os.path.relpath(MANIFEST, ROOT)]
    if manifest.get("package") != PACKAGE:
        problems.append("清单 package 不是 %s" % PACKAGE)
    recorded = manifest.get("files") or {}
    for name in FILES:
        path = os.path.join(VENDOR_DIR, name)
        if not os.path.exists(path):
            problems.append("缺少文件 %s" % name)
            continue
        info = recorded.get(name) or {}
        actual = _sha256_file(path)
        if info.get("sha256") and info["sha256"] != actual:
            problems.append("%s sha256 不一致（清单 %s… / 实际 %s…）" % (
                name, info["sha256"][:12], actual[:12]))
        if info.get("bytes") and info["bytes"] != os.path.getsize(path):
            problems.append("%s 大小不一致（清单 %s / 实际 %s）" % (
                name, info["bytes"], os.path.getsize(path)))
    return problems


def _find_cdn_refs() -> list[str]:
    hits: list[str] = []
    for base, _dirs, names in os.walk(TEMPLATES):
        for name in names:
            if not name.endswith(".html"):
                continue
            path = os.path.join(base, name)
            with open(path, encoding="utf-8", errors="replace") as fh:
                for lineno, line in enumerate(fh, 1):
                    if CDN_RE.search(line):
                        hits.append("%s:%d" % (os.path.relpath(path, ROOT), lineno))
    return hits


def cmd_check(_args: argparse.Namespace) -> int:
    manifest = _read_manifest()
    current = manifest.get("version")
    print("本地版本：%s" % (current or "未知（缺少 VENDOR.json）"))
    try:
        meta = _registry_meta()
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        return _fail("读取 npm registry 失败：%s" % exc)
    latest = (meta.get("dist-tags") or {}).get("latest")
    if not latest:
        return _fail("npm registry 没有 latest 标签")
    print("上游最新：%s" % latest)
    print("发布页：%s/releases" % SOURCE)

    problems = _verify_local()
    for problem in problems:
        print("! " + problem, file=sys.stderr)
    if current == latest and not problems:
        print("✓ 已是最新且本地校验通过")
        return 0
    if current != latest:
        print("→ 可更新：python3 tools/vendor_wangeditor.py update --to %s" % latest)
    return 1


def cmd_update(args: argparse.Namespace) -> int:
    try:
        meta = _registry_meta()
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        return _fail("读取 npm registry 失败：%s" % exc)

    latest = (meta.get("dist-tags") or {}).get("latest")
    target = args.to or latest
    if not target or not SEMVER_RE.match(target):
        return _fail("版本号不合法：%r" % target)

    current = (_read_manifest().get("version") or "未知")
    if target == current and not args.force:
        print("✓ 已是 %s，无需更新（--force 可强制重写）" % target)
        return 0

    try:
        vm = _version_meta(meta, target)
    except KeyError:
        return _fail("npm 上没有 %s@%s" % (PACKAGE, target))

    tarball = (vm.get("dist") or {}).get("tarball")
    if not tarball:
        return _fail("npm 元数据缺少 tarball 地址")
    print("准备 %s → %s" % (current, target))
    print("来源：%s" % tarball)
    try:
        blob = _http_get(tarball)
        files = _extract_files(blob, target, vm)
    except (urllib.error.URLError, TimeoutError, ValueError, tarfile.TarError) as exc:
        return _fail("下载或解包失败：%s" % exc)

    for name, data in files.items():
        print("  %-10s %8d bytes  sha256 %s…" % (name, len(data), _sha256_bytes(data)[:12]))
    if args.dry_run:
        print("（dry-run）未写入任何文件")
        return 0

    try:
        manifest = _write_vendor(files, target, vm)
    except OSError as exc:
        return _fail("写入失败，已回滚：%s" % exc)
    print("✓ 已更新到 %s，清单写入 %s" % (manifest["version"], os.path.relpath(MANIFEST, ROOT)))
    print("  下一步：python3 tools/vendor_wangeditor.py verify && python3 -m pytest tests/test_vendor_wangeditor.py -q")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    problems = _verify_local()
    cdn = _find_cdn_refs()
    for hit in cdn:
        problems.append("模板仍引用外部 CDN：%s" % hit)
    if problems:
        for problem in problems:
            print("✗ " + problem, file=sys.stderr)
        return 1
    manifest = _read_manifest()
    if not args.quiet:
        print("✓ %s@%s 本地文件与清单一致，模板无外部 CDN 引用" % (
            manifest.get("package"), manifest.get("version")))
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="WangEditor-Next 本地 vendor 维护")
    sub = parser.add_subparsers(dest="cmd")

    p_check = sub.add_parser("check", help="对比 npm latest 并校验本地文件")
    p_check.set_defaults(func=cmd_check)

    p_update = sub.add_parser("update", help="下载并替换本地 vendor")
    p_update.add_argument("--to", help="目标版本（默认 npm latest；填旧版本即回滚）")
    p_update.add_argument("--dry-run", action="store_true", help="只下载校验，不写文件")
    p_update.add_argument("--force", action="store_true", help="同版本也强制重写")
    p_update.set_defaults(func=cmd_update)

    p_verify = sub.add_parser("verify", help="只校验本地文件与清单")
    p_verify.add_argument("--quiet", action="store_true", help="成功时不输出")
    p_verify.set_defaults(func=cmd_verify)

    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
