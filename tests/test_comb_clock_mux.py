"""Exercise combinational clock routing without waiting for clock edges."""
import os
from pathlib import Path
import re
import shutil
import tempfile
import unittest

from plm.core.generator import rtl
from plm.core.paths import COMMON_DIR
import test_dpr_phy_input
from rtl_sim_support import run_vcs


class CombClockMuxTests(unittest.TestCase):
    def test_power_of_two_comb_trees_have_minimum_mux_depth_and_count(self):
        for n in (1, 2, 4, 8, 16):
            with self.subTest(candidates=n):
                lines = []
                rtl.gen_balanced_comb_clk_select(
                    lines, "probe", [f"clocks[{i}]" for i in range(n)], "sel", "out")
                source = "\n".join(lines)
                muxes = re.findall(
                    r"pipe_lane_clk_mux \w+ \(\.clk0\(([^)]*)\), \.clk1\(([^)]*)\), "
                    r"\.s\([^)]*\), \.clk_out\(([^)]*)\)\);", source)
                self.assertEqual(len(muxes), n - 1, source)
                inputs = {out: (clk0, clk1) for clk0, clk1, out in muxes}

                def depth(net):
                    return 1 + max(map(depth, inputs[net])) if net in inputs else 0

                output = lines[-1].split(" = ", 1)[1].rstrip(";")
                self.assertEqual(depth(output), n.bit_length() - 1)

    def test_two_way_comb_pclk_uses_one_mux_in_both_architectures(self):
        with tempfile.TemporaryDirectory() as temporary:
            cfg = test_dpr_phy_input.DprClockTests._simulation_config(Path(temporary))
            for mode, prefix in (("pclk_as_phy_output", "clk_mux_g1"),
                                 ("pclk_as_phy_input", "pclk_mux_g1_l1")):
                with self.subTest(mode=mode):
                    source = rtl.gen_clk_mux(cfg, mode, False)
                    muxes = re.findall(r"pipe_lane_clk_mux u_" + prefix + r"\w*\s*\(", source)
                    self.assertEqual(len(muxes), 1, source)
                    self.assertNotIn("_chain", source)
                    self.assertNotIn("u_pclk_gate_", source)
                    self.assertNotIn("pipe_lane_clk_or", source)
                    if mode == "pclk_as_phy_output":
                        self.assertNotIn("pipe_lane_clk_gate", source)
                    else:
                        self.assertIn("pipe_lane_clk_gate u_rxclk_gate_g1_l1_b", source)

    @unittest.skipUnless(os.environ.get("PLM_RUN_RTL_SIM") == "1",
                         "set PLM_RUN_RTL_SIM=1 to run VCS")
    def test_balanced_two_three_four_six_twelve_candidate_trees(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            lines = ["module tree_probe(input logic [11:0] clocks, sel, output logic y2,y3,y4,y6,y12);"]
            for n in (2, 3, 4, 6, 12):
                rtl.gen_balanced_comb_clk_select(lines, f"tree{n}",
                                                [f"clocks[{i}]" for i in range(n)], "sel", f"y{n}")
            lines.append("endmodule")
            (root / "probe.sv").write_text("\n".join(lines), encoding="utf-8")
            shutil.copy2(COMMON_DIR / "pipe_lane_clk_mux.sv", root / "mux.sv")
            (root / "check.sv").write_text('''module tree_check;
  logic [11:0] clocks, sel;
  logic y2, y3, y4, y6, y12;
  integer selection, pattern;
  tree_probe dut (.clocks(clocks), .sel(sel), .y2(y2), .y3(y3), .y4(y4), .y6(y6), .y12(y12));
  task automatic check(input integer n, input logic actual);
    integer mask;
    begin
      mask = sel & ((1 << n)-1);
      if (mask != 0 && (mask & (mask-1)) == 0)
        if (actual !== ((clocks & mask) != 0))
          $fatal(1, "tree mismatch n=%0d sel=%h clocks=%h", n, sel, clocks);
    end
  endtask
  initial begin
    for (selection=0; selection<4096; selection=selection+1) begin
      for (pattern=0; pattern<16; pattern=pattern+1) begin
        case (pattern)
          0: clocks=0;
          1: clocks=4095;
          2: clocks=12'h555;
          3: clocks=12'haaa;
          default: clocks=1 << (pattern-4);
        endcase
        sel=selection; #1;
        check(2,y2); check(3,y3); check(4,y4); check(6,y6); check(12,y12);
      end
    end
    $display("BALANCED_TREE_RESULT: PASS"); $finish;
  end
endmodule
''', encoding="utf-8")
            run_vcs(self, root, 'tree_check', ['mux.sv', 'probe.sv', 'check.sv'],
                    'BALANCED_TREE_RESULT: PASS')

    @unittest.skipUnless(os.environ.get("PLM_RUN_RTL_SIM") == "1",
                         "set PLM_RUN_RTL_SIM=1 to run VCS")
    def test_all_clock_values_and_owner_selections(self):
        for phy_input in (False, True):
            with self.subTest(phy_input=phy_input), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                cfg = test_dpr_phy_input.DprClockTests._simulation_config(root)
                mode = "pclk_as_phy_input" if phy_input else "pclk_as_phy_output"
                (root / "pkg.sv").write_text(rtl.gen_pkg(cfg), encoding="utf-8")
                (root / "clk.sv").write_text(rtl.gen_clk_mux(cfg, mode), encoding="utf-8")
                shutil.copy2(COMMON_DIR / "pipe_lane_clk_mux.sv", root / "mux.sv")
                shutil.copy2(COMMON_DIR / "pipe_lane_clk_gate.sv", root / "gate.sv")
                ports = (
                    ".rx_clk(rx), .ctrla_pclk(pa), .ctrlb_pclk(pb), "
                    ".seltgt_g1_l1(sel), .rxclk_en_g1_l1(sel), "
                    ".phy_pclk(pout), .ctrla_rx_clk(ra), .ctrlb_rx_clk(rb)"
                    if phy_input else
                    ".phy_pclk_out(rx), .sel_tgt(owners), .ctrl_pclk(ra), .phy_pclk_in(pout)"
                )
                source = '''import pipe_lane_signal_pkg::*;
module clock_check;
  localparam bit PHY_INPUT = REPLACE_ARCH;
  logic [1:0] rx, pa, sel, pout, ra;
  logic pb, rb;
  lane_sel_t owners;
  integer bits, turn, expected_out, expected_ra, expected_rb;
  assign owners.g1 = sel;
  REPLACE_UNUSED
  pipe_lane_clk_router dut (REPLACE_PORTS);
  initial begin
    for (bits=0; bits<32; bits=bits+1) begin
      pa=(bits >> 2) & 3; pb=bits >> 4;
      // Change selection while clock source levels remain fixed, including high levels;
      // in PHY_INPUT mode lower rx[1] before each sel transition so rx_clk gates latch cleanly.
      for (turn=0; turn<6; turn=turn+1) begin
        if (PHY_INPUT) begin rx=(bits & 1); #1; end
        case (turn)
          0,5: sel=1;
          1,4: sel=2;
          2: sel=0;
          3: sel=3;
        endcase
        if (PHY_INPUT) begin #1; rx=bits & 3; end
        #1;
        expected_rb=0;
        if (PHY_INPUT) begin
          expected_out=(pa & 1) | (((sel & 1) ? (pa >> 1) : pb) << 1);
          expected_ra=(rx & 1) | (((sel & 1) ? (rx >> 1) : 0) << 1);
          expected_rb=(sel & 2) ? (rx >> 1) : 0;
        end else begin
          expected_out=(rx & 1) | (((sel & 1) ? (rx & 1) : (rx >> 1)) << 1);
          expected_ra=rx;
        end
        if ((((sel==1 || sel==2)) && pout !== expected_out[1:0]) ||
            ra !== expected_ra[1:0] || rb !== expected_rb[0])
          $fatal(1, "clock routing mismatch bits=%0d sel=%0d", bits, sel);
      end
    end
    $display("COMB_CLOCK_RESULT: PASS"); $finish;
  end
endmodule
'''.replace("REPLACE_ARCH", "1" if phy_input else "0").replace(
                    "REPLACE_UNUSED", "" if phy_input else "assign rb = 1'b0;").replace("REPLACE_PORTS", ports)
                (root / "check.sv").write_text(source, encoding="utf-8")
                files = ['pkg.sv', 'mux.sv', 'clk.sv', 'check.sv'] + (['gate.sv'] if phy_input else [])
                run_vcs(self, root, 'clock_check', files,
                        'COMB_CLOCK_RESULT: PASS')
