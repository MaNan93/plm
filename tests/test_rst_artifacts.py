"""Reset-mux SVG schematics must match physical RTL connectivity in every architecture."""

from collections import defaultdict
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from plm.core import exporter
from plm.core.gen_flags import ARCH_PCLK_MODE, GenerationOptions
from plm.core.generator import rst_diagram
from plm.core.generator.schematic import intersects, junctions, on_segment
from plm.core.service import generate
from plm.core.validation import load_generation_plan_from_payload
from plm.core.workspace import save_workspace_content
from test_clock_artifacts import clock_payload, clock_plan
from test_core import valid_payload


class ResetArtifactTests(unittest.TestCase):
    def test_all_architectures_rst_mux_reachability_and_geometry(self):
        for arch in ARCH_PCLK_MODE:
            for dpr in (False, True):
                with self.subTest(arch=arch, dpr=dpr):
                    plan = clock_plan(arch, dpr)
                    nodes, edges = rst_diagram.circuit_graph(plan)
                    parents = defaultdict(list)
                    for source, target, _ in edges:
                        parents[target].append(source)

                    def roots(key):
                        node = nodes[key]
                        if node["kind"] == "SOURCE":
                            return set(node["lines"])
                        return set().union(*(roots(parent) for parent in parents[key]))

                    actual = {
                        pin: roots(key)
                        for key, node in nodes.items()
                        if node["kind"] == "OUTPUT"
                        for pin in node["lines"]
                    }
                    expected = {}
                    for g in plan.groups:
                        rst_srcs = {f"{plan.controllers[c].lname}_rst_n" for c in g.cands}
                        perst_srcs = {f"{plan.controllers[c].lname}_perst_n" for c in g.cands}
                        if dpr:
                            rst_srcs.add("dpr_rst_n")
                            perst_srcs.add("dpr_perst_n")
                        for lane_idx in g.lanes:
                            expected[f"phy_rst_n[{lane_idx}]"] = rst_srcs
                            if arch == "serdes":
                                expected[f"phy_perst_n[{lane_idx}]"] = perst_srcs
                    self.assertEqual(actual, expected)

                    svg = rst_diagram.render_circuit(plan)
                    self.assertEqual(svg, rst_diagram.render_circuit(plan))
                    root = ET.fromstring(svg)
                    ns = {"s": "http://www.w3.org/2000/svg"}
                    metadata = json.loads(root.find("s:metadata", ns).text)
                    self.assertEqual(len(metadata["edges"]), len(edges))
                    graph = metadata["schematic"]
                    segs = [
                        (tuple(a), tuple(b), wire["net"])
                        for wire in graph["wires"]
                        for a, b in zip(wire["points"], wire["points"][1:])
                        if tuple(a) != tuple(b)
                    ]
                    for wire in graph["wires"]:
                        self.assertIn(wire["color"], ("#007B83", "#6B3FA0"))
                        for a, b in zip(wire["points"], wire["points"][1:]):
                            self.assertTrue(a[0] == b[0] or a[1] == b[1])
                            for label in graph["labels"]:
                                self.assertFalse(
                                    intersects(a, b, label["rect"]),
                                    (wire["net"], label["text"]),
                                )
                    for idx, (a, b, net1) in enumerate(segs):
                        for c, d, net2 in segs[idx + 1 :]:
                            if net1 == net2:
                                continue
                            horiz1, horiz2 = (a[1] == b[1]), (c[1] == d[1])
                            if horiz1 == horiz2:
                                if horiz1 and a[1] == c[1]:
                                    self.assertLessEqual(
                                        min(max(a[0], b[0]), max(c[0], d[0])),
                                        max(min(a[0], b[0]), min(c[0], d[0])),
                                    )
                                if not horiz1 and a[0] == c[0]:
                                    self.assertLessEqual(
                                        min(max(a[1], b[1]), max(c[1], d[1])),
                                        max(min(a[1], b[1]), min(c[1], d[1])),
                                    )
                            self.assertFalse(any(on_segment(p, a, b) for p in (c, d)))
                            self.assertFalse(any(on_segment(p, c, d) for p in (a, b)))
                    self.assertEqual(
                        graph["junctions"],
                        json.loads(json.dumps(junctions(graph["wires"]))),
                    )
                    if arch == "original_pipe" and not dpr:
                        # Direct outputs sharing a source stay grouped consecutively at the rail.
                        labels_by_text = {lbl["text"]: lbl for lbl in graph["labels"] if lbl["role"] == "port"}
                        self.assertEqual(labels_by_text["phy_rst_n[1]"]["y"] - labels_by_text["phy_rst_n[0]"]["y"], 28)

    def test_all_direct_topology_renders_without_mux_cells(self):
        payload = valid_payload()
        payload["controllers"] = [dict(ctrl_id="0", ctrl_name="PCIE0", max_width="4")]
        payload["mapping"] = dict(
            lane_count=4,
            rows=[dict(mode="0", **{f"lane{i}": f"0-{i}" for i in range(4)})],
        )
        for arch, pclk in ARCH_PCLK_MODE.items():
            plan = load_generation_plan_from_payload(
                payload,
                GenerationOptions(arch=arch, pclk_mode=pclk, dpr=False, quiet=True),
            )
            nodes, _ = rst_diagram.circuit_graph(plan)
            self.assertEqual(sum(n["kind"] == "MUX" for n in nodes.values()), 0)
            ET.fromstring(rst_diagram.render_circuit(plan))

    @patch("plm.core.verible.find_verible", return_value=None)
    def test_rst_mux_svg_is_managed_repaired_and_rolled_back(self, _formatter):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            save_workspace_content(root, clock_payload())
            options = GenerationOptions(quiet=True)

            def run(**kwargs):
                return generate(root / "config", root / "rtl", options, log=lambda line: None, **kwargs)

            first = run()
            self.assertIn("rst_mux.svg", first.manifests["docs"]["files"])
            rst_svg = root / "docs/rst_mux.svg"
            self.assertTrue(rst_svg.is_file())
            before = rst_svg.read_bytes()

            rst_svg.unlink()
            self.assertTrue(run().generated)
            self.assertEqual(rst_svg.read_bytes(), before)

            rst_svg.write_text("edited", encoding="utf-8")
            self.assertTrue(run().generated)
            self.assertEqual(rst_svg.read_bytes(), before)

            snapshot = {
                p.relative_to(root): p.read_bytes()
                for kind in exporter.INSTALL_DIRS
                for p in (root / kind).rglob("*")
                if p.is_file()
            }
            with patch.object(rst_diagram, "generation_files", side_effect=RuntimeError("rst render failed")):
                with self.assertRaisesRegex(RuntimeError, "rst render failed"):
                    run(force=True)
            self.assertEqual(
                {
                    p.relative_to(root): p.read_bytes()
                    for kind in exporter.INSTALL_DIRS
                    for p in (root / kind).rglob("*")
                    if p.is_file()
                },
                snapshot,
            )


if __name__ == "__main__":
    unittest.main()
