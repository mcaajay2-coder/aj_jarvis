"""Add the Jarvis fast path to a bundled desktop engine. Running it again changes nothing."""

import shutil
import sys
from pathlib import Path

ANCHOR = "    session.use_switch(app_switch_for(sys.platform))\n"
LINES = "    from .jarvis_fast import install as install_jarvis_fast\n    install_jarvis_fast(session)\n"


def patch(package: Path) -> str:
    source = Path(__file__).resolve().parents[1] / "bridge" / "openskydive_bridge" / "jarvis_fast.py"
    main = package / "__main__.py"
    text = main.read_bytes().decode("utf-8")
    unix = text.replace("\r\n", "\n")
    shutil.copyfile(source, package / "jarvis_fast.py")
    if LINES in unix:
        return "already patched"
    if unix.count(ANCHOR) != 1:
        raise SystemExit(f"{main} does not have the expected line. The engine was left as it is.")
    unix = unix.replace(ANCHOR, ANCHOR + LINES)
    compile(unix, str(main), "exec")
    temp = main.with_suffix(".new")
    temp.write_bytes((unix.replace("\n", "\r\n") if "\r\n" in text else unix).encode("utf-8"))
    temp.replace(main)
    return "patched"


if __name__ == "__main__":
    print(patch(Path(sys.argv[1])))
