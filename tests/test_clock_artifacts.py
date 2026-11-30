"""Clock constraints must agree with physical RTL connectivity in every architecture."""

from collections import defaultdict
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from plm.core.clocking import build_clock_model
from plm.core import exporter
from plm.core.gen_flags import ARCH_PCLK_MODE, GenerationOptions
from plm.core.generator import clock_diagram, sdc
from plm.core.service import generate
from plm.core.validation import load_generation_plan_from_payload
from plm.core.workspace import save_workspace_content
from test_core import valid_payload


def clock_payload():
    payload = valid_payload()
    payload['controllers'] = [dict(ctrl_id=str(i), ctrl_name=f'PCIE{i}', max_width=str(w))
                              for i, w in enumerate((8, 2, 4, 2))]
    rows = []
    for mode, owners in enumerate(((0,)*8, (0,)*4+(2,)*4, (0,0,1,1,2,2,3,3))):
        offsets = defaultdict(int)
        row = dict(mode=str(mode))
        for lane, cid in enumerate(owners):
            row[f'lane{lane}'] = f'{cid}-{offsets[cid]}'
            offsets[cid] += 1
        rows.append(row)
    payload['mapping'] = dict(lane_count=8, rows=rows)
    return payload


def clock_plan(arch='original_pipe', dpr=False, **kwargs):
    return load_generation_plan_from_payload(clock_payload(), GenerationOptions(
        arch=arch, pclk_mode=ARCH_PCLK_MODE[arch], dpr=dpr, quiet=True, **kwargs))


class ClockArtifactTests(unittest.TestCase):
    def test_all_architectures_sdc_routes_match_actual_circuit_reachability(self):
        for arch in ARCH_PCLK_MODE:
            for dpr in (False, True):
                with self.subTest(arch=arch, dpr=dpr):
                    plan = clock_plan(arch, dpr)
                    graphs = [(clock_diagram.circuit_graph(plan), clock_diagram.render_circuit(plan))]
                    files = clock_diagram.generation_files(plan)
                    if arch == 'serdes':
                        self.assertIn('rx_clk_tree.svg', files)
                        graphs.append((clock_diagram.rx_clk_circuit_graph(plan), clock_diagram.render_rx_clk_circuit(plan)))
                    else:
                        self.assertNotIn('rx_clk_tree.svg', files)

                    actual = {}
                    for (nodes, edges), svg in graphs:
                        parents = defaultdict(list)
                        for source, target, _ in edges:
                            parents[target].append(source)

                        def roots(key):
                            node = nodes[key]
                            if node['kind'] == 'SOURCE':
                                return set() if "1'b" in node['lines'][0] else {node['lines'][0]}
                            return set().union(*(roots(parent) for parent in parents[key]))

                        part = {pin: roots(key) for key, node in nodes.items()
                                if node['kind'] == 'OUTPUT' for pin in node['lines']}
                        self.assertTrue(set(actual).isdisjoint(part))
                        actual.update(part)
                        # Parse the delivered SVG, not just the internal graph.
                        root = ET.fromstring(svg)
                        metadata = root.find('{http://www.w3.org/2000/svg}metadata')
                        self.assertEqual(len(json.loads(metadata.text)['edges']), len(edges))
                    model = build_clock_model(plan)
                    generated = {}
                    expected = defaultdict(set)
                    for route in model.routes:
                        sources = generated.get(route.source.master, {route.source.pin})
                        generated[route.name] = sources
                        for pin in route.targets:
                            expected[pin].update(sources)
                    self.assertEqual({k: v for k, v in actual.items() if v}, dict(expected))
                    for mode in plan.modes:
                        ET.fromstring(clock_diagram.render_mode(plan, mode))

    def test_shared_feedback_has_one_object_for_two_pins_and_local_exclusivity(self):
        plan = clock_plan()
        model = build_clock_model(plan)
        self.assertEqual(len(model.routes), 12)
        feedback = [r for r in model.routes if r.alternatives]
        self.assertEqual(len(feedback), 8)
        self.assertTrue(all(len(r.targets) == 2 for r in feedback))
        text = sdc.render_sdc(plan)
        self.assertEqual(text.count('create_generated_clock '), 12)
        self.assertEqual(text.count('set_clock_groups '), 3)
        self.assertNotIn('set_case_analysis', text)
        self.assertEqual([name for name in sdc.generation_files(plan) if name.endswith('.sdc')],
                         ['pipe_lane_mapper.sdc'])
        self.assertNotRegex(text, r'(?m)^(?:proc|foreach|for|namespace|create_clock|set_false_path)\b')
        for mode, expected_sources in enumerate(((0,0,0,0), (0,0,4,4), (0,2,4,6))):
            model = build_clock_model(plan, mode)
            self.assertEqual(len(model.routes), 8)
            self.assertEqual([r.source.pin for r in model.routes[4:]],
                             [f'phy_pclk_out[{i}]' for i in expected_sources])

    def test_serdes_never_merges_independent_lane_clocks(self):
        for dpr in (False, True):
            plan = clock_plan('serdes', dpr)
            model = build_clock_model(plan)
            self.assertTrue(all(len(r.targets) == 1 for r in model.routes))
            self.assertIn('pcie0_pclk[1]', {s.pin for s in model.sources})
            self.assertIn('rx_clk[7]', {s.pin for s in model.sources})
            if dpr:
                self.assertIn('dpr_pclk', {s.pin for s in model.sources})

    def test_dpr_mode_keeps_all_takeover_sources_and_prefixes(self):
        for arch in ARCH_PCLK_MODE:
            plan = clock_plan(arch, True, module_prefix='soc_', file_prefix='rtl')
            for mode in plan.modes:
                model = build_clock_model(plan, mode)
                self.assertTrue(all(r.name.startswith('soc_plm_') for r in model.routes))
                if arch == 'original_pipe':
                    self.assertEqual(len([r for r in model.routes if r.targets == ('dpr_pclk',)]), 8)
                else:
                    self.assertEqual(len([r for r in model.routes if r.source.pin == 'dpr_pclk']), 8)
                self.assertNotIn('v_lane_mask', '\n'.join(
                    line for line in sdc.render_sdc(plan).splitlines() if not line.startswith('#')))

    def test_original_comb_diagram_contains_exactly_five_physical_muxes(self):
        nodes, _ = clock_diagram.circuit_graph(clock_plan())
        self.assertEqual(sum(n['kind'] == 'MUX' for n in nodes.values()), 5)
        shared = [n['lines'] for n in nodes.values() if n['kind'] == 'OUTPUT']
        for first in range(0, 8, 2):
            pair = {f'phy_pclk_in[{first}]', f'phy_pclk_in[{first+1}]'}
            self.assertTrue(any(pair <= set(labels) for labels in shared))

    @patch('plm.core.verible.find_verible', return_value=None)
    def test_clock_files_are_managed_repaired_and_rolled_back_together(self, _formatter):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            save_workspace_content(root, clock_payload())
            (root/'docs').mkdir()
            (root/'docs/design-notes.txt').write_text('Keep project documentation', encoding='utf-8')
            options = GenerationOptions(quiet=True)

            def run(**kwargs):
                return generate(root/'config', root/'rtl', options, log=lambda line: None, **kwargs)

            legacy = root/'rtl/constraints/old.sdc'
            legacy.parent.mkdir(parents=True)
            legacy.write_text('# previous generated output', encoding='utf-8')
            first = run()
            self.assertFalse((root/'rtl/constraints').exists())
            self.assertFalse((root/'rtl/docs').exists())
            self.assertTrue(all(path.suffix == '.sv' for path in (root/'rtl').rglob('*') if path.is_file()))
            self.assertEqual((root/'docs/design-notes.txt').read_text(encoding='utf-8'), 'Keep project documentation')
            self.assertNotIn('design-notes.txt', first.manifests['docs']['files'])
            self.assertIn('clock_tree.svg', first.manifests['docs']['files'])
            self.assertEqual({name for name in first.manifests['sdc']['files'] if name.endswith('.sdc')}, {'pipe_lane_mapper.sdc'})
            self.assertFalse(run().generated)
            for name in ('sdc/pipe_lane_mapper.sdc', 'docs/clock_tree.svg', '.plm/sdc-manifest.json'):
                path = root/name
                before = path.read_bytes()
                path.unlink()
                self.assertTrue(run().generated)
                self.assertEqual(path.read_bytes(), before)
                path.write_text('edited', encoding='utf-8')
                self.assertTrue(run().generated)
                self.assertEqual(path.read_bytes(), before)
            snapshot = {p.relative_to(root): p.read_bytes() for kind in exporter.INSTALL_DIRS
                        for p in (root/kind).rglob('*') if p.is_file()}
            for module in (sdc, clock_diagram):
                with patch.object(module, 'generation_files', side_effect=RuntimeError('render failed')):
                    with self.assertRaisesRegex(RuntimeError, 'render failed'):
                        run(force=True)
                self.assertEqual({p.relative_to(root): p.read_bytes() for kind in exporter.INSTALL_DIRS
                                  for p in (root/kind).rglob('*') if p.is_file()}, snapshot)
            replace = exporter.os.replace

            def fail_sdc_swap(source, destination):
                path = Path(source)
                if path.name == 'sdc' and path.parent.name.startswith('.plm-generate-'):
                    raise OSError('SDC swap failed')
                return replace(source, destination)

            with patch.object(exporter.os, 'replace', side_effect=fail_sdc_swap):
                with self.assertRaisesRegex(OSError, 'SDC swap failed'):
                    run(force=True)
            self.assertEqual({p.relative_to(root): p.read_bytes() for kind in exporter.INSTALL_DIRS
                              for p in (root/kind).rglob('*') if p.is_file()}, snapshot)
            self.assertFalse(list(root.glob('.plm-generate-*')))

    @patch('plm.core.verible.find_verible', return_value=None)
    def test_serdes_rx_clk_diagram_is_managed_repaired_and_removed_on_arch_switch(self, _formatter):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            save_workspace_content(root, clock_payload())
            serdes_opts = GenerationOptions(
                arch='serdes', pclk_mode='pclk_as_phy_input', dpr=True, quiet=True,
            )
            result = generate(root/'config', root/'rtl', serdes_opts, log=lambda line: None)
            self.assertIn('rx_clk_tree.svg', result.manifests['docs']['files'])
            rx_svg = root / 'docs/rx_clk_tree.svg'
            self.assertTrue(rx_svg.is_file())
            ET.fromstring(rx_svg.read_text(encoding='utf-8'))
            before = rx_svg.read_bytes()
            rx_svg.unlink()
            self.assertTrue(generate(root/'config', root/'rtl', serdes_opts, log=lambda line: None).generated)
            self.assertEqual(rx_svg.read_bytes(), before)

            orig_opts = GenerationOptions(
                arch='original_pipe', pclk_mode='pclk_as_phy_output', dpr=True, quiet=True,
            )
            orig_result = generate(root/'config', root/'rtl', orig_opts, log=lambda line: None)
            self.assertNotIn('rx_clk_tree.svg', orig_result.manifests['docs']['files'])
            self.assertFalse(rx_svg.exists())
