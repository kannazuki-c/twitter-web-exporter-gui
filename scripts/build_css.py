"""预编译 Tailwind：扫描模板和 JS 里用到的类名，生成 src/web/res/css/tailwind.css。

修改模板或 JS 里的 Tailwind 类名后运行一次，并把生成的文件一起提交。需要 Node.js（npx 会下载固定版本）。
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TAILWIND_VERSION = '3.4.17'


def main() -> int:
    npx = 'npx.cmd' if os.name == 'nt' else 'npx'
    return subprocess.call([
        npx, '--yes', f'tailwindcss@{TAILWIND_VERSION}',
        '-c', 'tailwind.config.js',
        '-i', 'src/web/tailwind.input.css',
        '-o', 'src/web/res/css/tailwind.css',
        '--minify',
    ], cwd=ROOT)


if __name__ == '__main__':
    sys.exit(main())
