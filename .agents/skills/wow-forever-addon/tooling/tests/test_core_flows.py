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
- A third flow, with a blank line before the prose: `tests/sim/third_scenario.lua`

A paragraph after the list is not part of it.

## Standards
"""


def flows_of(first):
    """A three-flow section whose first bullet is `first`; the other two are sound."""
    rest = "- B: `tests/sim/wrap_scenario.lua`\n- C: `tests/sim/third_scenario.lua`\n"
    return f"## Core flows\n\n- {first}\n{rest}"


def addon(agents, scenarios=("select", "wrap", "third")):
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
        self.assertIn("lists 0 flows", problems[0])

    def test_three_to_eight_flows(self):
        def flows(count):
            lines = [f"- Flow {n}: `tests/sim/f{n}_scenario.lua`" for n in range(count)]
            return addon("## Core flows\n\n" + "\n".join(lines) + "\n", scenarios=[f"f{n}" for n in range(count)])

        self.assertIn("lists 2 flows", core_flows.check(flows(2))[0])
        self.assertEqual(core_flows.check(flows(3)), [])
        self.assertEqual(core_flows.check(flows(8)), [])
        self.assertIn("lists 9 flows", core_flows.check(flows(9))[0])

    def test_a_missing_file_fails(self):
        problems = core_flows.check(addon(GOOD, scenarios=("select", "third")))
        self.assertEqual(len(problems), 1)
        self.assertIn("tests/sim/wrap_scenario.lua does not exist", problems[0])

    def test_a_path_outside_the_scenarios_fails(self):
        for path in ("tests/foo_spec.lua", "tests/sim/x_spec.lua", "tests/sim/sub/x_scenario.lua", "../x_scenario.lua"):
            problems = core_flows.check(addon(flows_of(f"A flow: `{path}`")))
            self.assertIn("is not a tests/sim/*_scenario.lua path", problems[0], path)

    def test_a_bullet_ends_in_exactly_one_path(self):
        for bullet in (
            "A flow with no path",
            "Flow: `tests/sim/select_scenario.lua` `tests/sim/wrap_scenario.lua`",
            "Flow: `tests/sim/select_scenario.lua` and more text",
        ):
            problems = core_flows.check(addon(flows_of(bullet)))
            self.assertEqual(len(problems), 1, bullet)
            self.assertIn("exactly one backticked", problems[0])

    def test_inline_code_before_the_path_is_part_of_the_flow(self):
        bullet = "Type `/fg` and the `Journal` tab opens: `tests/sim/select_scenario.lua`"
        self.assertEqual(core_flows.check(addon(flows_of(bullet))), [])

    def test_a_symlink_out_of_the_addon_fails(self):
        root = addon(GOOD)
        outside = Path(tempfile.mkdtemp()) / "x_scenario.lua"
        outside.write_text("", encoding="utf-8")
        (root / "tests/sim/select_scenario.lua").unlink()
        (root / "tests/sim/select_scenario.lua").symlink_to(outside)
        self.assertIn("resolves outside the addon", core_flows.check(root)[0])

    def test_an_explicit_addon_folder_holds_the_scenarios(self):
        root = addon(GOOD, scenarios=())
        nested = root / "addon/Thing"
        (nested / "tests/sim").mkdir(parents=True)
        for name in ("select", "wrap", "third"):
            (nested / f"tests/sim/{name}_scenario.lua").write_text("", encoding="utf-8")
        self.assertEqual(core_flows.check(root, nested), [])
        self.assertEqual(len(core_flows.check(root)), 3)

    def test_the_section_ends_at_the_next_heading(self):
        text = GOOD + "\n- Not a flow: `tests/sim/nope_scenario.lua`\n"
        self.assertEqual(core_flows.check(addon(text)), [])


if __name__ == "__main__":
    unittest.main()
