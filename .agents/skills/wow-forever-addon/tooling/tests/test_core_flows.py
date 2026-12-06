"""WFA-41: AGENTS.md's `## Core flows` names each flow with an existing forever_sim scenario."""

import tempfile
import unittest
from pathlib import Path

from forever_tools import core_flows

GOOD = """# AGENTS.md

## Core flows

The flows players rely on.

- One click selects a recipe in the Professions window: `tests/sim/select_scenario.lua`
- A long flow that wraps onto a second line
  and still ends in its path: `tests/sim/wrap_scenario.lua`

## Standards
"""


def addon(agents, scenarios=("select", "wrap")):
    root = Path(tempfile.mkdtemp())
    (root / "tests/sim").mkdir(parents=True)
    for name in scenarios:
        (root / f"tests/sim/{name}_scenario.lua").write_text("", encoding="utf-8")
    if agents is not None:
        (root / "AGENTS.md").write_text(agents, encoding="utf-8")
    return root


class CoreFlowsTest(unittest.TestCase):
    def test_a_section_with_existing_scenarios_passes(self):
        self.assertEqual(core_flows.check(addon(GOOD)), [])
        self.assertEqual(core_flows.run(addon(GOOD)), 0)

    def test_no_agents_file_fails(self):
        self.assertEqual(len(core_flows.check(addon(None))), 1)

    def test_a_missing_section_fails(self):
        self.assertIn("no `## Core flows`", core_flows.check(addon("# AGENTS.md\n\n## Standards\n"))[0])

    def test_an_empty_section_fails(self):
        problems = core_flows.check(addon("## Core flows\n\nNothing yet.\n\n## Standards\n"))
        self.assertIn("lists no flow", problems[0])

    def test_a_missing_file_fails(self):
        problems = core_flows.check(addon(GOOD, scenarios=("select",)))
        self.assertEqual(len(problems), 1)
        self.assertIn("tests/sim/wrap_scenario.lua does not exist", problems[0])

    def test_a_path_outside_the_scenarios_fails(self):
        for path in ("tests/foo_spec.lua", "tests/sim/x_spec.lua", "tests/sim/sub/x_scenario.lua", "../x_scenario.lua"):
            problems = core_flows.check(addon(f"## Core flows\n\n- A flow: `{path}`\n"))
            self.assertIn("is not a tests/sim/*_scenario.lua path", problems[0], path)

    def test_a_bullet_needs_exactly_one_path(self):
        self.assertEqual(len(core_flows.check(addon("## Core flows\n\n- A flow with no path\n"))), 1)
        two = "## Core flows\n\n- Flow: `tests/sim/select_scenario.lua` `tests/sim/wrap_scenario.lua`\n"
        self.assertIn("exactly one", core_flows.check(addon(two))[0])

    def test_the_section_ends_at_the_next_heading(self):
        text = GOOD + "\n- Not a flow: `tests/sim/nope_scenario.lua`\n"
        self.assertEqual(core_flows.check(addon(text)), [])


if __name__ == "__main__":
    unittest.main()
