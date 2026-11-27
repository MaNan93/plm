"""The diagram is a connected schematic, not a set of styled floating boxes."""

import json
import unittest
import xml.etree.ElementTree as ET

from plm.core.generator.clock_diagram import render_circuit
from plm.core.generator.schematic import intersects, junctions
from test_clock_artifacts import clock_plan


class SchematicTests(unittest.TestCase):
    def test_symbols_routing_labels_and_real_electrical_junctions(self):
        source = render_circuit(clock_plan())
        self.assertEqual(source,render_circuit(clock_plan()))
        root = ET.fromstring(source)
        ns = {'s':'http://www.w3.org/2000/svg'}
        graph = json.loads(root.find('s:metadata',ns).text)['schematic']
        self.assertEqual(root.find('s:rect',ns).get('fill'),'#FFFFFF')
        muxes = [element for element in root.findall('.//s:polygon',ns) if element.get('data-kind') == 'MUX']
        self.assertEqual(len(muxes),5)
        self.assertEqual(len([k for k in graph['cells'] if k.startswith('control:')]),1)
        for wire in graph['wires']:
            self.assertIn(wire['color'],('#007B83','#6B3FA0'))
            for a,b in zip(wire['points'],wire['points'][1:]):
                self.assertTrue(a[0] == b[0] or a[1] == b[1])
                for label in graph['labels']:
                    self.assertFalse(intersects(a,b,label['rect']), (wire['net'],label['text']))
        self.assertEqual(graph['junctions'],json.loads(json.dumps(junctions(graph['wires']))))
        for circle in root.findall('.//s:circle',ns):
            self.assertEqual(circle.get('r'),'4')
        self.assertTrue(.95 < graph['width']/graph['height'] < 1.5)
