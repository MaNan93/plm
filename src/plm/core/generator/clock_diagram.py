"""Dependency-free SVG views of the generated clock circuit and mode routes.

The circuit reader intentionally accepts only PLM's canonical clock-router
emission, not arbitrary SystemVerilog. An unfamiliar clock expression fails
generation instead of silently drawing an incomplete circuit.
"""

from collections import defaultdict
from html import escape
import json
import re

from plm.core.clocking import build_clock_model
from plm.core.generator import rtl


def _parse_clock_cells(plan):
    text = rtl.gen_clk_mux(plan, plan.options.pclk_mode, plan.options.dpr)
    text = re.sub(r"//[^\n]*", "", text)
    assignments = dict(re.findall(r"\bassign\s+(\S+)\s*=\s*([^;]+);", text))
    assignments = {key: value.strip() for key, value in assignments.items()}
    nodes, drivers = {}, {}
    instance_re = r"pipe_lane_clk_(mux|gate|or)\s*(?:#\s*\(\s*\.N\((\d+)\)\s*\))?\s+(\w+)\s*\((.*?)\);"
    for match in re.finditer(instance_re, text, re.S):
        kind, count, name, ports_text = match.groups()
        ports = dict(re.findall(r"\.(\w+)\s*\(([^()]*)\)", ports_text))
        ports = {key: value.strip() for key, value in ports.items()}
        output = ports["clk_out"]
        if output in drivers:
            raise ValueError(f"multiple clock drivers: {output}")
        drivers[output] = name
        inputs = ([('0', ports['clk0']), ('1', ports['clk1'])] if kind == 'mux'
                  else [(str(i), f"{ports['clk_in']}[{i}]") for i in range(int(count))]
                  if kind == 'or' else [('CLK', ports['clk_in'])])
        control = ports.get('s', ports.get('en', ''))
        detail = f"{control} = {assignments[control]}" if control in assignments else control
        nodes[name] = dict(kind=kind.upper(), lines=[kind.upper(), name, output],
                           control=control, detail=detail, inputs=inputs,
                           control_terms=([term.strip() for term in assignments[control].split('|')]
                                          if control in assignments else []))
    expected = len(re.findall(r"\bpipe_lane_clk_(?:mux|gate|or)\b", text))
    if len(nodes) != expected:
        raise ValueError("unsupported generated clock-cell syntax")
    return nodes, drivers, assignments


def _build_subgraph(outputs, all_nodes, drivers, assignments):
    needed = set()

    def collect(wire, visiting=()):
        if wire in drivers:
            name = drivers[wire]
            if name not in needed:
                needed.add(name)
                for _port, in_wire in all_nodes[name]['inputs']:
                    collect(in_wire)
            return
        if wire in assignments:
            if wire in visiting:
                raise ValueError(f"cyclic clock assignment: {wire}")
            collect(assignments[wire], visiting + (wire,))

    for wire, _label in outputs:
        collect(wire)

    nodes = {name: dict(node) for name, node in all_nodes.items() if name in needed}

    def resolve(wire, visiting=()):
        if wire in drivers:
            return drivers[wire]
        if wire in assignments:
            if wire in visiting:
                raise ValueError(f"cyclic clock assignment: {wire}")
            return resolve(assignments[wire], visiting + (wire,))
        if not re.fullmatch(r"[A-Za-z_][\w$]*(?:\[\d+\])?|1'b[01]", wire):
            raise ValueError(f"unsupported generated clock expression: {wire}")
        key = 'source:' + wire
        nodes.setdefault(key, dict(kind='SOURCE', lines=[wire], inputs=[]))
        return key

    edges = []
    for name, node in list(nodes.items()):
        for port, wire in node['inputs']:
            edges.append((resolve(wire), name, port))

    shared = defaultdict(list)
    for wire, label in outputs:
        shared[resolve(wire)].append(label)
    for index, (source, labels) in enumerate(shared.items()):
        name = f'output:{index}'
        nodes[name] = dict(kind='OUTPUT', lines=labels, inputs=[])
        edges.append((source, name, ''))
    return nodes, edges


def _serdes_pclk_outputs(plan):
    return [(f'phy_pclk[{i}]', f'phy_pclk[{i}]') for i in range(plan.lane_count)]


def _serdes_rx_clk_outputs(plan):
    outputs = [(f'{c.lname}_rx_clk[{i}]', f'{c.lname}_rx_clk[{i}]')
               for c in plan.controllers.values() for i in range(c.max_width)]
    if plan.options.dpr:
        outputs += [(f'dpr_rx_clk[{i}]', f'dpr_rx_clk[{i}]') for i in range(plan.lane_count)]
    return outputs


def circuit_graph(plan):
    all_nodes, drivers, assignments = _parse_clock_cells(plan)
    if plan.options.arch == 'original_pipe':
        outputs = [(f'ctrl_pclk[{cid}]', f'{c.lname}_pclk') for cid, c in sorted(plan.controllers.items())]
        outputs += [(f'phy_pclk_in[{i}]', f'phy_pclk_in[{i}]') for i in range(plan.lane_count)]
        if plan.options.dpr:
            outputs.append(('dpr_pclk', 'dpr_pclk'))
    else:
        outputs = _serdes_pclk_outputs(plan)
    return _build_subgraph(outputs, all_nodes, drivers, assignments)


def rx_clk_circuit_graph(plan):
    if plan.options.arch != 'serdes':
        raise ValueError("rx_clk diagram is only generated in serdes mode")
    all_nodes, drivers, assignments = _parse_clock_cells(plan)
    return _build_subgraph(_serdes_rx_clk_outputs(plan), all_nodes, drivers, assignments)


def _svg(nodes, edges, title, notes):
    from plm.core.generator.schematic import render
    return render(nodes, edges, title, notes)


def render_circuit(plan):
    nodes, edges = circuit_graph(plan)
    counts = {kind: sum(n['kind'] == kind for n in nodes.values()) for kind in ('MUX', 'GATE', 'OR')}
    if plan.options.dpr:
        control_note = ('DPR：非重叠同步器控制门控；DPR 工作时钟选择另有保持和同步。'
                        if plan.options.arch == 'original_pipe' else
                        'DPR：非重叠同步器控制门控；dpr_pclk 为外部提供的常运行时钟。')
    else:
        control_note = ('comb：组合选择不保证动态切换无毛刺；上电前选择合法 mode，运行期间保持静态。'
                        if plan.options.arch == 'original_pipe' else
                        'comb：组合选择不保证动态切换无毛刺；仅在相关控制器复位期间修改 mode。')
    if plan.options.arch == 'original_pipe':
        title = 'pipe_lane_clk_router Schematic'
        notes = [f"实际 RTL 时钟单元：MUX {counts['MUX']} / GATE {counts['GATE']} / OR {counts['OR']}；实线为时钟路径。",
                 '主路径青绿色，控制路径紫色；选择位 OR 表达式展开为逻辑门。连接圆点仅代表真实分支。',
                 control_note,
                 '端口采用 mapper 外部名称；内部单元位于 u_clk_router。同步器与保持寄存器位于控制路径的上游。']
    else:
        title = 'pipe_lane_clk_router (phy_pclk) Schematic'
        notes = [f"实际 phy_pclk RTL 单元：MUX {counts['MUX']} / GATE {counts['GATE']} / OR {counts['OR']}；实线为时钟路径。",
                 '本图仅展示 {c}_pclk[] / dpr_pclk -> phy_pclk[]；rx_clk 路由结构另见 rx_clk_tree.svg。',
                 control_note,
                 '端口采用 mapper 外部名称；内部单元位于 u_clk_router。同步器位于控制路径的上游 pipe_lane_sel_gen。']
    return _svg(nodes, edges, title, notes)


def render_rx_clk_circuit(plan):
    nodes, edges = rx_clk_circuit_graph(plan)
    gate_count = sum(n['kind'] == 'GATE' for n in nodes.values())
    control_note = (
        'DPR：所有 group 的 rx_clk 门控使能 rxclk_en_gN_lL 均经 rx_clk[l] 域同步器生成，未拥有该 lane 的端口（含 dpr_rx_clk）关断。'
        if plan.options.dpr else
        '非 DPR：固定 direct group 的 rx_clk 直连；可切换 lane 经 rx_clk[l] 域同步 rxclk_en_gN_lL 门控关断未使用端口。'
    )
    return _svg(
        nodes,
        edges,
        'pipe_lane_clk_router (rx_clk) Schematic',
        [f"实际 rx_clk RTL 单元：GATE {gate_count}（pipe_lane_clk_gate）；实线为 rx_clk 路径。",
         '本图单独展示 rx_clk[] -> {c}_rx_clk[]' + (' / dpr_rx_clk[]' if plan.options.dpr else '') + '；phy_pclk 结构见 clock_tree.svg。',
         control_note,
         "从未在任何 mode 映射的控制器端口在 RTL 中恒接 1'b0；rxclk_en 同步器位于上游 pipe_lane_sel_gen。"],
    )


def render_mode(plan, mode):
    model = build_clock_model(plan, mode)
    nodes, edges = {}, []
    for source in model.sources:
        nodes[source.pin] = dict(kind='SOURCE', lines=[source.pin], inputs=[])
    derived = {route.source.pin for route in model.routes} - {source.pin for source in model.sources}
    targets = {}
    for route in model.routes:
        key = targets.setdefault(route.targets, 'route:' + str(len(targets)))
        nodes[key] = dict(kind='ROUTE' if route.targets[0] in derived else 'OUTPUT',
                          lines=list(route.targets), inputs=[])
    for route in model.routes:
        parent = targets.get((route.source.pin,), route.source.pin)
        edge = (parent, targets[route.targets], '')
        if edge not in edges:
            edges.append(edge)
    owners = []
    for cid, c in sorted(plan.controllers.items()):
        lanes = [i for i in range(plan.lane_count) if plan.mapping[mode][i][0] == cid]
        if lanes:
            owners.append(f'{c.name} ×{len(lanes)} (PHY {lanes[0]}..{lanes[-1]})')
    return _svg(nodes, edges, f'Mode {mode} Clock Routes',
                [' + '.join(owners), '本图为固定模式下的有效时钟路由；实际 mux / gate / OR 级数见 clock_tree.svg。',
                 '同一输出的多条候选路径彼此互斥；DPR 接管路径仍然保留。' if plan.options.dpr else
                 '共享物理反馈输出合并显示；SerDes 独立 lane 时钟分别显示。'])


def generation_files(plan):
    files = {'clock_tree.svg': render_circuit(plan)}
    if plan.options.arch == 'serdes':
        files['rx_clk_tree.svg'] = render_rx_clk_circuit(plan)
    files.update({f'clock_mode{mode}.svg': render_mode(plan, mode) for mode in plan.modes})
    return files
