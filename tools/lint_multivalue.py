"""Reject implicit select() and multi-return expansion in every Lua file this repository ships, tests included.

Consumers run the same lint over the pinned ForeverCore checkout, so a hit here fails their typecheck.
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / ".agents/skills/wow-forever-addon/tooling"))

from forever_tools import multivalue  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", type=Path, default=[ROOT])
    return multivalue.run(multivalue.lua_files(parser.parse_args().paths))


if __name__ == "__main__":
    sys.exit(main())
