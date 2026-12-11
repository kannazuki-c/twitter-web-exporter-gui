"""
将 Web 前端依赖从 CDN vendoring 到本地静态资源目录。

目的：
- 避免弱网 / iOS Safari 多标签预览时外链加载失败导致页面异常
- 不引入打包链路、不需要预编译 Tailwind

用法（Windows / PowerShell）：
  .venv\\Scripts\\python.exe scripts\\vendor_frontend_libs.py
"""

from __future__ import annotations

import hashlib
import os
import sys
import urllib.request


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _download(url: str) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            # 有些 CDN 对 UA 比较敏感
            "User-Agent": "twegui-vendor-script/1.0",
            "Accept": "*/*",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def _write_file(path: str, data: bytes) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def main() -> int:
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    vendor_dir = os.path.join(repo_root, "src", "web", "res", "vendor")

    targets: list[tuple[str, str]] = [
        # Alpine.js（固定到一个明确版本，避免 3.x.x 漂移）
        ("alpinejs-3.14.8.cdn.min.js", "https://unpkg.com/alpinejs@3.14.8/dist/cdn.min.js"),
        # PhotoSwipe
        ("photoswipe-5.4.4.css", "https://unpkg.com/photoswipe@5.4.4/dist/photoswipe.css"),
        ("photoswipe-lightbox-5.4.4.esm.js", "https://unpkg.com/photoswipe@5.4.4/dist/photoswipe-lightbox.esm.js"),
        ("photoswipe-5.4.4.esm.js", "https://unpkg.com/photoswipe@5.4.4/dist/photoswipe.esm.js"),
    ]

    print(f"输出目录：{vendor_dir}")

    failed: list[str] = []
    for name, url in targets:
        out_path = os.path.join(vendor_dir, name)
        try:
            data = _download(url)
            _write_file(out_path, data)
            print(f"已写入：{name}  bytes={len(data)}  sha256={_sha256(data)[:12]}  来源={url}")
        except Exception as e:
            failed.append(f"{name} <- {url}  错误：{e}")

    if failed:
        print("\n以下文件下载失败：", file=sys.stderr)
        for item in failed:
            print(f"- {item}", file=sys.stderr)
        print("\n请检查网络后重试。", file=sys.stderr)
        return 1

    print("\n全部完成。接下来请确保 `src/web/index.html` 已改为引用 /res/vendor/ 下的文件。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

