"""
PIPE Lane Mapper -- config parsing, validation, and topology analysis.

Reads the three CSVs (controllers.csv, pipe_signals.csv, lane_mapping.csv)
and produces the domain model + analysis results consumed by both
generators: plm.core.generator.rtl and plm.core.generator.tb.
"""

import csv
import copy
from dataclasses import dataclass
import io
from pathlib import Path
import re


_SV_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")
# SystemVerilog keywords; spelling is case-sensitive, as in the language.
_SV_KEYWORDS = frozenset("""
    accept_on alias always always_comb always_ff always_latch and assert assign
    assume automatic before begin bind bins binsof bit break buf bufif0 bufif1
    byte case casex casez cell chandle checker class clocking cmos config const
    constraint context continue cover covergroup coverpoint cross deassign
    default defparam design disable dist do edge else end endcase endchecker
    endclass endclocking endconfig endfunction endgenerate endgroup endinterface
    endmodule endpackage endprimitive endprogram endproperty endsequence
    endspecify endtable endtask enum event eventually expect export extends
    extern final first_match for force foreach forever fork forkjoin function
    generate genvar global highz0 highz1 if iff ifnone ignore_bins illegal_bins
    implements implies import incdir include initial inout input inside instance
    int integer interconnect interface intersect join join_any join_none large
    let liblist library local localparam logic longint macromodule matches medium
    modport module nand negedge nettype new nexttime nmos nor noshowcancelled not
    notif0 notif1 null or output package packed parameter pmos posedge primitive
    priority program property protected pull0 pull1 pulldown pullup
    pulsestyle_ondetect pulsestyle_onevent pure rand randc randcase randsequence
    rcmos real realtime ref reg reject_on release repeat restrict return rnmos
    rpmos rtran rtranif0 rtranif1 s_always s_eventually s_nexttime s_until
    s_until_with scalared sequence shortint shortreal showcancelled signed small
    soft solve specify specparam static string strong strong0 strong1 struct super
    supply0 supply1 sync_accept_on sync_reject_on table tagged task this throughout
    time timeprecision timeunit tran tranif0 tranif1 tri tri0 tri1 triand trior
    trireg type typedef union unique unique0 unsigned until until_with untyped use
    uwire var vectored virtual void wait wait_order wand weak weak0 weak1 while
    wildcard wire with within wor xnor xor
""".split())


def is_sv_identifier(value):
    """Return whether value is a legal, non-keyword SystemVerilog identifier."""
    text = str(value or "")
    return bool(_SV_IDENTIFIER_RE.fullmatch(text)) and text not in _SV_KEYWORDS


def _require_sv_identifier(value, what):
    """Reject names that would make the generated SystemVerilog invalid."""
    if not is_sv_identifier(value):
        raise ValueError(
            f"{what}='{value}' is not a legal SystemVerilog identifier "
            "(use letters, digits, '_' or '$', do not start with a digit, "
            "and do not use a SystemVerilog keyword)"
        )


_DECIMAL_RE = re.compile(r"-?[0-9]+")


def _decimal_int(value):
    """Parse a plain ASCII decimal integer.

    int() alone also accepts digit-group underscores ("0_4"), a leading "+"
    and non-ASCII digits, none of which belong in these CSVs.
    """
    text = str(value).strip()
    if not _DECIMAL_RE.fullmatch(text):
        raise ValueError(f"'{text}' is not a decimal integer")
    return int(text)


_LITERAL_RE = re.compile(r"-?(?:0[xX][0-9a-fA-F]+|0[bB][01]+|0[oO][0-7]+|[0-9]+)")


def _literal_int(value):
    """Parse a decimal or 0x/0b/0o-prefixed integer, without int()'s extras
    (digit-group underscores, a leading "+", non-ASCII digits)."""
    text = str(value).strip()
    if not _LITERAL_RE.fullmatch(text):
        raise ValueError(f"'{text}' is not an integer literal (e.g. 0, 1, 0x50)")
    base = 0 if text.lstrip("-").lower().startswith(("0x", "0b", "0o")) else 10
    return int(text, base)


def _strip_dict(row):
    """Uniformly strip whitespace (including invisible chars) from a
    DictReader row.

    Strips every key and every string value. That way downstream parsing
    doesn't have to worry about whitespace on its own. Keys are kept even
    when their value is empty -- the callers rely on seeing an empty cell so
    they can report it as missing, rather than as an absent column.
    """
    out = {}
    for k, v in (row or {}).items():
        if k is not None:
            k = k.strip()
        if isinstance(v, str):
            v = v.strip()
        out[k] = v
    return out


def _stripped(reader):
    """Wrap a DictReader, stripping each row as it's read."""
    for r in reader:
        yield _strip_dict(r)


def _csv_reader(stream, path, error_type=ValueError):
    """Normalize and validate headers for both core and editor readers."""
    reader = csv.DictReader(stream)
    reader.fieldnames = [name.strip() if name else name for name in (reader.fieldnames or [])]
    if len(reader.fieldnames) != len(set(reader.fieldnames)):
        raise error_type(f"{path}: header contains duplicate column names")
    return reader


# ---------------------------------------------------------------- data model


class Controller:
    def __init__(self, ctrl_id, name, max_width):
        self.id = _decimal_int(ctrl_id)
        self.name = str(name).strip()
        self.max_width = _decimal_int(max_width)

    @property
    def lname(self):
        return self.name.lower()


class Signal:
    """safe_state: the value this signal should present when it has "no
    owner".

    pipe_lane_data_mux uses it for polarity normalization (XOR with SAFE going in,
    XOR with SAFE coming out), so that when sel is all-zero (the handoff
    window) the output naturally lands on the safe state. Getting this
    wrong means sending PHY / the controller a meaningful-looking fake
    command during the handoff window (e.g. txelecidle should be 1).

    Every signal in the table goes through NOV (the synchronized sel).
    Reset (phy_rst_n / ctrl_rst_n) and SerDes-only MAC->PHY reset
    (phy_perst_n / ctrl_perst_n) are separate ports, outside this table.

    signal_type: "perlane" (default sense of everything in this table --
    each of a controller's own lanes carries its own independent value) or
    "shared" (this controller drives one MAC-to-PHY value across all of its
    own lanes -- e.g. Rate/PowerDown in the real PIPE spec, which a
    controller changes for its whole link at once, never per-lane). PHY-to-MAC
    signals are always per-lane and may not be declared shared. This is
    purely a pipe_lane_mapper_connection.sv wrapper concern: the mapper
    core still treats every signal as a per-lane struct field regardless,
    since which controller owns a given PHY lane still varies by mode --
    "shared" only lets the connection wrapper collapse a controller's own
    max_width copies down to one scalar port, not the PHY side.
    """

    def __init__(self, name, signal_type, direction, width, safe_state, tie_off):
        self.name = str(name).strip()
        self.signal_type = str(signal_type).strip().lower()  # perlane | shared
        self.direction = str(direction).strip()  # mac2phy | phy2mac
        self.width = _decimal_int(width)
        ss = str(safe_state).strip()
        self.safe_state = _literal_int(ss) if ss else 0
        self.tie_off = str(tie_off).strip().lower()
        if self.tie_off == "lane0":
            self.tie_value = None
        else:
            # Plain decimal ("0", "1") or a prefixed literal ("0x50",
            # "0b101"), see _literal_int(). This is
            # deliberately more general than just 0/1 -- some phy2mac
            # signals need to tie to a specific non-boolean idle pattern
            # (e.g. a messagebus idle code), not just all-zero/all-one.
            try:
                self.tie_value = _literal_int(self.tie_off)
            except ValueError as e:
                raise ValueError(
                    f"tie_off must be 'lane0' or an integer literal "
                    f"(e.g. 0, 1, 0x50), got '{self.tie_off}'"
                ) from e
            if not (0 <= self.tie_value < (1 << self.width)):
                raise ValueError(
                    f"tie_off value {self.tie_value} is out of range for " f"width={self.width}"
                )

    @property
    def is_m2p(self):
        return self.direction == "mac2phy"

    @property
    def is_shared(self):
        return self.signal_type == "shared"

    @property
    def tie_is_zero(self):
        """True when this signal's tie value is a static, all-zero literal
        -- gen_data_p2m() skips emitting these explicitly and relies on the
        surrounding struct literal's `default: '0` instead."""
        return self.tie_off != "lane0" and self.tie_value == 0

    def sv_literal(self, val):
        if self.width == 1:
            return f"1'b{val}"
        hex_digits = (self.width + 3) // 4
        return f"{self.width}'h{val:0{hex_digits}X}"

    def tie_expr(self, base_lane_expr):
        """Compute the SV expression for what this signal should tie to
        when it has "no owner", per tie_off semantics.

        base_lane_expr: an SV expression referencing the base lane's
        phy2mac port (e.g. "phy_phy2mac[4]" or "phy_phy2mac[active_base]");
        pass None when no base lane is available in the current context --
        tie_off=="lane0" then falls back to "'0".

        The RTL generator (gen_data_p2m) and the tb generator (gen_tb) each
        call this with a different base_lane_expr, but tie_off semantics
        should only be defined in this one place -- otherwise we risk the
        same class of bug as the earlier pipe_lane_data_mux SAFE-parameter issue,
        where two separate checks quietly drifted apart.
        """
        if self.tie_off == "lane0":
            return f"{base_lane_expr}.{self.name}" if base_lane_expr is not None else "'0"
        return self.sv_literal(self.tie_value)


class LaneGroup:
    """A set of lanes that all share the exact same owner sequence.

    Groups are derived automatically: a lane's owner sequence across all
    modes is used as its signature, and lanes with the same signature are
    bucketed together. Lanes in the same group always change owner together,
    so they share one tgt bit, one NOV, and one en group -- this is the main
    payoff versus handling lanes individually (a config's NOV count is one
    per group, not one per lane).
    """

    def __init__(self, gid, lanes, owners_by_mode):
        self.gid = gid
        self.lanes = lanes  # list of phy lanes
        self.owners = owners_by_mode  # {mode: ctrl_id}
        self.cands = sorted(set(owners_by_mode.values()))  # candidate ctrl_ids

    @property
    def n(self):
        return len(self.cands)

    @property
    def is_direct(self):
        return self.n == 1

    def branch_of(self, ctrl_id):
        return self.cands.index(ctrl_id)


@dataclass(frozen=True)
class TopologyIndexes:
    """Derived facts for one mapping snapshot, including invalid controller IDs."""

    groups: object
    lane_groups: object
    pclk_sources: object
    pclk_candidates: object
    minimum_widths: object


# ---------------------------------------------------------------- parsing


class Config:
    def __init__(self, cfg_dir, *, file_contents=None):
        d = Path(cfg_dir)
        self.dir = d
        file_contents = file_contents or {}
        self.controllers = self._load_ctrl(
            d / "controllers.csv", file_contents.get("controllers.csv")
        )
        self.signals = self._load_sig(
            d / "pipe_signals.csv", file_contents.get("pipe_signals.csv")
        )
        self.modes, self.lane_count, self.mapping = self._load_map(
            d / "lane_mapping.csv", file_contents.get("lane_mapping.csv")
        )
        self.num_ctrl = max(self.controllers) + 1
        self.groups = self._build_groups()

    @staticmethod
    def _open_csv(path, content):
        # utf-8-sig: Excel's "CSV UTF-8" export prepends a BOM, which would
        # otherwise become part of the first header name.
        if content is None:
            return Path(path).open(newline="", encoding="utf-8-sig")
        return io.StringIO(content.decode("utf-8-sig"), newline="")

    # -- controllers.csv
    @staticmethod
    def _load_ctrl(path, content=None):
        out = {}
        seen_names = {}
        with Config._open_csv(path, content) as f:
            rows = enumerate(_stripped(_csv_reader(f, path, SystemExit)), start=2)
            for i, r in rows:
                if r.get(None):
                    raise SystemExit(f"{path} line {i}: row has more fields than the header")
                for col in ("ctrl_id", "ctrl_name", "max_width"):
                    if col not in r or not (r[col] or "").strip():
                        raise SystemExit(f"{path} line {i}: missing {col}")
                try:
                    c = Controller(r["ctrl_id"], r["ctrl_name"], r["max_width"])
                    _require_sv_identifier(c.name, "ctrl_name")
                except ValueError as e:
                    raise SystemExit(f"{path} line {i}: controller attribute validation failed, {e}") from e
                if c.id < 0:
                    raise SystemExit(f"{path} line {i}: ctrl_id must be >= 0")
                if c.max_width < 1:
                    raise SystemExit(f"{path} line {i}: max_width must be >= 1")
                if c.id in out:
                    raise SystemExit(f"{path} line {i}: duplicate ctrl_id {c.id}")
                # Controller names are lower-cased in generated signal names,
                # so CtrlA and ctrla collide even though SV itself is
                # case-sensitive.
                if c.lname in seen_names:
                    raise SystemExit(
                        f"{path} line {i}: ctrl_name {c.name!r} collides with "
                        f"{seen_names[c.lname]!r} after lower-case normalization"
                    )
                seen_names[c.lname] = c.name
                out[c.id] = c
        if not out:
            raise SystemExit(f"{path}: no controllers defined")
        expected = list(range(len(out)))
        if sorted(out) != expected:
            raise SystemExit(
                f"{path}: ctrl_id values must be contiguous starting at 0; "
                f"found {sorted(out)}, expected {expected}"
            )
        return out

    # -- pipe_signals.csv
    @staticmethod
    def _load_sig(path, content=None):
        out = []
        seen = set()
        with Config._open_csv(path, content) as f:
            rows = enumerate(_stripped(_csv_reader(f, path, SystemExit)), start=2)
            for i, r in rows:
                if r.get(None):
                    raise SystemExit(f"{path} line {i}: row has more fields than the header")
                for col in ("signal_name", "signal_type", "direction", "width", "safe_state", "tie_off"):
                    if col not in r or not (r[col] or "").strip():
                        raise SystemExit(f"{path} line {i}: missing {col}")
                name = r["signal_name"]
                try:
                    _require_sv_identifier(name, "signal_name")
                except ValueError as e:
                    raise SystemExit(f"{path} line {i}: {e}") from e
                if name in seen:
                    raise SystemExit(f"{path} line {i}: signal {name} defined twice")
                seen.add(name)
                st = r["signal_type"].strip().lower()
                if st not in ("perlane", "shared"):
                    raise SystemExit(
                        f"{path} line {i}: signal_type='{r['signal_type']}' is invalid, "
                        f"must be perlane or shared (case-insensitive)"
                    )
                d = r["direction"]
                if d not in ("mac2phy", "phy2mac"):
                    raise SystemExit(
                        f"{path} line {i}: direction='{d}' is invalid, must be mac2phy or phy2mac"
                    )
                if d == "phy2mac" and st == "shared":
                    raise SystemExit(
                        f"{path} line {i}: phy2mac signals must use "
                        "signal_type=perlane; shared is only valid for mac2phy"
                    )
                try:
                    s = Signal(name, st, d, r["width"], r["safe_state"], r["tie_off"])
                except ValueError as e:
                    raise SystemExit(f"{path} line {i}: signal attribute validation failed, {e}") from e
                if s.width < 1:
                    raise SystemExit(f"{path} line {i}: width must be >= 1")
                if not (0 <= s.safe_state < (1 << s.width)):
                    raise SystemExit(
                        f"{path} line {i}: signal {name} has safe_state="
                        f"{s.safe_state}, out of range for width={s.width}"
                    )
                out.append(s)
        if not out:
            raise SystemExit(f"{path}: no signals defined")
        for direction in ("mac2phy", "phy2mac"):
            if not any(signal.direction == direction for signal in out):
                raise SystemExit(
                    f"{path}: direction {direction} requires at least one signal"
                )
        return out

    # -- lane_mapping.csv
    @staticmethod
    def _load_map(path, content=None):
        with Config._open_csv(path, content) as f:
            rd = _csv_reader(f, path, SystemExit)
            if not rd.fieldnames:
                raise SystemExit(f"{path}: file is empty")
            # Strip the header: users sometimes accidentally add spaces to
            # column names.
            rd.fieldnames = [f.strip() if f else f for f in rd.fieldnames]
            if "mode" not in rd.fieldnames:
                raise SystemExit(f"{path}: header is missing the mode column")
            cols = [c for c in rd.fieldnames if c != "mode"]
            if not cols:
                raise SystemExit(f"{path}: header has no lane columns besides mode")
            lane_count = len(cols)
            expected_cols = [f"lane{i}" for i in range(lane_count)]
            if cols != expected_cols:
                raise SystemExit(
                    f"{path}: lane columns must be exactly "
                    f"{', '.join(expected_cols)}; found {', '.join(cols)}"
                )

            modes, mapping = [], {}
            for i, r in enumerate(_stripped(rd), start=2):
                # DictReader stuffs columns beyond the header into the None
                # key. The typical scenario is copying from another config
                # and forgetting to widen the header (an 8-lane template
                # edited into 16 lanes) -- the extra data would silently
                # get dropped, producing RTL with "half the lanes missing".
                # This must be caught.
                extra = r.get(None)
                if extra:
                    raise SystemExit(
                        f"{path} line {i}: row has {lane_count + len(extra)} lanes, "
                        f"but the header only defines {lane_count} "
                        f"({cols[0]}..{cols[-1]}).\n"
                        f"  extra: {', '.join(extra)}\n"
                        f"  Please extend the header to lane{lane_count + len(extra) - 1}."
                    )
                miss = [c for c in cols if r.get(c) is None]
                if miss:
                    raise SystemExit(f"{path} line {i}: missing {', '.join(miss)}")

                mv = r["mode"] or ""
                if not mv:
                    raise SystemExit(f"{path} line {i}: mode is empty")
                try:
                    m = _decimal_int(mv)
                except ValueError as e:
                    raise SystemExit(f"{path} line {i}: mode='{mv}' is not an integer") from e
                if m in mapping:
                    raise SystemExit(f"{path} line {i}: mode {m} defined twice")

                per = {}
                for idx, col in enumerate(cols):
                    cell = r[col]
                    if not cell:
                        raise SystemExit(
                            f"{path} line {i} {col}: cell is empty. "
                            f"Every phy lane must have an owner in every mode."
                        )
                    if cell.count("-") != 1:
                        raise SystemExit(
                            f"{path} line {i} {col}: '{cell}' has the wrong format, "
                            f"expected ctrl_id-ctrl_lane (e.g. 0-5)"
                        )
                    a, b = cell.split("-")
                    try:
                        per[idx] = (_decimal_int(a), _decimal_int(b))
                    except ValueError as e:
                        raise SystemExit(f"{path} line {i} {col}: '{cell}' contains a non-integer") from e
                    if per[idx][0] < 0 or per[idx][1] < 0:
                        raise SystemExit(
                            f"{path} line {i} {col}: controller id and lane index must be >= 0"
                        )
                modes.append(m)
                mapping[m] = per

        if not mapping:
            raise SystemExit(f"{path}: no mode data rows")
        return sorted(modes), lane_count, mapping

    # ------------------------------------------------------------ grouping

    def _build_groups(self):
        """Group lanes by their "owner sequence across modes"."""
        sig = {}
        for lane_idx in range(self.lane_count):
            sig[lane_idx] = tuple(self.mapping[m][lane_idx][0] for m in self.modes)
        buckets = {}
        for lane_idx in range(self.lane_count):
            buckets.setdefault(sig[lane_idx], []).append(lane_idx)
        groups = []
        for gid, (s, lanes) in enumerate(sorted(buckets.items(), key=lambda kv: kv[1][0])):
            owners = {m: s[i] for i, m in enumerate(self.modes)}
            groups.append(LaneGroup(gid, lanes, owners))
        return groups

    def group_of_lane(self, lane):
        return self.topology_indexes().lane_groups[lane]

    def topology_indexes(self):
        """Rebuild derived facts from the current mutable Config.

        Config's public tables support editor mutations, so ordinary Configs
        never retain a topology cache between operations. Validation and reports
        each share one index within their operation; GenerationPlan owns a
        detached snapshot and reuses its index for that generation's lifetime.
        """
        groups = self._build_groups()
        self.groups = groups
        self.num_ctrl = max(self.controllers) + 1
        lane_groups = {lane: group for group in groups for lane in group.lanes}
        sources = {cid: dict.fromkeys(self.modes) for cid in self.controllers}
        widths = {cid: dict.fromkeys(self.modes, 0) for cid in self.controllers}
        for mode in self.modes:
            for lane in range(self.lane_count):
                cid, _ = self.mapping[mode][lane]
                # Undefined IDs remain in mapping/groups for validation to
                # diagnose, but must not create fictitious controller clocks.
                if cid in sources:
                    if sources[cid][mode] is None:
                        sources[cid][mode] = lane
                    widths[cid][mode] += 1
        candidates = {
            cid: sorted({lane for lane in per.values() if lane is not None})
            for cid, per in sources.items()
        }
        minimum_widths = {}
        for cid, per in widths.items():
            active_widths = [width for width in per.values() if width]
            if active_widths:
                minimum_widths[cid] = min(active_widths)
        return TopologyIndexes(groups, lane_groups, sources, candidates, minimum_widths)

    def snapshot(self):
        """Detach generation inputs from the editor's mutable configuration."""
        return copy.deepcopy(self)

    # ------------------------------------------------------------ pclk

    def ctrl_pclk_src(self):
        """ctrl_pclk_src[ctrl_id][mode] = the lowest-numbered phy lane in
        that controller's group, for that mode.

        A controller always uses the pclk of the lowest-numbered lane in
        its group. None means it wasn't assigned any lane in that mode --
        in that case the clock mux holds its previous selection; it can
        never select nothing, or the lane enables hanging off that domain
        would stall.
        """
        return self.topology_indexes().pclk_sources

    def ctrl_pclk_cands(self):
        return self.topology_indexes().pclk_candidates

    # ------------------------------------------------------------ validation

    def generated_name_errors(self, pclk_mode="pclk_as_phy_output", dpr=False):
        """Check names after flattening, including fixed ports and internal nets.

        Each diagnostic carries (message, table, row, column) so the editor
        can highlight the input that introduced a collision.
        """
        phy_input = pclk_mode == "pclk_as_phy_input"
        clocks = ("rx_clk", "phy_pclk") if phy_input else ("phy_pclk_out", "phy_pclk_in")
        top = dict.fromkeys((
            "mode", "phy_rst_n", "phy_mac2phy", "phy_phy2mac", "ctrl_rst_n",
            "sel_tgt", "dec_tgt", "u_sel_gen", "u_clk_router", "u_rst_mux",
            "u_data_m2p", "u_data_p2m", *clocks,
        ), "a reserved port or net")
        if not phy_input:
            top["ctrl_pclk"] = "a reserved net"
        wrapper = dict.fromkeys((
            "mode", "phy_rst_n", "w_phy_mac2phy", "w_phy_phy2mac",
            "u_pipe_lane_mapper", *clocks,
        ), "a reserved port or net")
        if phy_input:
            top.update(dict.fromkeys(("phy_perst_n", "ctrl_perst_n"), "a reserved port or net"))
            wrapper["phy_perst_n"] = "a reserved port"
        if dpr:
            for name in ("v_lane_mask", "dpr_rst_n", "dpr_pclk", "dpr_mac2phy", "dpr_phy2mac"):
                top[name] = "a DPR port"
            for name in ("v_lane_mask", "dpr_rst_n", "dpr_pclk", "w_dpr_mac2phy", "w_dpr_phy2mac"):
                wrapper[name] = "a DPR port or net"
            if phy_input:
                top["dpr_rx_clk"] = wrapper["dpr_rx_clk"] = "a DPR port"
                top["dpr_perst_n"] = wrapper["dpr_perst_n"] = "a DPR port"
        errors = {}

        def add(scope, module, name, table, row, column):
            if name in scope:
                errors.setdefault((table, row, column), (
                    f"generated identifier {name!r} in {module} collides with {scope[name]}",
                    table, row, column,
                ))
            else:
                scope[name] = f"{table} row {row + 1} ({column})"

        for row, signal in enumerate(self.signals):
            add(wrapper, "pipe_lane_mapper_connection", f"phy_{signal.name}",
                "signals", row, "signal_name")
            if dpr:
                add(wrapper, "pipe_lane_mapper_connection", f"dpr_{signal.name}",
                    "signals", row, "signal_name")
        for row, controller in enumerate(self.controllers.values()):
            suffixes = ("rst_n", "mac2phy", "phy2mac", "pclk")
            if phy_input:
                suffixes += ("rx_clk", "perst_n")
            for suffix in suffixes:
                add(top, "pipe_lane_mapper", f"{controller.lname}_{suffix}",
                    "controllers", row, "ctrl_name")
            for suffix in (("rst_n", "perst_n", "pclk", "rx_clk") if phy_input else ("rst_n", "pclk")):
                add(wrapper, "pipe_lane_mapper_connection", f"{controller.lname}_{suffix}",
                    "controllers", row, "ctrl_name")
            for suffix in ("mac2phy", "phy2mac"):
                add(wrapper, "pipe_lane_mapper_connection", f"w_{controller.lname}_{suffix}",
                    "controllers", row, "ctrl_name")
            for index, signal in enumerate(self.signals):
                add(wrapper, "pipe_lane_mapper_connection", f"{controller.lname}_{signal.name}",
                    "signals", index, "signal_name")
        return list(errors.values())

    def validate(self, *, _topology=None):
        err = []
        topology = _topology if _topology is not None else self.topology_indexes()
        cp = topology.pclk_sources

        # The mode port is declared with width $clog2(NM), where
        # NM is the count of distinct modes. If the mode values
        # aren't a contiguous range starting at 0, the width gets computed
        # from "count" rather than "max value + 1", and some mode values
        # would fall outside the port's width -- those case branches could
        # never be selected in hardware.
        expect = set(range(len(self.modes)))
        actual = set(self.modes)
        if actual != expect:
            err.append(
                f"mode values must be a contiguous range starting at 0, "
                f"currently {sorted(actual)}. The decoder's mode port is "
                f"declared with width $clog2(mode count); non-contiguous "
                f"values or a range not starting at 0 will leave some mode "
                f"branches unreachable in hardware."
            )

        # A controller's max_width can never actually be reached if it
        # exceeds the total PHY lane count -- there simply aren't enough
        # lanes in existence to assign it, in any mode, regardless of how
        # lane_mapping.csv is filled in. This is a config authoring
        # mistake, not something that should silently generate a
        # controller whose declared capability is structurally impossible.
        for cid, c in self.controllers.items():
            if c.max_width > self.lane_count:
                err.append(
                    f"{c.name}: max_width={c.max_width} exceeds the total PHY "
                    f"lane count ({self.lane_count}) declared in "
                    f"lane_mapping.csv. No mode can ever assign it that many "
                    f"lanes -- max_width can be at most {self.lane_count}."
                )

        for m in self.modes:
            seen = {}
            for lane_idx in range(self.lane_count):
                cid, cl = self.mapping[m][lane_idx]
                if cid not in self.controllers:
                    err.append(f"[mode {m}] lane{lane_idx}: undefined ctrl_id={cid}")
                    continue
                c = self.controllers[cid]
                if cl >= c.max_width:
                    err.append(
                        f"[mode {m}] lane{lane_idx} -> {c.name}[{cl}] " f"exceeds max_width={c.max_width}"
                    )
                key = (cid, cl)
                if key in seen:
                    err.append(
                        f"[mode {m}] {self.controllers[cid].name}[{cl}] "
                        f"is driven by both lane{seen[key]} and lane{lane_idx}"
                    )
                seen[key] = lane_idx

        # Every driving source for a given controller lane must come from
        # the same group. Otherwise that lane's convergence mux would have
        # sel bits coming from independent NOVs in different groups -- each
        # converges on its own with no interlock between them, and they
        # could briefly both be 1 at once, causing the two data paths to be
        # OR'd together. Cross-group interlocking is too expensive to
        # implement, so this is constrained at the topology level instead.
        lane_groups_of = {}
        for m in self.modes:
            for lane_idx in range(self.lane_count):
                cid, cl = self.mapping[m][lane_idx]
                g = topology.lane_groups[lane_idx]
                lane_groups_of.setdefault((cid, cl), {})[g.gid] = lane_idx
        for (cid, cl), gs in sorted(lane_groups_of.items()):
            if len(gs) > 1:
                nm = self.controllers[cid].name if cid in self.controllers else f"ctrl{cid}"
                detail = ", ".join(f"G{g}(lane{lane_idx})" for g, lane_idx in sorted(gs.items()))
                err.append(
                    f"{nm}[{cl}]'s driving sources span multiple lane groups: {detail}.\n"
                    f"    Every driving source for one controller lane must come from "
                    f"the same group, otherwise the convergence mux's sel bits can't be "
                    f"guaranteed mutually exclusive. Please adjust the lane assignment."
                )

        # A lane's ctrl-lane index, for one owner, must be the same in every
        # mode that owner holds it. The generators resolve "which lane of
        # candidate c does phy lane lane_idx feed" exactly once, from the first mode
        # in which c owns lane_idx (gen_sel_gen / gen_clk_mux_phy_input /
        # gen_data_m2p, and the equivalent hit[0] pick in gen_data_p2m), and
        # then wire that one ctrl lane for every mode. Nothing downstream
        # re-derives it per mode, so a phy lane whose ctrl-lane index moves
        # between modes silently produces a mux/clock-gate wired to the wrong
        # one in all but that first mode.
        #
        # This is not covered by the cross-group rule above: two lanes in the
        # same group can swap their ctrl-lane indices between modes and still
        # leave every ctrl lane's drivers inside that one group. Like the
        # cross-group rule, it's constrained at the topology level rather than
        # handled in the generator -- per-mode selection would mean a second mux
        # stage on every lane for no benefit, since a controller is supposed
        # to change width on a mode switch, not renumber its own lanes.
        ctrl_lanes_of = {}
        for m in self.modes:
            for lane_idx in range(self.lane_count):
                cid, cl = self.mapping[m][lane_idx]
                ctrl_lanes_of.setdefault((lane_idx, cid), {}).setdefault(cl, []).append(m)
        for (lane_idx, cid), by_ctrl_lane in sorted(ctrl_lanes_of.items()):
            if len(by_ctrl_lane) > 1:
                nm = self.controllers[cid].name if cid in self.controllers else f"ctrl{cid}"
                detail = ", ".join(
                    f"{nm}[{cl}] in mode{'s' if len(ms) > 1 else ''} "
                    f"{', '.join(str(m) for m in ms)}"
                    for cl, ms in sorted(by_ctrl_lane.items())
                )
                err.append(
                    f"lane{lane_idx} maps to more than one {nm} lane across modes: {detail}.\n"
                    f"    A phy lane must keep the same ctrl lane index in every mode its "
                    f"owner holds it -- the generated mux and clock gate for that lane are "
                    f"wired to one fixed ctrl lane, so a moving index would route the other modes "
                    f"to the wrong one. Please adjust the lane assignment."
                )

        for cid, per in cp.items():
            if all(v is None for v in per.values()):
                err.append(
                    f"{self.controllers[cid].name} is never assigned a lane in "
                    f"any mode; please remove it from controllers.csv"
                )

        # The working clock must be fixed: a controller may only change
        # width in response to a mode switch, never its working clock. If
        # the lowest-numbered owned lane within its group changes across
        # modes, multiple pclk candidates appear, forcing the pipe_lane_sel_sync +
        # pipe_lane_clk_gate glitch-free switching logic -- but that kind of switch is
        # still fundamentally non-overlap: the controller's clock
        # stalls during the transition regardless, so it doesn't actually
        # preserve continuity of operation, it just adds complexity for no
        # real benefit. So multiple candidates are simply disallowed here,
        # pushing the constraint forward to generation time.
        cands = topology.pclk_candidates
        for cid, cs in cands.items():
            if len(cs) > 1:
                err.append(
                    f"{self.controllers[cid].name}'s working clock comes from "
                    f"different lanes{cs} across modes, which would trigger "
                    f"glitch-free clock-switching logic. This tool requires a "
                    f"controller's working clock to stay fixed and only respond "
                    f"to mode switches by changing width: please adjust the lane "
                    f"assignment so this controller's lowest-numbered owned lane "
                    f"stays the same across every mode where it's active."
                )

        return err

    def warnings(self, *, _topology=None):
        """Advisory findings for a config that validate() accepts."""
        warnings = []
        topology = _topology if _topology is not None else self.topology_indexes()

        # Controller count should align with "total PHY lane count / minimum
        # allocation granularity". The granularity is inferred from the
        # data: the minimum width a controller is ever allocated. Too many
        # controllers: some are guaranteed to never get a lane in any config
        # (wasted / zombie). Too few: to avoid wasting lanes, some
        # controller may be forced to change its lowest-numbered owned lane
        # across modes, breaking the "fixed working clock" premise above.
        # Example: an x16 PHY with a minimum granularity of 2 lanes ideally
        # supports 8 controllers.
        #
        # Only a hint, not an error: both failure modes it anticipates are
        # already rejected directly by validate() (a controller that never
        # gets a lane; a working clock that moves), and legal layouts such as
        # x16 split x8+x4+x4 across three controllers do not match the ideal.
        gran = topology.minimum_widths
        if gran:
            g_min = min(gran.values())
            if self.lane_count % g_min != 0:
                warnings.append(
                    f"Total PHY lane count {self.lane_count} is not divisible by "
                    f"the minimum allocation granularity {g_min} (determined by "
                    f"{self.controllers[min(gran, key=gran.get)].name}); lanes "
                    f"can't be evenly split across controllers at this granularity."
                )
            else:
                ideal = self.lane_count // g_min
                actual = len(self.controllers)
                if actual != ideal:
                    warnings.append(
                        f"Controller count ({actual}) doesn't match the ideal count "
                        f"implied by the minimum granularity "
                        f"({self.lane_count}/{g_min}={ideal}). Too many leaves some "
                        f"controllers permanently without a lane; too few may force "
                        f"some controller to change its lowest-numbered owned lane "
                        f'across modes, conflicting with the "fixed working clock" '
                        f"constraint."
                    )

        return warnings

    # ------------------------------------------------------------ report

    def report(self, *, _topology=None):
        L = []
        topology = _topology if _topology is not None else self.topology_indexes()
        cp, cc = topology.pclk_sources, topology.pclk_candidates

        warnings = self.warnings(_topology=topology)
        if warnings:
            L.append("Warnings")
            L.append("")
            L.extend(f"  - {warning}" for warning in warnings)
            L.append("")

        L.append(
            "Lane groups (lanes with an identical owner sequence are grouped "
            "automatically; a group shares one NOV)"
        )
        L.append("")
        hdr = "  Grp  lane        " + "  ".join(f"mode{m}" for m in self.modes)
        L.append(hdr)
        L.append("  " + "-" * (len(hdr) - 2))
        nnov = 0
        for g in topology.groups:
            rng = f"{g.lanes[0]}~{g.lanes[-1]}" if len(g.lanes) > 1 else f"{g.lanes[0]}"
            owners = "  ".join(f"{self.controllers[g.owners[m]].name:<5}" for m in self.modes)
            kind = "direct" if g.is_direct else f"{g.n}-way NOV"
            if not g.is_direct:
                nnov += 1
            L.append(f"  G{g.gid}  lane{rng:<8}  {owners}  -> {kind}")
        L.append("")
        L.append(f"  {len(topology.groups)} groups total, {nnov} need NOV")
        L.append("")

        L.append(
            "Controller pclk source (lowest lane in the group; holds its "
            "previous selection when not assigned a lane)"
        )
        L.append("")
        for cid in sorted(self.controllers):
            c = self.controllers[cid]
            per = ", ".join(
                f"m{m}=" + (f"phy{v}" if v is not None else "-") for m, v in cp[cid].items()
            )
            cand = cc[cid]
            kind = "direct" if len(cand) == 1 else f"{len(cand)}-way clock mux"
            L.append(f"  {c.name:<6} x{c.max_width:<3} {per}")
            L.append(f"           candidates {cand} -> {kind}")
        L.append("")

        L.append(
            "Signal safe states (value shown when sel is all-zero, "
            "implemented via pipe_lane_data_mux polarity normalization)"
        )
        L.append("")
        for s in self.signals:
            note = ""
            if s.safe_state != 0:
                note = "  <- needs polarity normalization"
            L.append(
                f"  {s.name:<14} {s.direction:<8} [{s.width:>2}] " f"safe={s.safe_state}{note}"
            )
        L.append("")

        L.append("Impact of mode transitions (NOV only touches these groups)")
        L.append("")
        for a in self.modes:
            for b in self.modes:
                if a == b:
                    continue
                chg = [g.gid for g in topology.groups if g.owners[a] != g.owners[b]]
                keep = [g.gid for g in topology.groups if g.owners[a] == g.owners[b]]
                L.append(
                    f"  mode {a} -> {b}: switches "
                    f"{['G%d' % x for x in chg] if chg else 'none'}, "
                    f"unaffected {['G%d' % x for x in keep] if keep else 'none'}"
                )
        return "\n".join(L)
