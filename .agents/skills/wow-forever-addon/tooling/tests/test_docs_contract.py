import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from forever_tools import docs_contract


class PublishedTest(unittest.TestCase):
    def test_constructor_members_are_published_except_the_value_fields(self):
        source = (
            "local API = { version = 1, minor = 2, Farm = Farm, Rank = function() end,\n  Nested = { Inner = 1 } }\n"
        )
        self.assertEqual(docs_contract.published(source), ["Farm", "Nested", "Rank"])

    def test_statements_and_constructor_members_combine(self):
        source = "local API = { version = 1, Farm = Farm }\nfunction API.Rank() end\nAPI.Pick = ns.Pick\n"
        self.assertEqual(docs_contract.published(source), ["Farm", "Pick", "Rank"])

    def test_other_tables_and_call_arguments_are_not_the_api(self):
        source = "local Other = { Thing = 1 }\nlocal API = { version = 1, Farm = Build({ Hidden = 1 }) }\n"
        self.assertEqual(docs_contract.published(source), ["Farm"])


class CheckTest(unittest.TestCase):
    def run_check(self, api: str, docs: str) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Core").mkdir()
            (root / "docs").mkdir()
            (root / "Core/API.lua").write_text(api)
            (root / "docs/api.md").write_text(docs)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                status = docs_contract.check(root, root / "Core/API.lua")
            return status, out.getvalue()

    def test_an_undocumented_constructor_member_fails(self):
        status, out = self.run_check("local API = { version = 1, Foo = Foo }\n", "# API\n")
        self.assertEqual(status, 1)
        self.assertIn("does not mention Foo(", out)

    def test_a_documented_constructor_member_passes(self):
        status, _ = self.run_check("local API = { version = 1, Foo = Foo }\n", "Foo(unit)\n")
        self.assertEqual(status, 0)

    def test_an_api_table_publishing_nothing_fails(self):
        status, out = self.run_check("local API = { version = 1 }\n", "# API\n")
        self.assertEqual(status, 1)
        self.assertIn("publishes no names", out)


if __name__ == "__main__":
    unittest.main()
