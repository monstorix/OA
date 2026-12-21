"""构建 Chrome / Firefox 两套扩展目录与 Firefox XPI。

根目录 manifest.json 面向 Firefox；manifest.chrome.json 面向 Chrome。
产物在 dist/ 下，已被 .gitignore 忽略。
"""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
COMMON = [
    "panel.html",
    "panel.css",
    "panel.js",
    "adapters/wechat/content.js",
    "adapters/wechat/page-bridge.js",
    "background.js",
    "icon-16.png",
    "icon-32.png",
    "icon-48.png",
    "icon-96.png",
    "icon-128.png",
]


def build(browser: str, manifest_name: str) -> Path:
    out = DIST / browser
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    for name in COMMON:
        source = ROOT / name
        target = out / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    shutil.copyfile(ROOT / manifest_name, out / "manifest.json")
    return out


def build_xpi(source: Path) -> Path:
    target = DIST / "content-bridge-firefox.xpi"
    if target.exists():
        target.unlink()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(source).as_posix())
    return target


def main() -> None:
    firefox = build("firefox", "manifest.json")
    chrome = build("chrome", "manifest.chrome.json")
    xpi = build_xpi(firefox)
    print("firefox:", firefox)
    print("chrome:", chrome)
    print("xpi:", xpi)


if __name__ == "__main__":
    main()
