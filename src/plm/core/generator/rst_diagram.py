"""Dependency-free SVG schematic of the generated reset-mux circuit.

The circuit reader intentionally accepts only PLM's canonical reset-mux
emission, not arbitrary SystemVerilog. An unfamiliar reset expression fails
generation instead of silently drawing an incomplete circuit.
"""

from collections import defaultdict
import re

from plm.core.generator import rtl
from plm.core.generator.schematic import render


_CTRL_RESET_RE = re.compile(r"^ctrl_(rst_n|perst_n)\[(\d+)\]$")


def _external_source(wire, plan):
    match = _CTRL_RESET_RE.fullmatch(wire)
    if match:
        kind, index = match.groups()
        cid = int(index)
        if cid not in plan.controllers:
            raise ValueError(f"unknown reset controller index: {wire}")
        return f"{plan.controllers[cid].lname}_{kind}"
    if wire in ("dpr_rst_n", "dpr_perst_n") and plan.options.dpr:
        return wire
    raise ValueError(f"unsupported generated reset expression: {wire}")


def circuit_graph(plan):
    text = rtl.gen_rst_mux(plan, plan.options.dpr, plan.options.pclk_mode)
    text = re.sub(r"//[^\n]*", "", text)
    assignments = dict(re.findall(r"\bassign\s+(\S+)\s*=\s*([^;]+);", text))
    assignments = {key: value.strip() for key, value in assignments.items()}
    nodes, drivers = {}, {}
    instance_re = (
        r"pipe_lane_data_mux\s*#\s*\(\s*\.WIDTH\s*\(\s*1\s*\)\s*,\s*"
        r"\.N\s*\(\s*(\d+)\s*\)\s*\)\s+(\w+)\s*\((.*?)\);"
    )
    for match in re.finditer(instance_re, text, re.S):
        count, name, ports_text = match.groups()
        ports = dict(re.findall(r"\.(\w+)\s*\(([^()]*)\)", ports_text))
        ports = {key: value.strip() for key, value in ports.items()}
        output = ports["dout"]
        if output in drivers:
            raise ValueError(f"multiple reset drivers: {output}")
        drivers[output] = name
        din_expr = ports["din"].strip()
        if din_expr.startswith("{") and din_expr.endswith("}"):
            din_expr = din_expr[1:-1]
        terms = [term.strip() for term in din_expr.split(",") if term.strip()]
        n = int(count)
        if len(terms) != n:
            raise ValueError(f"reset mux width mismatch for {name}: expected {n}, got {len(terms)}")
        inputs = [(str(n - 1 - index), term) for index, term in enumerate(terms)]
        control = re.sub(r"\bsel_tgt\b", "dec_tgt", ports["sel"])
        nodes[name] = dict(
            kind="MUX",
            lines=["MUX", name, output],
            control=control,
            detail=f"{control} (safe={ports['safe']})",
            inputs=inputs,
            control_terms=[],
        )
    expected = len(re.findall(r"\bpipe_lane_data_mux\b", text))
    if len(nodes) != expected:
        raise ValueError("unsupported generated reset-mux syntax")

    def resolve(wire, visiting=()):
        if wire in drivers:
            return drivers[wire]
        if wire in assignments:
            if wire in visiting:
                raise ValueError(f"cyclic reset assignment: {wire}")
            return resolve(assignments[wire], visiting + (wire,))
        external = _external_source(wire, plan)
        key = "source:" + external
        nodes.setdefault(key, dict(kind="SOURCE", lines=[external], inputs=[]))
        return key

    edges = []
    for name, node in list(nodes.items()):
        for port, wire in node["inputs"]:
            edges.append((resolve(wire), name, port))

    outputs = [(f"phy_rst_n[{i}]", f"phy_rst_n[{i}]") for i in range(plan.lane_count)]
    if plan.options.pclk_mode == "pclk_as_phy_input":
        outputs += [(f"phy_perst_n[{i}]", f"phy_perst_n[{i}]") for i in range(plan.lane_count)]

    shared = defaultdict(list)
    for wire, label in outputs:
        shared[resolve(wire)].append(label)
    for index, (source, labels) in enumerate(shared.items()):
        name = f"output:{index}"
        nodes[name] = dict(kind="OUTPUT", lines=labels, inputs=[])
        edges.append((source, name, ""))
    return nodes, edges


def render_circuit(plan):
    nodes, edges = circuit_graph(plan)
    mux_count = sum(node["kind"] == "MUX" for node in nodes.values())
    control_note = (
        "控制信号 dec_tgt 来自 u_sel_gen 组合译码与 v_lane_mask 覆盖，不经过同步器；切换 mode 时复位立即跟随。"
        if plan.options.dpr
        else "控制信号 dec_tgt 来自 u_sel_gen 组合译码，不经过同步器；切换 mode 时复位立即跟随。"
    )
    notes = [
        f"实际 RTL 复位单元：MUX {mux_count}（pipe_lane_data_mux, safe=1'b0）；实线为复位路径。",
        "主路径青绿色，控制路径紫色；端口采用 mapper 外部名称，内部单元位于 u_rst_mux。",
        control_note,
        "当 dec_tgt.gN 为全 0（非法 mode 或交接窗口）时，pipe_lane_data_mux 输出 safe=0（保持复位有效）。",
    ]
    return render(nodes, edges, "pipe_lane_rst_mux Schematic", notes, group_direct=True)


def generation_files(plan):
    return {"rst_mux.svg": render_circuit(plan)}
