"""DPR clock-routing regression, including optional generated-RTL simulation."""
import contextlib
import io
import os
from pathlib import Path
import tempfile
import unittest

from plm.core import exporter
from plm.core.gen_flags import GenerationOptions
from plm.core.generator import rtl, tb
from plm.core.model import Config
from plm.core.naming import GenerationNames
from plm.core.plan import GenerationPlan

from rtl_sim_support import run_vcs
from sample_data import sample_config


class DprClockTests(unittest.TestCase):
    def setUp(self):
        self.cfg = Config(sample_config("maxpclk"))

    def test_select_mode_is_derived_from_dpr_and_cannot_be_chosen(self):
        self.assertEqual(GenerationOptions(dpr=True).validated().sel_mode, "sync")
        self.assertEqual(GenerationOptions(dpr=False).validated().sel_mode, "comb")
        with self.assertRaises(TypeError):
            GenerationOptions(dpr=True, sel_mode="comb")

    def test_clock_ports_and_no_derived_input_clock(self):
        for generator in (rtl.gen_top, rtl.gen_connection):
            source = generator(self.cfg, pclk_mode="pclk_as_phy_input", dpr=True)
            self.assertIn("input logic dpr_pclk,", source)
            self.assertIn("output logic [NL-1:0] dpr_rx_clk,", source)
            source = generator(self.cfg, dpr=True)
            self.assertIn("output logic dpr_pclk,", source)
            self.assertNotIn("dpr_rx_clk", source)
        clocks = rtl.gen_clk_mux(self.cfg, "pclk_as_phy_input", True)
        self.assertNotIn("real_pclk", clocks)
        self.assertNotIn("dpr_pclk_tgt", clocks)
        sel_gen = rtl.gen_sel_gen(self.cfg, "sync", "pclk_as_phy_input", True)
        self.assertIn("rxclk_en_", sel_gen)
        self.assertIn("u_rxclk_sel_sync_", sel_gen)
        self.assertIn("rxclk_en_", clocks)
        for g in self.cfg.groups:
            for lane in g.lanes:
                self.assertIn(f"u_rxclk_gate_g{g.gid}_l{lane}_dpr", clocks)
                self.assertIn(f".clk_out(dpr_rx_clk[{lane}])", clocks)
                self.assertIn(f".en(rxclk_en_g{g.gid}_l{lane}[{g.n}])", clocks)
                for i, cid in enumerate(g.cands):
                    m = next(mm for mm in self.cfg.modes if g.owners[mm] == cid)
                    cl = self.cfg.mapping[m][lane][1]
                    cname = self.cfg.controllers[cid].lname
                    self.assertIn(
                        f"pipe_lane_clk_gate u_rxclk_gate_g{g.gid}_l{lane}_b{i} "
                        f"(.clk_in(rx_clk[{lane}]), .en(rxclk_en_g{g.gid}_l{lane}[{i}]), "
                        f".clk_out({cname}_rx_clk[{cl}]));",
                        clocks,
                    )

    def test_non_dpr_pclk_is_comb_and_switchable_rx_clk_uses_sync_gating(self):
        for mode in ("pclk_as_phy_input", "pclk_as_phy_output"):
            with self.subTest(mode=mode):
                clocks = rtl.gen_clk_mux(self.cfg, mode, False)
                self.assertNotIn("pipe_lane_clk_or", clocks)
                self.assertNotIn("u_pclk_gate_", clocks)
                self.assertIn("pipe_lane_clk_mux u_", clocks)
                self.assertIn("soc_pipe_lane_clk_mux u_",
                              GenerationNames(module_prefix="soc").sv_source(clocks))
                selects = rtl.gen_sel_gen(self.cfg, "comb", mode, False)
                self.assertNotIn(".SYNC(1'b1)", selects)
                if mode == "pclk_as_phy_output":
                    self.assertNotIn("pipe_lane_clk_gate", clocks)
                    self.assertNotIn("always_", clocks)
                else:
                    self.assertIn("rxclk_en_", selects)
                    self.assertIn("u_rxclk_sel_sync_", selects)
                    self.assertNotIn("u_rxclk_mux_", clocks)
                    for g in self.cfg.groups:
                        for lane in g.lanes:
                            if g.is_direct:
                                cid = g.cands[0]
                                cl = self.cfg.mapping[self.cfg.modes[0]][lane][1]
                                cname = self.cfg.controllers[cid].lname
                                self.assertIn(f"assign {cname}_rx_clk[{cl}] = rx_clk[{lane}];", clocks)
                                self.assertNotIn(f"u_rxclk_gate_g{g.gid}_l{lane}_", clocks)
                            else:
                                self.assertIn(f"u_rxclk_sel_sync_g{g.gid}_l{lane}", selects)
                                for i, cid in enumerate(g.cands):
                                    m = next(mm for mm in self.cfg.modes if g.owners[mm] == cid)
                                    cl = self.cfg.mapping[m][lane][1]
                                    cname = self.cfg.controllers[cid].lname
                                    self.assertIn(
                                        f"pipe_lane_clk_gate u_rxclk_gate_g{g.gid}_l{lane}_b{i} "
                                        f"(.clk_in(rx_clk[{lane}]), .en(rxclk_en_g{g.gid}_l{lane}[{i}]), "
                                        f".clk_out({cname}_rx_clk[{cl}]));",
                                        clocks,
                                    )

    def test_rx_data_and_clock_share_rx_domain_ownership(self):
        for dpr in (True, False):
            with self.subTest(dpr=dpr):
                source = rtl.gen_top(self.cfg, "pclk_as_phy_input", dpr=dpr)
                receive = source.split(") u_data_p2m (", 1)[1]
                for g in (self.cfg.groups if dpr else [g for g in self.cfg.groups if not g.is_direct]):
                    for lane in g.lanes:
                        self.assertIn(
                            f".seltgt_g{g.gid}_l{lane} (rxclk_en_g{g.gid}_l{lane})",
                            receive,
                        )

    def test_phy_output_generation_is_unchanged(self):
        self.assertNotIn("input logic dpr_pclk,", rtl.gen_top(self.cfg, dpr=True))
        self.assertIn("phy_pclk_out", rtl.gen_clk_mux(self.cfg, dpr=True))

    def test_testbench_clocks_have_one_scalar_driver_each(self):
        source = tb.gen_tb(self.cfg, pclk_mode="pclk_as_phy_input", dpr=True)
        self.assertIn("logic ctrl_ref_clk_src_0 = 1'b0;", source)
        self.assertIn("assign ctrl_ref_clk[0] = ctrl_ref_clk_src_0;", source)
        self.assertIn("logic rx_clk_src_0 = 1'b0;", source)
        self.assertNotIn("ctrl_ref_clk[c] = ~ctrl_ref_clk[c]", source)
        self.assertNotIn("rx_clk[l] = ~rx_clk[l]", source)

        source = tb.gen_tb(self.cfg, pclk_mode="pclk_as_phy_output", dpr=True)
        self.assertIn("logic phy_pclk_out_src_0 = 1'b0;", source)
        self.assertIn("assign phy_pclk_out[0] = phy_pclk_out_src_0;", source)
        self.assertNotIn("phy_pclk_out[l] = ~phy_pclk_out[l]", source)

    @staticmethod
    def _simulation_config(root: Path) -> Config:
        """Keep the compiled regression small while exercising both data directions."""
        config_dir = root / "config"
        config_dir.mkdir()
        (config_dir / "controllers.csv").write_text(
            "ctrl_id,ctrl_name,max_width\n0,CtrlA,2\n1,CtrlB,1\n",
            encoding="utf-8",
        )
        (config_dir / "lane_mapping.csv").write_text(
            "mode,lane0,lane1\n0,0-0,0-1\n1,0-0,1-0\n",
            encoding="utf-8",
        )
        (config_dir / "pipe_signals.csv").write_text(
            "signal_name,signal_type,direction,width,safe_state,tie_off\n"
            "mac_phy_txdata,perlane,mac2phy,8,0,0\n"
            "phy_mac_rxdata,perlane,phy2mac,8,0,lane0\n"
            "custom_rx,perlane,phy2mac,8,0,lane0\n"
            "custom_tx,perlane,mac2phy,8,0,0\n",
            encoding="utf-8",
        )
        config = Config(config_dir)
        if errors := config.validate():
            raise AssertionError("invalid simulation fixture: " + "; ".join(errors))
        return config

    @unittest.skipUnless(os.environ.get("PLM_RUN_RTL_SIM") == "1",
                         "set PLM_RUN_RTL_SIM=1 to run VCS")
    def test_generated_rtl_vcs_simulation(self):
        for mode, dpr in (
            ("pclk_as_phy_input", True),
            ("pclk_as_phy_input", False),
            ("pclk_as_phy_output", True),
            ("pclk_as_phy_output", False),
        ):
            with self.subTest(mode=mode, dpr=dpr), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                config = self._simulation_config(root)
                out = root / "rtl"
                options = GenerationOptions(
                    arch="serdes" if mode == "pclk_as_phy_input" else "original_pipe",
                    pclk_mode=mode,
                    dpr=dpr,
                    quiet=True,
                )
                plan = GenerationPlan.build(config, options)
                with contextlib.redirect_stdout(io.StringIO()):
                    exporter.export_all(plan, out)
                run_vcs(self, out.parent/'tb', 'tb_pipe_lane_mapper',
                        ['-F', '../flist.f', 'tb_pipe_lane_mapper.sv'], 'TB_RESULT: PASS')


if __name__ == "__main__":
    unittest.main()
