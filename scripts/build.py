"""打包：先跑测试，全部通过后才用 PyInstaller 构建。

    .venv\\Scripts\\python.exe scripts\\build.py [--distpath 目录]
"""
import argparse
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--distpath', default=os.path.join(ROOT, 'dist'))
    args = parser.parse_args()

    result = subprocess.call([sys.executable, '-m', 'pytest'], cwd=ROOT)
    if result != 0:
        print('测试未通过，已取消打包', file=sys.stderr)
        return result

    return subprocess.call([
        sys.executable, '-m', 'PyInstaller', 'twegui.spec', '--noconfirm', '--distpath', args.distpath
    ], cwd=ROOT)


if __name__ == '__main__':
    sys.exit(main())
