"""用 Python 生成 UTF-8 文件名的发布 zip（Compress-Archive 不写 UTF-8 标志）。"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: make_zip.py <src_dir> <out.zip>")
        return 2
    src = Path(sys.argv[1]).resolve()
    dst = Path(sys.argv[2]).resolve()
    if not src.is_dir():
        print(f"not a directory: {src}")
        return 1
    dst.unlink(missing_ok=True)
    with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in sorted(src.rglob("*")):
            if not path.is_file():
                continue
            arcname = (Path(src.name) / path.relative_to(src)).as_posix()
            zf.write(path, arcname)
    print(f"{dst} ({dst.stat().st_size / 1024 / 1024:.0f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
