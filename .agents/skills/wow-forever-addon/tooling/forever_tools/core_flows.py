"""The core-flows check (WFA-41): an addon's AGENTS.md names the flows players rely on, each with its scenario.

`## Core flows` holds one bullet per flow; each bullet ends in one backticked path to an existing
`tests/sim/<name>_scenario.lua`, the forever_sim scenario that walks the flow through the player's normal entry
point. The check fails when the section is missing or empty, or a bullet names no path, more than one, a path
outside `tests/sim/*_scenario.lua`, or a file that does not exist.

    python3 -m tools.forever_tools.core_flows
"""

import argparse
import re
from pathlib import Path

SECTION = "## Core flows"
SCENARIO = re.compile(r"tests/sim/[A-Za-z0-9_.-]+_scenario\.lua")
BACKTICKED = re.compile(r"`([^`]*)`")


def bullets(text: str) -> list[str] | None:
    """The section's bullets, each with its wrapped lines joined; None when the section is missing."""
    lines = text.splitlines()
    try:
        start = lines.index(SECTION) + 1
    except ValueError:
        return None
    found: list[str] = []
    for line in lines[start:]:
        if line.startswith("## "):
            break
        if line.startswith("- "):
            found.append(line[2:].strip())
        elif found and line.strip():
            found[-1] += " " + line.strip()
        elif found and not line.strip():
            found.append("")
    return [bullet for bullet in found if bullet]


def check(root: Path) -> list[str]:
    path = root / "AGENTS.md"
    if not path.is_file():
        return ["AGENTS.md: missing, so there is no `## Core flows` section (WFA-41)"]
    flows = bullets(path.read_text(encoding="utf-8"))
    if flows is None:
        return [f"AGENTS.md: no `{SECTION}` section (WFA-41)"]
    if not flows:
        return [f"AGENTS.md: `{SECTION}` lists no flow (WFA-41)"]
    problems = []
    for flow in flows:
        paths = BACKTICKED.findall(flow)
        label = flow[:60]
        if len(paths) != 1:
            problems.append(f"AGENTS.md core flow {label!r}: name exactly one scenario path, found {len(paths)}")
        elif not SCENARIO.fullmatch(paths[0]):
            problems.append(f"AGENTS.md core flow {label!r}: {paths[0]!r} is not a tests/sim/*_scenario.lua path")
        elif not (root / paths[0]).is_file():
            problems.append(f"AGENTS.md core flow {label!r}: {paths[0]} does not exist")
    return problems


def run(root: Path) -> int:
    root = root.resolve()
    problems = check(root)
    for problem in problems:
        print(problem)
    if not problems:
        count = len(bullets((root / "AGENTS.md").read_text(encoding="utf-8")) or [])
        print(f"Core flows check: {count} flow{'s' if count != 1 else ''}, each with its scenario")
    return int(bool(problems))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    return run(parser.parse_args(argv).root)


if __name__ == "__main__":
    raise SystemExit(main())
