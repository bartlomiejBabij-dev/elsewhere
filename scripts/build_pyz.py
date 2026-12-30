#!/usr/bin/env python3
"""Pack elsewhere into one file that runs wherever Python does: dist/elsewhere.pyz

The time, the order of files on disk and the umask leave no trace in the result.
A tool that finds such things in other projects has to lead by example.
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "src" / "elsewhere"


def build(target: Path) -> None:
    sources = {f"elsewhere/{path.name}": path for path in PACKAGE.glob("*.py")}
    sources["__main__.py"] = PACKAGE / "__main__.py"
    sources["LICENSE"] = ROOT / "LICENSE"
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "wb") as stream:
        stream.write(b"#!/usr/bin/env python3\n")
        with zipfile.ZipFile(stream, "w") as archive:
            for name, path in sorted(sources.items()):
                entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                entry.compress_type = zipfile.ZIP_DEFLATED
                entry.external_attr = 0o644 << 16
                archive.writestr(entry, path.read_bytes())
    target.chmod(0o755)


if __name__ == "__main__":
    destination = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist" / "elsewhere.pyz"
    build(destination)
    print(f"{destination} ({destination.stat().st_size // 1024} KB)")
