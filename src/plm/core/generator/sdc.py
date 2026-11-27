"""Readable, explicitly expanded SDC; no Tcl programming in delivered files."""

from collections import defaultdict

from plm.core.clocking import build_clock_model
from plm.core.naming import GenerationNames


def render_sdc(plan):
    model = build_clock_model(plan)
    title = "统一时钟约束：保留全部合法模式，不固定 mode"
    lines = [f"# PLM {plan.options.arch} / {plan.options.sel_mode} / DPR={str(plan.options.dpr).lower()}",
             f"# {title}。源时钟须由顶层预先建立。", "# 使用前替换 u_pipe_lane_mapper 为实际实例路径，并替换以下源时钟名："]
    lines += [f"#   {source.master} -> 顶层到达 {source.pin} 的已有时钟对象名字。" for source in model.sources]
    lines += ["# 保持顶层作用域；本文件不设置周期、IO 预算、根时钟异步关系或复位 false_path。",
              "# 这是顶层集成用的约束模板；每个场景只加载一份。", ""]
    if plan.options.dpr:
        lines += ["# DPR 在运行时接管/释放，保留 DPR 所有候选源。", ""]
    alternatives = defaultdict(list)
    for route in model.routes:
        target_pins = " ".join(f"u_pipe_lane_mapper/{target}" for target in route.targets)
        lines += [f"# {route.label}"]
        if len(route.targets) > 1:
            lines += ["# 这些输出在 RTL 中共用同一反馈信号，只建立一个时钟对象。"]
        lines += [f"create_generated_clock -name {route.name} \\",
                  f"    -source [get_pins {{u_pipe_lane_mapper/{route.source.pin}}}] \\",
                  f"    -master_clock {route.source.master} -divide_by 1 -add \\",
                  f"    [get_pins {{{target_pins}}}]", ""]
        if route.alternatives:
            alternatives[route.alternatives].append(route.name)
    lines += ["# 仅将同一个选择输出处的不同候选源设为互斥；共享 lane 之间不做互斥。", ""]
    for family, names in alternatives.items():
        if len(names) < 2:
            continue
        lines += [f"# {family}", "set_clock_groups -logically_exclusive \\"]
        for index, name in enumerate(names):
            lines.append(f"    -group [get_clocks {name}]" + (" \\" if index < len(names)-1 else ""))
        lines.append("")
    return "\n".join(lines)


def generation_files(plan):
    files = {"pipe_lane_mapper.sdc": render_sdc(plan)}
    module = GenerationNames.from_options(plan.options).identifier("pipe_lane_mapper")
    sources = build_clock_model(plan).sources
    lines = [f"PLM 自动生成的时钟约束；对应模块 {module}。", "",
             "1. 将 u_pipe_lane_mapper 替换为顶层中的实际实例路径。",
             "2. 将下列源时钟名替换为顶层已建立的 clock 对象名字："]
    lines += [f"   {source.master}: {source.pin}" for source in sources]
    lines += ["3. 只生成 pipe_lane_mapper.sdc，包含全部合法模式的时钟候选及互斥关系。",
              "   不生成 modeN.sdc，不对 mode 写 set_case_analysis。",
              "4. 源时钟周期、时钟关系、IO 预算及下游复位例外由顶层流程决定。",
              "", "生成目录受 manifest 管理；修改模板后应复制到项目自己的约束目录，避免重新生成覆盖。",
              "共享物理反馈信号共用一个时钟对象；SerDes 的独立 controller-lane PCLK 不按相邻 lane 合并。",
              "DPR 保留运行时接管路径，不固定 v_lane_mask。", ""]
    files["README.txt"] = "\n".join(lines)
    return files
