"""
PIPE Lane Mapper testbench generator -- pure text/code generation.

gen_tb() takes a plm.core.model.Config plus generation-mode flags and
returns the testbench's SystemVerilog text; it doesn't touch the
filesystem -- that's plm.core.exporter's job (writing the result to disk,
copying the hand-written tb_makefile.mk, running verible-verilog-format).
"""

from plm.core.paths import mode_width


def _emit_clk_period_chk(L, indent, sig_expr, exp_ns_expr, ctx_expr):
    """Append a self-contained block measuring sig_expr's period (two
    consecutive posedges) and checking it against exp_ns_expr, +-20%
    tolerance -- enough to catch a wrong candidate clock (this tb's
    simulated periods differ by >=2ns by construction) without
    false-failing on jitter from whichever edge of two candidate clocks a
    glitch-free switch happens to land on. Self-contained (own begin/end,
    own locals) so it can be dropped inside any loop/case without name
    clashes with a sibling block's own t0/got_ns/exp_ns.
    """
    ind = " " * indent
    L.append(f"{ind}begin")
    L.append(f"{ind}    time t0;")
    L.append(f"{ind}    real got_ns, exp_ns;")
    L.append(f"{ind}    int unsigned err_before;")
    L.append(f"{ind}    exp_ns = {exp_ns_expr};")
    L.append(f"{ind}    @(posedge {sig_expr}); t0 = $time;")
    L.append(f"{ind}    @(posedge {sig_expr}); got_ns = $time - t0;")
    L.append(f"{ind}    err_before = err_count;")
    L.append(f"{ind}    chk((got_ns > exp_ns * 0.8) && (got_ns < exp_ns * 1.2),")
    L.append(
        f'{ind}        $sformatf("%s: measured period %0.2fns, expected ~%0.2fns", {ctx_expr}, got_ns, exp_ns));'
    )
    L.append(f"{ind}    err_clock += (err_count - err_before);")
    L.append(f"{ind}end")


def gen_tb(cfg, pclk_mode="pclk_as_phy_output", dpr=False, default_mode=0):
    """Generate a self-checking testbench for this config set, written to
    <set>/tb/tb_pipe_lane_mapper.sv.

    Checks:
      1. Steady-state data routing matches lane_mapping.csv exactly
      2. Unmapped controller lanes read back SAFE_P2M
      3. Group sel vectors are always one-hot0 (non-overlap)
      4. During the NOV handoff window (sel all-zero), phy lanes present the safe state
      5. phy_rst_n follows the current owner's ctrl_rst_n
      6. For SerDes, MAC->PHY phy_perst_n follows the owner's ctrl_perst_n
    """
    if default_mode not in cfg.modes:
        raise ValueError(f"default_mode {default_mode} is not in configured modes {cfg.modes}")
    nm = len(cfg.modes)
    LC, NC = cfg.lane_count, cfg.num_ctrl
    ctrls = [cfg.controllers[c] for c in sorted(cfg.controllers)]
    muxed = [g for g in cfg.groups if not g.is_direct]
    phy_input_mode = pclk_mode == "pclk_as_phy_input"
    # make_m2p/make_p2m below poke a few well-known real-PIPE signal names
    # (mac_phy_txdatak, phy_mac_phystatus, ...) to make the stimulus more
    # than just the one identity-encoding field -- but pipe_signals.csv is
    # fully user-defined, so a config that doesn't happen to include one of
    # these under this exact name must not reference it as a struct field
    # (a hard compile error), it must just skip that extra touch.
    sig_names = {s.name for s in cfg.signals}

    # Give each lane (or, in pclk_as_phy_input mode, each controller) a
    # different clock period + phase offset, to exercise asynchronous CDC. Period
    # range 3..15ns; SETTLE is the slowest period * 20 (>=3 sync stages
    # plus hold margin), floored at 2us so each mode gets a comfortably
    # long, easy-to-read window between transitions.
    periods = [3 + (lane_idx % 7) * 2 for lane_idx in range(LC)]
    ctrl_periods = [3 + (c % 7) * 2 for c in range(NC)]
    lane_periods = [5 + (lane_idx % 7) * 2 for lane_idx in range(LC)]  # rx_clk, offset from ctrl_periods' phase
    settle = max(2000, (max(ctrl_periods) if phy_input_mode else max(periods)) * 20)

    L = [
        "`timescale 1ns/1ps",
        "//=============================================================================",
        "// tb_pipe_lane_mapper -- self-checking functional simulation, driven by this config set's lane_mapping.csv.",
        "//",
        "// Checks:",
        "//   1. Steady-state data routing matches lane_mapping.csv exactly",
        "//   2. Unmapped controller lanes read back SAFE_P2M",
        "//   3. Group sel vectors are always one-hot0 (non-overlap)",
        "//   4. During the NOV handoff window (sel all-zero), phy lanes present the safe state (txelecidle=1)",
        "//   5. phy_rst_n follows the current owner's ctrl_rst_n",
        *(["//   6. SerDes MAC->PHY phy_perst_n follows the owner's ctrl_perst_n"]
          if phy_input_mode else []),
        "//=============================================================================",
        "import pipe_lane_signal_pkg::*;",
        "",
        "module tb_pipe_lane_mapper;",
        "",
    ]

    L.append(f"    localparam int NL = {LC};")
    L.append(f"    localparam int NC   = {NC};")
    L.append(f"    localparam realtime SETTLE = {settle};")
    L.append("")

    # ---- clocks
    L.append("    //------------------------------------------------------------ clocks")
    if phy_input_mode:
        L.append("    // Different period + phase offset per controller (its own reference")
        L.append("    // clock) and per lane (rx_clk), to exercise asynchronous CDC.")
        L.append(f"    localparam int unsigned CTRL_PERIOD_NS [0:{NC-1}] = '{{")
        for i, p in enumerate(ctrl_periods):
            L.append(f"        {p}{',' if i != NC-1 else ''}")
        L.append("    };")
        L.append(f"    localparam int unsigned LANE_PERIOD_NS [0:{LC-1}] = '{{")
        for i, p in enumerate(lane_periods):
            L.append(f"        {p}{',' if i != LC-1 else ''}")
        L.append("    };")
        L.append("")
        L.append("    logic [NC-1:0] ctrl_ref_clk;")
        L.append("    logic [NL-1:0] rx_clk;")
        L.append("")
        # Keep every procedural clock driver on its own scalar.  Driving
        # different bits of one packed vector from separate initial blocks
        # is legal SystemVerilog, but Verilator models those blocks as
        # competing read-modify-write drivers; coincident edges can therefore
        # lose transitions and leave a period check waiting forever.
        for index, period in enumerate(ctrl_periods):
            source = f"ctrl_ref_clk_src_{index}"
            phase = index * 0.7
            L.append(f"    logic {source} = 1'b0;")
            L.append("    initial begin")
            if phase:
                L.append(f"        #{phase:g};")
            L.append(f"        forever #{period / 2.0:g} {source} = ~{source};")
            L.append("    end")
            L.append(f"    assign ctrl_ref_clk[{index}] = {source};")
        L.append("")
        for index, period in enumerate(lane_periods):
            source = f"rx_clk_src_{index}"
            phase = index * 0.9 + 0.3
            L.append(f"    logic {source} = 1'b0;")
            L.append("    initial begin")
            L.append(f"        #{phase:g};")
            L.append(f"        forever #{period / 2.0:g} {source} = ~{source};")
            L.append("    end")
            L.append(f"    assign rx_clk[{index}] = {source};")
        L.append("")
        for c in ctrls:
            L.append(f"    logic [{c.max_width-1}:0] {c.lname}_pclk;")
            L.append(f"    logic [{c.max_width-1}:0] {c.lname}_rx_clk;")
            L.append(
                f"    assign {c.lname}_pclk = {{{c.max_width}{{ctrl_ref_clk[{c.id}]}}}};"
                f"  // no division modeled -- every ctrl lane gets the same undivided clock"
            )
        L.append("")
    else:
        L.append("    // Different period + phase offset per lane, to exercise asynchronous CDC.")
        L.append(f"    localparam int unsigned PERIOD_NS [0:{LC-1}] = '{{")
        for i, p in enumerate(periods):
            L.append(f"        {p}{',' if i != LC-1 else ''}")
        L.append("    };")
        L.append("")
        L.append("    logic [NL-1:0] phy_pclk_out;")
        L.append("")
        for index, period in enumerate(periods):
            source = f"phy_pclk_out_src_{index}"
            phase = index * 0.7
            L.append(f"    logic {source} = 1'b0;")
            L.append("    initial begin")
            if phase:
                L.append(f"        #{phase:g};")
            L.append(f"        forever #{period / 2.0:g} {source} = ~{source};")
            L.append("    end")
            L.append(f"    assign phy_pclk_out[{index}] = {source};")
        L.append("")

    # ---- DUT IO
    L.append("    //------------------------------------------------------------ DUT IO")
    L.append("    logic [NL-1:0]      phy_phystatus_stim = '0;")
    # ctrl_rst_n stays one packed stimulus vector here (indexed by ctrl id --
    # convenient for the reset-pulse loop below), but the DUT's own ports
    # are per-controller named signals (ctrla_rst_n, ...) now -- see the
    # DUT instance below, which wires ctrl_rst_n[cid] to each one.
    L.append("    logic [NC-1:0]        ctrl_rst_n = '0;")
    if phy_input_mode:
        L.append("    logic [NC-1:0]        ctrl_perst_n = '0;")
    L.append(f"    logic [{mode_width(nm)-1}:0] mode = '0;")
    L.append("")
    L.append(f"    logic [NL-1:0]      {'phy_pclk' if phy_input_mode else 'phy_pclk_in'};")
    L.append("    logic [NL-1:0]      phy_rst_n;")
    if phy_input_mode:
        L.append("    logic [NL-1:0]      phy_perst_n;")
    L.append("")
    L.append("    mac2phy_lane_t [NL-1:0] phy_mac2phy;")
    L.append("    phy2mac_lane_t [NL-1:0] phy_phy2mac;")
    L.append("")
    for c in ctrls:
        L.append(f"    mac2phy_lane_t [{c.max_width-1}:0] {c.lname}_mac2phy;")
        L.append(f"    phy2mac_lane_t [{c.max_width-1}:0] {c.lname}_phy2mac;")
        if not phy_input_mode:
            L.append(f"    logic {c.lname}_pclk;   // {c.name}'s own derived working clock, DUT output")
    L.append("")

    if dpr:
        L.append("    // DPR (diagnostic probe): idle by default -- v_lane_mask all-zero means")
        L.append("    // it never actually overrides any lane, regardless of dpr_rst_n/dpr_mac2phy.")
        L.append("    logic [NL-1:0] v_lane_mask = '0;")
        L.append("    logic dpr_rst_n = 1'b1;")
        if phy_input_mode:
            L.append("    logic dpr_perst_n = 1'b1;")
        L.append("    mac2phy_lane_t [NL-1:0] dpr_mac2phy = '0;")
        L.append("    phy2mac_lane_t [NL-1:0] dpr_phy2mac;")
        if phy_input_mode:
            L.append("    localparam int DPR_PERIOD_NS = 11;")
            L.append("    logic dpr_pclk = 0;")
            L.append("    always #(DPR_PERIOD_NS/2.0) dpr_pclk = ~dpr_pclk;")
            L.append("    logic [NL-1:0] dpr_rx_clk;")
        else:
            L.append("    logic dpr_pclk;   // derived working clock, DUT output")
        L.append("")

    # ---- DUT instance
    L.append("    pipe_lane_mapper dut (")
    if phy_input_mode:
        L.append("        .mode           (mode),")
        L.append("        .rx_clk         (rx_clk),")
        L.append("        .phy_pclk       (phy_pclk),")
        L.append("        .phy_rst_n      (phy_rst_n),")
        if phy_input_mode:
            L.append("        .phy_perst_n    (phy_perst_n),")
        L.append("        .phy_mac2phy    (phy_mac2phy),")
        L.append("        .phy_phy2mac    (phy_phy2mac),")
        if dpr:
            L.append("        .v_lane_mask    (v_lane_mask),")
            L.append("        .dpr_rst_n      (dpr_rst_n),")
            if phy_input_mode:
                L.append("        .dpr_perst_n    (dpr_perst_n),")
            L.append("        .dpr_mac2phy    (dpr_mac2phy),")
            L.append("        .dpr_phy2mac    (dpr_phy2mac),")
            L.append("        .dpr_pclk       (dpr_pclk),")
            L.append("        .dpr_rx_clk     (dpr_rx_clk),")
        for c in ctrls:
            L.append(f"        .{c.lname}_rst_n   (ctrl_rst_n[{c.id}]),")
            if phy_input_mode:
                L.append(f"        .{c.lname}_perst_n (ctrl_perst_n[{c.id}]),")
            L.append(f"        .{c.lname}_mac2phy ({c.lname}_mac2phy),")
            L.append(f"        .{c.lname}_phy2mac ({c.lname}_phy2mac),")
            L.append(f"        .{c.lname}_pclk    ({c.lname}_pclk),")
            L.append(f"        .{c.lname}_rx_clk  ({c.lname}_rx_clk),")
    else:
        L.append("        .phy_pclk_out   (phy_pclk_out),")
        L.append("        .mode           (mode),")
        L.append("        .phy_pclk_in    (phy_pclk_in),")
        L.append("        .phy_rst_n      (phy_rst_n),")
        if phy_input_mode:
            L.append("        .phy_perst_n    (phy_perst_n),")
        L.append("        .phy_mac2phy    (phy_mac2phy),")
        L.append("        .phy_phy2mac    (phy_phy2mac),")
        if dpr:
            L.append("        .v_lane_mask    (v_lane_mask),")
            L.append("        .dpr_rst_n      (dpr_rst_n),")
            if phy_input_mode:
                L.append("        .dpr_perst_n    (dpr_perst_n),")
            L.append("        .dpr_mac2phy    (dpr_mac2phy),")
            L.append("        .dpr_phy2mac    (dpr_phy2mac),")
            L.append("        .dpr_pclk       (dpr_pclk),")
        for c in ctrls:
            L.append(f"        .{c.lname}_rst_n   (ctrl_rst_n[{c.id}]),")
            if phy_input_mode:
                L.append(f"        .{c.lname}_perst_n (ctrl_perst_n[{c.id}]),")
            L.append(f"        .{c.lname}_mac2phy ({c.lname}_mac2phy),")
            L.append(f"        .{c.lname}_phy2mac ({c.lname}_phy2mac),")
            L.append(f"        .{c.lname}_pclk    ({c.lname}_pclk),")
    L[-1] = L[-1].rstrip(",")
    L.append("    );")
    L.append("")

    # ---- stimulus patterns
    L.append("    //------------------------------------------------------------ stimulus patterns")
    L.append("    function automatic mac2phy_lane_t make_m2p(input int cid, input int ctrl_lane);")
    L.append("        mac2phy_lane_t v;")
    L.append("        v = SAFE_M2P;")
    for signal in cfg.signals:
        if signal.is_m2p:
            L.append(f"        v.{signal.name} = {signal.width}'((cid + 1) * 17 + ctrl_lane);")
    if "mac_phy_txdata" in sig_names:
        L.append("        v.mac_phy_txdata      = {4'(cid), 20'h0, 8'(ctrl_lane)};")
    if "mac_phy_txdatak" in sig_names:
        L.append("        v.mac_phy_txdatak     = 4'(ctrl_lane);")
    if "mac_phy_txdatavalid" in sig_names:
        L.append("        v.mac_phy_txdatavalid = 1'b1;")
    if "mac_phy_txelecidle" in sig_names:
        L.append(
            "        v.mac_phy_txelecidle  = 1'b0;   // non-idle (may differ from the signal's safe state)"
        )
    if "mac_phy_rxstandby" in sig_names:
        L.append(
            "        v.mac_phy_rxstandby   = 1'b0;   // non-idle (may differ from the signal's safe state)"
        )
    L.append("        return v;")
    L.append("    endfunction")
    L.append("")
    L.append("    function automatic phy2mac_lane_t make_p2m(input int lane);")
    L.append("        phy2mac_lane_t v;")
    L.append("        v = SAFE_P2M;")
    for signal in cfg.signals:
        if not signal.is_m2p:
            L.append(f"        v.{signal.name} = {signal.width}'((lane + 1) * 37);")
    if "phy_mac_rxdata" in sig_names:
        L.append("        v.phy_mac_rxdata      = {8'hA5, 16'h0, 8'(lane)};")
    if "phy_mac_rxdatak" in sig_names:
        L.append("        v.phy_mac_rxdatak     = 4'(lane);")
    if "phy_mac_rxdatavalid" in sig_names:
        L.append("        v.phy_mac_rxdatavalid = 1'b1;")
    if "phy_mac_rxelecidle" in sig_names:
        L.append(
            "        v.phy_mac_rxelecidle      = 1'b0;  // non-idle (may differ from the signal's safe state)"
        )
    if "phy_mac_rxstandbystatus" in sig_names:
        L.append(
            "        v.phy_mac_rxstandbystatus = 1'b0;  // non-idle (may differ from the signal's safe state)"
        )
    L.append("        return v;")
    L.append("    endfunction")
    L.append("")
    L.append("    always_comb begin")
    for c in ctrls:
        L.append(
            f"        for (int p = 0; p < {c.max_width}; p++) "
            f"{c.lname}_mac2phy[p] = make_m2p({c.id}, p);"
        )
    L.append("        for (int lane_idx = 0; lane_idx < NL; lane_idx++) begin")
    L.append("            phy_phy2mac[lane_idx] = make_p2m(lane_idx);")
    if "phy_mac_phystatus" in sig_names:
        L.append("            phy_phy2mac[lane_idx].phy_mac_phystatus = phy_phystatus_stim[lane_idx];")
    L.append("        end")
    L.append("    end")
    L.append("")

    # ---- expected mapping
    L.append(
        "    //------------------------------------------------------------ expected mapping (from lane_mapping.csv)"
    )
    L.append("    function automatic int owner_of(input int m, input int lane_idx);")
    L.append("        case (m)")
    for m in cfg.modes:
        L.append(f"            {m}: case (lane_idx)")
        for lane_idx in range(LC):
            cid, _ = cfg.mapping[m][lane_idx]
            L.append(f"                {lane_idx}: return {cid};")
        L.append("                default: return -1;")
        L.append("            endcase")
    L.append("            default: case (lane_idx)")
    for lane_idx in range(LC):
        cid, _ = cfg.mapping[default_mode][lane_idx]
        L.append(f"                {lane_idx}: return {cid};")
    L.append("                default: return -1;")
    L.append("            endcase")
    L.append("        endcase")
    L.append("    endfunction")
    L.append("")
    L.append("    function automatic int ctrl_lane_of(input int m, input int lane_idx);")
    L.append("        case (m)")
    for m in cfg.modes:
        L.append(f"            {m}: case (lane_idx)")
        for lane_idx in range(LC):
            _, cl = cfg.mapping[m][lane_idx]
            L.append(f"                {lane_idx}: return {cl};")
        L.append("                default: return -1;")
        L.append("            endcase")
    L.append("            default: case (lane_idx)")
    for lane_idx in range(LC):
        _, cl = cfg.mapping[default_mode][lane_idx]
        L.append(f"                {lane_idx}: return {cl};")
    L.append("                default: return -1;")
    L.append("            endcase")
    L.append("        endcase")
    L.append("    endfunction")
    L.append("")

    if not phy_input_mode:
        # ctrl_pclk always takes its candidate from "the lowest-numbered
        # lane in its group" (see gen_clk_mux_phy_output's own comment) --
        # this mirrors that exact rule, so the clock-frequency check below
        # knows which phy_pclk_out[] lane {c}_pclk/phy_pclk_in should
        # currently be tracking.
        L.append("    function automatic int ctrl_pclk_src_lane(input int m, input int cid);")
        L.append("        for (int lane_idx = 0; lane_idx < NL; lane_idx++)")
        L.append("            if (owner_of(m, lane_idx) == cid) return lane_idx;")
        L.append("        return -1;")
        L.append("    endfunction")
        L.append("")

    # ---- NOV monitor
    L.append(
        "    //------------------------------------------------------------ NOV one-hot / safe-state monitor"
    )
    # err_count is the aggregate used for the final TB_RESULT; each test
    # case below (clock/reset/m2p/p2m/tie_off/safe_state[/dpr]) also gets
    # its own counter, so the summary at the end can report each case's
    # own PASS/FAIL instead of one undifferentiated error count.
    # chk/chk_m2p/chk_p2m themselves are completely untouched from before
    # this per-case breakdown existed (same signatures, same bodies) --
    # every category-tracking mechanism that touched them in any way (a
    # `ref int unsigned` argument, a plain `input string` argument, a
    # module-level `string`/`int` "current category" variable chk() reads
    # internally) segfaulted verilator's own runtime once actually run
    # against this file's real scale, even though every one of them lints
    # clean and a small isolated repro of the same pattern runs fine in
    # isolation. Instead, each call site below reads err_count itself
    # (snapshot before, diff after) and bumps its own category's counter
    # by the delta -- chk() never knows or cares which category called it.
    L.append("    int unsigned err_count = 0;")
    case_names = ["clock", "reset", "m2p", "p2m", "tie_off", "safe_state"]
    if phy_input_mode:
        case_names.insert(2, "perst")
    if dpr:
        case_names.append("dpr")
    L.append("    int unsigned " + ", ".join(f"err_{n} = 0" for n in case_names) + ";")
    L.append("")
    L.append("    task automatic chk(input bit ok, input string msg);")
    L.append("        if (!ok) begin")
    L.append("            err_count++;")
    L.append('            $error("%0t: %s", $time, msg);')
    L.append("        end")
    L.append("    endtask")
    L.append("")

    # Per-field struct comparison, so a mismatch reports exactly which
    # signal differs (and its actual/expected values) instead of just
    # "the struct doesn't match" -- every whole-struct/multi-field
    # comparison in this tb goes through these two tasks.
    m2p_signals = [s for s in cfg.signals if s.is_m2p]
    p2m_signals_all = [s for s in cfg.signals if not s.is_m2p]
    L.append(
        "    task automatic chk_m2p(input mac2phy_lane_t got, input mac2phy_lane_t exp, input string ctx);"
    )
    for s in m2p_signals:
        L.append(f"        chk(got.{s.name} == exp.{s.name},")
        L.append(
            f'            $sformatf("%s: {s.name} mismatch, got=%0h expected=%0h", ctx, got.{s.name}, exp.{s.name}));'
        )
    L.append("    endtask")
    L.append("")
    L.append(
        "    task automatic chk_p2m(input phy2mac_lane_t got, input phy2mac_lane_t exp, input string ctx);"
    )
    for s in p2m_signals_all:
        L.append(f"        chk(got.{s.name} == exp.{s.name},")
        L.append(
            f'            $sformatf("%s: {s.name} mismatch, got=%0h expected=%0h", ctx, got.{s.name}, exp.{s.name}));'
        )
    L.append("    endtask")
    L.append("")
    if muxed or dpr:
        for g in muxed:
            lanes_str = ", ".join(str(lane_idx) for lane_idx in g.lanes)
            L.append(f"    localparam int G{g.gid}_LANES[{len(g.lanes)}] = " f"'{{{lanes_str}}};")
        L.append("")

        # Independently (not by probing DUT internals) compute the p2m struct
        # a controller lane should present while no candidate owns it -- the
        # NOV handoff window. That value is each signal's own safe_state, the
        # p2m mirror of SAFE_M2P, and is a different thing from tie_off (what
        # a ctrl lane that is NEVER driven in any mode reads back, checked
        # separately below). Built here from the same safe_state column
        # gen_pkg() builds SAFE_P2M from, but assembled tb-side rather than
        # referencing the DUT's own localparam, so this stays a real external
        # check instead of a tautology.
        #
        # One struct, not one per controller: unlike the tie value, the safe
        # value has no per-controller base lane in it.
        p2m_signals = [s for s in cfg.signals if not s.is_m2p]
        safe_parts = [
            f"{s.name}: {s.sv_literal(s.safe_state)}" for s in p2m_signals if s.safe_state != 0
        ]
        safe_parts.append("default: '0")
        L.append("    phy2mac_lane_t exp_safe_p2m;")
        L.append("    assign exp_safe_p2m = '{")
        for part in safe_parts[:-1]:
            L.append(f"        {part},")
        L.append(f"        {safe_parts[-1]}")
        L.append("    };")
        L.append("")


        if phy_input_mode:
            # sel_tgt doesn't exist as a group-level signal in this mode --
            # each BBM lane has its own independent seltgt_g{gid}_l{lane_idx}, so
            # the monitor is per lane, not per group. Every candidate's own
            # designated ctrl lane for that PHY lane is checked individually against
            # SAFE_P2M is only the group's output during the true all-zero NOV
            # gap (every candidate's own bit 0 at once) -- see gen_data_p2m():
            # a non-owning candidate's own din slot is that candidate's TIE
            # value, not SAFE_P2M, so a candidate whose own bit is 0 while a
            # DIFFERENT real candidate's bit is 1 (the steady-state case, not
            # a handoff) reads its tie value, not SAFE_P2M. So this checks
            # every candidate together, gated on the same all-zero condition
            # the M2P check above already uses -- not per-candidate on that
            # candidate's own bit alone, which is also 0 throughout the
            # entire time some OTHER candidate owns the lane.
            L.append("    //------------------------------------------------------------")
            L.append("    // NOV monitor: one per BBM lane (each lane's seltgt is its own")
            L.append("    // independent sync result, not shared across the group).")
            L.append("    //------------------------------------------------------------")
            for g in muxed:
                for lane_idx in g.lanes:
                    ctrl_lane_of_cand = {}
                    for c in g.cands:
                        m = next(mm for mm in cfg.modes if g.owners[mm] == c)
                        ctrl_lane_of_cand[c] = cfg.mapping[m][lane_idx][1]
                    n = g.n
                    L.append(f"    always @(dut.seltgt_g{g.gid}_l{lane_idx}) begin")
                    L.append("        if ($time == 0) begin")
                    L.append("            // skip: DUT hasn't come out of its startup X state yet")
                    L.append("        end else begin")
                    L.append(f"            logic [{n-1}:0] sel_snap;")
                    L.append("            int unsigned err_before;")
                    # dut.seltgt_g{gid}_l{lane_idx} is DPR-widened when --dpr (g.n+1
                    # bits: real candidates in the low g.n bits, DPR at bit
                    # g.n), but this monitor only cares about real-candidate
                    # ownership -- sel_snap stays at the real width above, so
                    # slice explicitly here rather than let the assignment
                    # truncate implicitly. Those low bits are already
                    # all-zero whenever the sliced-off DPR bit is the one
                    # set (seltgt is one-hot), so this correctly reads as
                    # "no real candidate owns this lane" while DPR does.
                    snap_rhs = f"dut.seltgt_g{g.gid}_l{lane_idx}[{n-1}:0]" if dpr else f"dut.seltgt_g{g.gid}_l{lane_idx}"
                    L.append(f"            sel_snap = {snap_rhs};")
                    L.append("            #1;")
                    L.append("            err_before = err_count;")
                    L.append(
                        f'            chk($onehot0(sel_snap), "seltgt_g{g.gid}_l{lane_idx} not one-hot0 (>1 branch enabled)");'
                    )
                    L.append("")
                    L.append(f"            if (sel_snap == '0 && dut.seltgt_g{g.gid}_l{lane_idx} == '0) begin")
                    L.append(f"                chk_m2p(phy_mac2phy[{lane_idx}], SAFE_M2P,")
                    L.append(f'                    "G{g.gid} lane{lane_idx}: sel==0 NOV gap");')
                    rx_vector = f"dut.rxclk_en_g{g.gid}_l{lane_idx}"
                    L.append(f"                if ({rx_vector} == '0) begin")
                    for c in g.cands:
                        cc_ = cfg.controllers[c]
                        cl = ctrl_lane_of_cand[c]
                        L.append(
                            f"                    chk_p2m({cc_.lname}_phy2mac[{cl}], exp_safe_p2m,"
                        )
                        L.append(f'                        "G{g.gid} {cc_.name}[{cl}]: not owner");')
                    L.append("                end")
                    L.append("            end")
                    L.append("            err_safe_state += (err_count - err_before);")
                    L.append("        end")
                    L.append("    end")
                    L.append("")
            L.append("")
            muxed = []  # skip the group-level monitor below

        # Precompute, per muxed group, which (controller, ctrl lane) pairs are
        # actually routed through it -- validate() guarantees a ctrl lane's
        # drivers never span more than one group, so this is unambiguous.
        lane_group_of = {}
        for m in cfg.modes:
            for lane_idx in range(LC):
                cid, cl = cfg.mapping[m][lane_idx]
                g = cfg.group_of_lane(lane_idx)
                if not g.is_direct:
                    lane_group_of[(cid, cl)] = g.gid

        if muxed:
            L.append("    always @(dut.sel_tgt) begin")
            # dut.sel_tgt's very first transition (X -> its reset value) lands
            # at time 0, before controller/phy stimulus or resets have
            # actually propagated through the DUT -- everything downstream is
            # still X at that instant. Checking then would flag that normal
            # startup transient as a failure, not a real DUT defect, so skip
            # this trigger entirely and let the real checks start once
            # check_mode() is called later in the initial block's sequencing.
            L.append("        if ($time == 0) begin")
            L.append("            // skip: DUT hasn't come out of its startup X state yet")
            L.append("        end else begin")
            # Snapshot sel_tgt immediately (it's the signal that triggered this
            # block, already valid), then let a small delay pass before
            # checking anything downstream of it. phy_mac2phy/ctrlX_phy2mac
            # are combinational functions of sel_tgt computed through the
            # DUT's pipe_lane_data_mux chain (an always_comb feeding a separate
            # continuous assign) -- reading them in the very same trigger as
            # sel_tgt's own change races that propagation, with no guarantee
            # it has settled yet.
            #
            # The #1 delay can straddle a REAL subsequent transition, not just
            # the delta-cycle settling it's meant to wait out: each group's
            # sel_tgt bits are produced by independent per-branch synchronizers
            # clocked by that branch's own controller pclk (pipe_lane_sel_sync),
            # so with 3+ branches on unrelated clocks it's easy for the very
            # next branch's synchronizer to complete its non-overlap
            # handoff within that same 1ns -- e.g. a group cycling straight from
            # its highest bit back to its lowest one (mode wrap-around) can spend
            # only a couple ns in the all-zero gap before the incoming branch's
            # enable lands. If that happens, dut.sel_tgt has already moved past
            # the snapshot by the time we check, so the snapshot's "still in the
            # gap" expectation is stale -- re-read dut.sel_tgt after the delay
            # and only assert the safe-state expectation if the group is STILL
            # all-zero there; otherwise this trigger's gap already ended and the
            # next dut.sel_tgt edge (already guaranteed, since it just changed)
            # will re-enter this block and check the new state correctly.
            L.append("            lane_sel_t sel_snap;")
            L.append("            int unsigned err_before;")
            L.append("            sel_snap = dut.sel_tgt;")
            L.append("            #1;")
            L.append("            err_before = err_count;")
            for g in muxed:
                L.append(
                    f"            chk($onehot0(sel_snap.g{g.gid}), "
                    f'"sel_tgt.g{g.gid} not one-hot0 (>1 branch enabled)");'
                )
            L.append("")
            for g in muxed:
                L.append(
                    f"            if (sel_snap.g{g.gid} == '0 && dut.sel_tgt.g{g.gid} == '0) begin"
                )
                L.append(f"                foreach (G{g.gid}_LANES[i])")
                L.append(f"                    chk_m2p(phy_mac2phy[G{g.gid}_LANES[i]], SAFE_M2P,")
                L.append(
                    f'                        $sformatf("G{g.gid} lane%0d: sel==0 NOV gap", G{g.gid}_LANES[i]));'
                )
                for (cid, cl), gid in sorted(lane_group_of.items()):
                    if gid != g.gid:
                        continue
                    c = cfg.controllers[cid]
                    L.append(
                        f"                chk_p2m({c.lname}_phy2mac[{cl}], exp_safe_p2m,"
                    )
                    L.append(f'                    "G{g.gid} {c.name}[{cl}]: sel==0 NOV gap");')
                L.append("            end")
            L.append("            err_safe_state += (err_count - err_before);")
            L.append("        end")
            L.append("    end")
    else:
        L.append(
            "    // This topology is all direct connections; no NOV groups, nothing to monitor."
        )
    L.append("")

    # ---- check_mode: one task covering every per-mode test case
    # (m2p/reset/clocks/p2m/tie_off), each still counted separately via
    # chk()'s category argument. This used to be five separate tasks, one
    # per case, called in sequence from here -- but that structure
    # segfaulted verilator's own runtime on this file's actual scale (the
    # DUT's real port/struct width, not reproducible in a small isolated
    # test case); a single task, same shape this file used before this
    # test-case reporting was added, doesn't. The per-case PASS/FAIL
    # breakdown the categories give at the end doesn't need five separate
    # SV tasks to work -- chk()'s own category dispatch is what actually
    # provides it.
    if not dpr:
        # The contract lives here rather than in the generated RTL, which
        # stays free of simulation-only code. With combinational selects a
        # mode change may overlap two branches for a moment; that is only
        # harmless while the lanes changing hands are in reset.
        L.append("    //------------------------------------------------------------ mode-switch contract")
        L.append("    // Selects are combinational without DPR: mode may only change while every")
        L.append("    // lane that changes owner is in reset (old and new owner both hold rst_n low).")
        L.append(f"    logic [{mode_width(nm)-1}:0] mode_prev = '0;")
        L.append("    always @(mode) begin")
        L.append("        for (int lane_idx = 0; lane_idx < NL; lane_idx++)")
        L.append("            if (owner_of(mode_prev, lane_idx) != owner_of(mode, lane_idx))")
        L.append("                chk(ctrl_rst_n[owner_of(mode_prev, lane_idx)] === 1'b0 &&")
        L.append("                    ctrl_rst_n[owner_of(mode, lane_idx)] === 1'b0,")
        L.append(
            '                    $sformatf("mode %0d -> %0d moves lane%0d between controllers '
            'that are not both in reset",'
        )
        L.append("                              mode_prev, mode, lane_idx));")
        L.append("        mode_prev = mode;")
        L.append("    end")
        L.append("")
    L.append(
        "    //------------------------------------------------------------ steady-state data-routing check"
    )
    L.append("    task automatic check_mode(input int m);")
    L.append("        mac2phy_lane_t exp_m2p;")
    L.append("        phy2mac_lane_t exp_p2m;")
    L.append("        int cid, ctrl_lane;")
    L.append("        int unsigned err_before;")
    L.append("")
    L.append("        for (int lane_idx = 0; lane_idx < NL; lane_idx++) begin")
    L.append("            cid  = owner_of(m, lane_idx);")
    L.append("            ctrl_lane = ctrl_lane_of(m, lane_idx);")
    L.append("            exp_m2p = make_m2p(cid, ctrl_lane);")
    L.append("            err_before = err_count;")
    L.append("            chk_m2p(phy_mac2phy[lane_idx], exp_m2p,")
    L.append(
        '                $sformatf("mode%0d lane%0d: expected ctrl%0d lane%0d", m, lane_idx, cid, ctrl_lane));'
    )
    L.append("            err_m2p += (err_count - err_before);")
    L.append("")
    L.append("            err_before = err_count;")
    L.append("            chk(phy_rst_n[lane_idx] == ctrl_rst_n[cid],")
    L.append(
        '                $sformatf("mode%0d lane%0d: phy_rst_n=%0b does not follow owner ctrl%0d",'
    )
    L.append("                          m, lane_idx, phy_rst_n[lane_idx], cid));")
    L.append("            err_reset += (err_count - err_before);")
    if phy_input_mode:
        L.append("            err_before = err_count;")
        L.append("            chk(phy_perst_n[lane_idx] == ctrl_perst_n[cid],")
        L.append('                $sformatf("mode%0d lane%0d: perst_n does not follow owner ctrl%0d", m, lane_idx, cid));')
        L.append("            err_perst += (err_count - err_before);")
    L.append("")
    if phy_input_mode:
        _emit_clk_period_chk(
            L,
            12,
            "phy_pclk[lane_idx]",
            "CTRL_PERIOD_NS[cid]",
            '$sformatf("mode%0d lane%0d phy_pclk", m, lane_idx)',
        )
    else:
        L.append("            begin")
        L.append("                int src_lane;")
        L.append("                src_lane = ctrl_pclk_src_lane(m, cid);")
        L.append("                if (src_lane != -1)")
        _emit_clk_period_chk(
            L,
            20,
            "phy_pclk_in[lane_idx]",
            "PERIOD_NS[src_lane]",
            '$sformatf("mode%0d lane%0d phy_pclk_in", m, lane_idx)',
        )
        L.append("            end")
    L.append("        end")
    L.append("")
    if phy_input_mode:
        # rx_clk: one shallow pass over lanes (not nested inside the
        # per-controller/per-ctrl-lane data loop below) -- a blocking @(posedge
        # ...) inside that loop's double for-nesting (c, then p) segfaulted
        # verilator's own runtime; a single for-loop here, same shape as
        # the per-controller pclk check below, doesn't.
        L.append("        for (int lane_idx = 0; lane_idx < NL; lane_idx++) begin")
        L.append("            int cid, ctrl_lane;")
        L.append("            cid  = owner_of(m, lane_idx);")
        L.append("            ctrl_lane = ctrl_lane_of(m, lane_idx);")
        L.append("            case (cid)")
        for c in ctrls:
            L.append(f"                {c.id}: begin")
            _emit_clk_period_chk(
                L,
                20,
                f"{c.lname}_rx_clk[ctrl_lane]",
                "LANE_PERIOD_NS[lane_idx]",
                f'$sformatf("mode%0d {c.lname}_rx_clk[%0d]", m, ctrl_lane)',
            )
            L.append("                end")
        L.append("            endcase")
        L.append("        end")
        if dpr:
            L.append("        err_before = err_count;")
            L.append('        chk(dpr_rx_clk === \'0, $sformatf("mode%0d steady-state unused dpr_rx_clk should be gated off", m));')
            L.append("        err_clock += (err_count - err_before);")
        L.append("")
    if not phy_input_mode:
        L.append("        for (int c = 0; c < NC; c++) begin")
        L.append("            int src_lane;")
        L.append("            src_lane = ctrl_pclk_src_lane(m, c);")
        L.append("            if (src_lane != -1) begin")
        L.append("                case (c)")
        for c in ctrls:
            L.append(f"                    {c.id}: begin")
            _emit_clk_period_chk(
                L,
                24,
                f"{c.lname}_pclk",
                "PERIOD_NS[src_lane]",
                f'$sformatf("mode%0d {c.lname}_pclk", m)',
            )
            L.append("                    end")
        L.append("                endcase")
        L.append("            end")
        L.append("        end")
        L.append("")
    L.append("        for (int c = 0; c < NC; c++) begin")
    # Each controller's port array is declared at its own real max_width
    # (no padding), so this loop bound is per-controller too -- resolved
    # the same way got/exp_p2m are, via a case(c) since the ports
    # themselves are separately-named signals, not one indexable array.
    L.append("            int max_w;")
    L.append("            case (c)")
    for c in ctrls:
        L.append(f"                {c.id}: max_w = {c.max_width};")
    L.append("                default: max_w = 0;")
    L.append("            endcase")
    L.append("            for (int p = 0; p < max_w; p++) begin")
    L.append("                int src_lane;")
    L.append("                phy2mac_lane_t got;")
    if phy_input_mode:
        L.append("                logic rx_clk_bit;")
    L.append("                src_lane = -1;")
    L.append("                for (int lane_idx = 0; lane_idx < NL; lane_idx++)")
    L.append("                    if (owner_of(m, lane_idx) == c && ctrl_lane_of(m, lane_idx) == p) src_lane = lane_idx;")
    L.append("")
    L.append("                case (c)")
    for c in ctrls:
        if phy_input_mode:
            L.append(f"                    {c.id}: begin got = {c.lname}_phy2mac[p]; rx_clk_bit = {c.lname}_rx_clk[p]; end")
        else:
            L.append(f"                    {c.id}: got = {c.lname}_phy2mac[p];")
    L.append("                endcase")
    L.append("")
    L.append("                if (src_lane == -1) begin")
    # Both local variable declarations go at the top of this begin block
    # (SV allows declarations interspersed with statements, but some
    # tools' parsers don't support it -- putting declarations first is
    # compatible with more tools).
    L.append("                    phy2mac_lane_t exp_tie;")
    L.append("                    int active_base;")
    L.append("                    exp_tie = SAFE_P2M;")
    L.append("                    active_base = 0;")
    L.append("                    case (c)")
    bases = cfg.ctrl_pclk_cands()
    for controller in ctrls:
        L.append(f"                        {controller.id}: active_base = {bases[controller.id][0]};")
    L.append("                    endcase")

    # Dynamically assemble the expected value exp_tie (shares
    # Signal.tie_expr() with gen_data_p2m(), so the two tie_off checks
    # can't drift apart)
    p2m_signals = [s for s in cfg.signals if not s.is_m2p]
    for s in p2m_signals:
        L.append(
            f"                        exp_tie.{s.name} = "
            f"{s.tie_expr('phy_phy2mac[active_base]')};"
        )

    L.append("                    err_before = err_count;")
    L.append("                    chk_p2m(got, exp_tie,")
    L.append(
        '                        $sformatf("mode%0d ctrl%0d[%0d]: unmapped tie-off", m, c, p));'
    )
    if phy_input_mode:
        L.append("                    chk(rx_clk_bit === 1'b0,")
        L.append(
            '                        $sformatf("mode%0d ctrl%0d[%0d]: unused rx_clk should be gated off", m, c, p));'
        )
    L.append("                    err_tie_off += (err_count - err_before);")
    L.append("                end else begin")
    L.append("                    exp_p2m = make_p2m(src_lane);")
    if "phy_mac_phystatus" in sig_names:
        # make_p2m() alone always leaves phy_mac_phystatus at SAFE_P2M's
        # static value; the real phy_phy2mac stimulus (see the always_comb
        # above) overrides it per-lane from phy_phystatus_stim afterwards.
        # exp_p2m must replicate that same override, or this now-comprehensive
        # per-field check spuriously fails whenever phy_phystatus_stim[src_lane]
        # is toggled non-zero during a check_mode() call.
        L.append("                    exp_p2m.phy_mac_phystatus = phy_phystatus_stim[src_lane];")
    L.append("                    err_before = err_count;")
    L.append("                    chk_p2m(got, exp_p2m,")
    L.append(
        '                        $sformatf("mode%0d ctrl%0d[%0d]: expected lane%0d data", m, c, p, src_lane));'
    )
    L.append("                    err_p2m += (err_count - err_before);")
    L.append("                end")
    L.append("            end")
    L.append("        end")
    L.append("")
    L.append(
        '        $display("%0t: mode%0d checked (%0d cumulative errors)", $time, m, err_count);'
    )
    L.append("    endtask")
    L.append("")

    if phy_input_mode:
        # Exercise perst_n independently in every mode, without resetting the
        # clock/select machinery driven by ctrl_rst_n.
        L.append("    task automatic check_perst(input int m);")
        L.append("        int unsigned err_before;")
        L.append("        err_before = err_count;")
        L.append("        for (int c = 0; c < NC; c++) begin")
        L.append("            ctrl_perst_n[c] = 1'b0; #1;")
        L.append("            for (int lane_idx = 0; lane_idx < NL; lane_idx++) begin")
        L.append('                chk(phy_perst_n[lane_idx] == (owner_of(m, lane_idx) == c ? 1\'b0 : 1\'b1),')
        L.append('                    $sformatf("mode%0d lane%0d: ctrl%0d perst_n pulse routing", m, lane_idx, c));')
        L.append('                chk(phy_rst_n[lane_idx] == ctrl_rst_n[owner_of(m, lane_idx)], "perst_n must not change rst_n");')
        L.append("            end")
        L.append("            ctrl_perst_n[c] = 1'b1; #1;")
        L.append('            chk(phy_perst_n == \'1, "perst_n release must reach all owner lanes");')
        L.append("        end")
        L.append("        err_perst += (err_count - err_before);")
        L.append("    endtask")
        L.append("")

    if dpr:
        # DPR is idle by construction until this task actively drives
        # v_lane_mask -- one representative lane per group (a group's own
        # lowest lane), covering a direct (single real candidate) group,
        # a 2-candidate group, and an N-candidate group whenever the
        # config set has them, generalizing to any config instead of
        # hardcoding specific lane numbers.
        L.append(
            "    //------------------------------------------------------------ dpr test: DPR claims/releases a lane per group"
        )
        L.append("    task automatic check_dpr();")
        test_lanes = [g.lanes[0] for g in cfg.groups]
        L.append(f"        int test_lanes[{len(test_lanes)}] = '{{{', '.join(str(lane_idx) for lane_idx in test_lanes)}}};")
        L.append("        foreach (test_lanes[k]) begin")
        L.append("            automatic int lane_idx = test_lanes[k];")
        L.append("            automatic int oid = owner_of(mode, lane_idx);")
        L.append("            automatic int op = ctrl_lane_of(mode, lane_idx);")
        L.append("            automatic int unsigned err_before;")
        L.append("            v_lane_mask = '0;")
        L.append("            case (lane_idx)")
        for g in cfg.groups:
            mask = sum(1 << lane for lane in g.lanes)
            L.append(f"                {g.lanes[0]}: v_lane_mask = NL'({mask});")
        L.append("            endcase")
        L.append("            #SETTLE;")
        L.append("            err_before = err_count;")
        if phy_input_mode:
            L.append("            dpr_perst_n = 1'b0; #1;")
            L.append("            for (int lane = 0; lane < NL; lane++) begin")
            L.append('                chk(phy_perst_n[lane] == (v_lane_mask[lane] ? 1\'b0 : ctrl_perst_n[owner_of(mode, lane)]), "DPR perst_n override routing");')
            L.append('                chk(phy_rst_n[lane] == (v_lane_mask[lane] ? dpr_rst_n : ctrl_rst_n[owner_of(mode, lane)]), "DPR perst_n must not change rst_n");')
            L.append("            end")
            L.append("            dpr_perst_n = 1'b1; #1;")
            L.append('            chk(phy_perst_n == \'1, "DPR perst_n release");')
        L.append("            case (oid)")
        for c in ctrls:
            if phy_input_mode:
                L.append(f"                {c.id}: begin")
                L.append(f"                    chk_p2m({c.lname}_phy2mac[op], exp_safe_p2m,")
                L.append(
                    f'                        $sformatf("dpr claimed lane%0d: real owner {c.name}[%0d] should read SAFE_P2M", lane_idx, op));'
                )
                L.append(f"                    chk({c.lname}_rx_clk[op] === 1'b0,")
                L.append(
                    f'                        $sformatf("dpr claimed lane%0d: real owner {c.name}_rx_clk[%0d] should be gated off", lane_idx, op));'
                )
                L.append("                end")
            else:
                L.append(f"                {c.id}: chk_p2m({c.lname}_phy2mac[op], exp_safe_p2m,")
                L.append(
                    f'                    $sformatf("dpr claimed lane%0d: real owner {c.name}[%0d] should read SAFE_P2M", lane_idx, op));'
                )
        L.append("                default: ;")
        L.append("            endcase")
        L.append("            chk(dpr_phy2mac[lane_idx] == phy_phy2mac[lane_idx],")
        L.append(
            '                $sformatf("dpr claimed lane%0d: dpr_phy2mac should mirror live phy_phy2mac", lane_idx));'
        )
        if phy_input_mode:
            L.append("            for (int lane = 0; lane < NL; lane++) begin")
            L.append("                if (v_lane_mask[lane]) begin")
            L.append('                    chk_m2p(phy_mac2phy[lane], dpr_mac2phy[lane], "DPR TX route");')
            L.append('                    chk_p2m(dpr_phy2mac[lane], phy_phy2mac[lane], "DPR RX route");')
            _emit_clk_period_chk(L, 20, "phy_pclk[lane]", "DPR_PERIOD_NS", '"DPR PCLK"')
            _emit_clk_period_chk(L, 20, "dpr_rx_clk[lane]", "LANE_PERIOD_NS[lane]", '"DPR RXCLK"')
            L.append("                end else begin")
            L.append('                    chk(dpr_rx_clk[lane] === 1\'b0, "unowned DPR RXCLK is off");')
            L.append("                end")
            L.append("            end")
        L.append(
            '            $display("%0t: dpr claimed lane%0d (%0d cumulative errors)", $time, lane_idx, err_count);'
        )
        L.append("            v_lane_mask = '0;")
        L.append("            #SETTLE;")
        L.append("            chk(dpr_phy2mac[lane_idx] == exp_safe_p2m,")
        L.append(
            '                $sformatf("dpr released lane%0d: dpr_phy2mac should revert to tie", lane_idx));'
        )
        if phy_input_mode:
            L.append('            chk(dpr_rx_clk === \'0, "released DPR RXCLK is off");')
            L.append("            check_mode(mode);")
        L.append(
            '            $display("%0t: dpr released lane%0d (%0d cumulative errors)", $time, lane_idx, err_count);'
        )
        L.append("            err_dpr += (err_count - err_before);")
        L.append("        end")
        L.append("    endtask")
        L.append("")

    # ---- sequencing
    L.append("    //------------------------------------------------------------ sequencing")
    L.append("")
    # The watchdog below has to scale with SETTLE, not just be some fixed
    # number -- it needs to comfortably outlast every #SETTLE wait the
    # sequencing below actually does: 1 (initial reset) + (nm-1) mode
    # transitions + 2 for the non-adjacent jump (if nm>=2) + 2 per
    # controller for the reset-pulse checks + 2 per group for the dpr
    # test (claim + release), if --dpr. Without --dpr each mode switch is
    # three waits, not one (assert reset, switch, release -- see
    # switch_mode() below). 3x that (plus a fixed pad for the
    # small non-SETTLE delays: #100, #20 phystatus toggles, and
    # check_mode()'s own per-lane/per-controller clock-period checks,
    # which each block for a couple of clock edges) keeps this from
    # nuisance-timing-out just because SETTLE (or NC) changes later.
    invalid_modes = [m for m in range(1 << mode_width(nm)) if m not in cfg.modes]
    n_switches = (nm - 1) + (2 if nm >= 2 else 0) + (2 if invalid_modes else 0)
    n_settle_waits = (
        1 + n_switches * (1 if dpr else 3) + 2 * NC + (2 * len(cfg.groups) if dpr else 0)
    )

    def switch_mode(old, new, *, drive_mode=None):
        """Emit one mode change the way the generated design allows it.

        With --dpr the selects are synchronized (non-overlap), so mode moves
        on live lanes and the NOV monitors above see the handoff. Without it
        they are combinational: every controller that gains or loses a lane
        is held in reset across the change, which is the usage contract the
        mode-switch monitor above checks.
        """
        target = new if drive_mode is None else drive_mode
        moved = sorted({
            cid for g in cfg.groups if g.owners[old] != g.owners[new]
            for cid in (g.owners[old], g.owners[new])
        })
        if dpr or not moved:
            return [f"        mode = {target}; #SETTLE;"]
        held = sum(1 << cid for cid in moved)
        names = ", ".join(cfg.controllers[cid].name for cid in moved)
        return [
            f"        // mode {old} -> {target}: hold {names} in reset across the switch",
            f"        ctrl_rst_n = ~{NC}'b{held:0{NC}b}; #SETTLE;",
            f"        mode = {target}; #SETTLE;",
            "        ctrl_rst_n = '1; #SETTLE;",
        ]

    watchdog_ns = n_settle_waits * settle * 3 + 10000
    L.append("    initial begin")
    L.append("`ifdef DUMP_FSDB")
    L.append('        $fsdbDumpfile("waves.fsdb");')
    L.append('        $fsdbDumpvars(0, tb_pipe_lane_mapper, "+all");')
    L.append("`else")
    L.append('        $dumpfile("waves.vcd");')
    L.append("        $dumpvars(0, tb_pipe_lane_mapper);")
    L.append("`endif")
    L.append("")
    L.append("        ctrl_rst_n = '0;")
    if phy_input_mode:
        L.append("        ctrl_perst_n = '0;")
    if dpr:
        L.append("        dpr_rst_n = 0;")
    L.append("        mode = '0;")
    L.append("        #100;")
    L.append("        ctrl_rst_n = '1;")
    if phy_input_mode:
        L.append("        ctrl_perst_n = '1;")
    if dpr:
        L.append("        dpr_rst_n = 1;")
    L.append("        #SETTLE;")
    L.append("")
    for i, m in enumerate(cfg.modes):
        L.append(f"        check_mode({m});")
        if phy_input_mode:
            L.append(f"        check_perst({m});")
        L.append(
            "        // toggle physical lane 0's phystatus and dynamically verify it's followed correctly"
        )
        L.append("        phy_phystatus_stim[0] = 1'b1; #20;")
        L.append(f"        check_mode({m});")
        L.append("        phy_phystatus_stim[0] = 1'b0; #20;")
        L.append(f"        check_mode({m});")
        if i < len(cfg.modes) - 1:
            L += switch_mode(m, cfg.modes[i + 1])
    # Switch back after the last mode, to exercise a non-adjacent jump
    if nm >= 2:
        L.append("")
        L.append("        // non-adjacent jump")
        L += switch_mode(cfg.modes[-1], cfg.modes[0])
        L.append(f"        check_mode({cfg.modes[0]});")
        L += switch_mode(cfg.modes[0], cfg.modes[-1])
        L.append(f"        check_mode({cfg.modes[-1]});")
    if invalid_modes:
        invalid_m = invalid_modes[-1]
        L.append("")
        L.append(f"        // invalid mode encoding {invalid_m}: verify fallback to default mode {default_mode}")
        L += switch_mode(cfg.modes[-1], default_mode, drive_mode=invalid_m)
        L.append(f"        check_mode({default_mode});")
        if phy_input_mode:
            L.append(f"        check_perst({default_mode});")
        L += switch_mode(default_mode, cfg.modes[-1])
        L.append(f"        check_mode({cfg.modes[-1]});")
    L.append("")

    # ---- reset pulse checks (last mode)
    last_m = cfg.modes[-1]
    L.append(f"        // reset pulse checks in mode{last_m}")
    L.append(
        "        // pulse each controller: its owner lanes' phy_rst_n should follow low,"
        " non-owner lanes stay high."
    )
    for c in ctrls:
        L.append(f"        ctrl_rst_n[{c.id}] = 1'b0; #SETTLE;")
        L.append("        begin")
        L.append("            int unsigned err_before;")
        L.append("            err_before = err_count;")
        L.append("            for (int lane_idx = 0; lane_idx < NL; lane_idx++) begin")
        L.append("                bit expect_low;")
        L.append(f"                expect_low = (owner_of({last_m}, lane_idx) == {c.id});")
        L.append('                chk(phy_rst_n[lane_idx] == (expect_low ? 1\'b0 : 1\'b1),')
        L.append(
            f'                    $sformatf("mode{last_m} lane%0d: ctrl_rst_n[{c.id}]=0 pulse, '
            f"expected phy_rst_n=%0b\", lane_idx, expect_low ? 1'b0 : 1'b1));"
        )
        if phy_input_mode:
            L.append('                chk(phy_perst_n[lane_idx] == ctrl_perst_n[owner_of(mode, lane_idx)], "rst_n must not change perst_n");')
        L.append("            end")
        L.append("            err_reset += (err_count - err_before);")
        L.append("        end")
        L.append(
            f'        $display("%0t: ctrl_rst_n[{c.id}] pulse checked (%0d cumulative errors)", '
            f"$time, err_count);"
        )
        L.append(f"        ctrl_rst_n[{c.id}] = 1'b1; #SETTLE;")
        L.append(f"        check_mode({last_m});")
    L.append("")
    if dpr:
        L.append(f"        // dpr test, in mode{last_m}")
        L.append("        check_dpr();")
        L.append("")

    L.append('        $display("=== test case summary ===");')
    for name in case_names:
        L.append(
            f'        $display("  {name:<10}: %s (%0d errors)", '
            f'err_{name} == 0 ? "PASS" : "FAIL", err_{name});'
        )
    L.append('        if (err_count == 0) $display("TB_RESULT: PASS");')
    L.append('        else                 $display("TB_RESULT: FAIL (%0d errors)", err_count);')
    L.append("        $finish;")
    L.append("    end")
    L.append("")
    L.append("    initial begin")
    L.append(f"        #{watchdog_ns};")
    L.append('        $error("TB_RESULT: FAIL (timeout, simulation did not finish)");')
    L.append("        $finish;")
    L.append("    end")
    L.append("")
    L.append("endmodule")
    return "\n".join(L) + "\n"
