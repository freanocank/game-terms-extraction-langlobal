"""Offline tests with synthetic workbooks only."""
import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd
import build_run_diff_dashboard as dashboard
import rerun_real_project as rerun


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.old, self.new = self.root / "old.xlsx", self.root / "new.xlsx"
        for path, terms, translations in [(self.old, ["A", "B"], ["one", "two"]),
                                          (self.new, ["A", "C"], ["first", "three"])]:
            pd.DataFrame(dict(term=terms, translation=translations,
                              ref_sim=[0.5, None])).to_excel(path, index=False)
        self.out = self.root / "index.html"

    def build(self, *extra):
        args = ["dashboard", "--old-results", str(self.old), "--new-results", str(self.new),
                "--out", str(self.out), *extra]
        with patch("sys.argv", args):
            dashboard.main()
        page = self.out.read_text(encoding="utf-8")
        return json.JSONDecoder().raw_decode(page.split("const DATA = ", 1)[1])[0]

    def test_default_omits_workbooks(self):
        data = self.build("--source", str(self.old))
        self.assertEqual(data["files"], [])
        self.assertNotIn(base64.b64encode(self.old.read_bytes()).decode(), self.out.read_text())
        self.assertEqual(data["kpi"]["term_changed"], 1)
        self.assertEqual(data["tabs"]["added"][0]["term"], "C")
        self.assertEqual(data["tabs"]["removed"][0]["term"], "B")

    def test_only_explicit_attachments(self):
        (self.root / "other.xlsx").write_bytes(b"not a template")
        files = self.build("--embed-files")["files"]
        self.assertEqual([f["name"] for f in files], ["old.xlsx", "new.xlsx"])

    def test_local_config(self):
        (self.root / "profiles").mkdir()
        (self.root / "profiles/demo.yaml").touch()
        spec = self.root / "config.json"
        with patch.object(rerun, "ROOT", self.root):
            spec.write_text(json.dumps(dict(profile="demo", source="old.xlsx", src_col=0)))
            args = rerun.build_argv(spec, "trial")
            self.assertIn(str(self.old.resolve()), args)
            self.assertIn(str(self.root / "output/_checkpoints/trial"), args)
            spec.write_text(json.dumps(dict(profile="demo", source="old.xlsx", api_key="x")))
            with self.assertRaises(ValueError):
                rerun.build_argv(spec, "trial")


if __name__ == "__main__":
    unittest.main()
