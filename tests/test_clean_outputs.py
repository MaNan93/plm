"""Cleaning generated outputs must retain project inputs and handwritten docs."""

import importlib.util
from pathlib import Path
import tempfile
import unittest


SPEC = importlib.util.spec_from_file_location(
    "plm_clean_outputs", Path(__file__).resolve().parents[1] / "scripts/clean_outputs.py"
)
cleaner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(cleaner)


class CleanOutputsTests(unittest.TestCase):
    def test_clean_removes_outputs_and_keeps_project_material(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            retained = ("config/controllers.csv", "docs/design.md", "docs/clock_tree.png",
                        "docs/clock_notes.svg", "verification/sim.log")
            generated = ("rtl/src/top.sv", "tb/makefile", "sdc/pipe_lane_mapper.sdc",
                         "flist.f", ".plm/docs-manifest.json", "filelists/flist.f",
                         "docs/clock_tree.svg", "docs/rx_clk_tree.svg", "docs/clock_mode0.svg",
                         "docs/clock_mode12.svg", "docs/rst_mux.svg")
            for name in retained + generated:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(name, encoding="utf-8")
            for _ in range(2):
                cleaner.clean_outputs(root)
                for name in generated:
                    self.assertFalse((root / name).exists(), name)
                for name in retained:
                    self.assertEqual((root / name).read_text(encoding="utf-8"), name)

    def test_empty_generated_docs_directory_is_removed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "docs").mkdir()
            (root / "docs/clock_tree.svg").write_text("<svg/>", encoding="utf-8")
            cleaner.clean_outputs(root)
            self.assertFalse((root / "docs").exists())
