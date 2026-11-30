"""Clock boundary routes derived from the same validated plan as the RTL."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ClockSource:
    pin: str
    master: str


@dataclass(frozen=True)
class ClockRoute:
    name: str
    source: ClockSource
    targets: tuple
    alternatives: str = ""
    label: str = ""


@dataclass(frozen=True)
class ClockModel:
    sources: tuple
    routes: tuple
    mode: object = None


def build_clock_model(plan, mode=None):
    """Describe legal steady-state routes; DPR remains live in mode scenarios.

    Original PIPE shares each group's *physical feedback net*. SerDes has
    separate controller-lane clock inputs and separate recovered-clock gates;
    equal controller ownership alone never makes those signals one clock net.
    """
    if mode is not None and mode not in plan.modes:
        raise ValueError(f"unknown mode {mode}")
    sources = {}
    routes = []
    prefix = (plan.options.module_prefix.rstrip("_") + "_") if plan.options.module_prefix else ""

    def root(pin, master):
        source = ClockSource(pin, master)
        sources[pin] = source
        return source

    def add(tag, source, targets, alternatives="", label=""):
        name = f"{prefix}plm_{tag}"
        routes.append(ClockRoute(name, source, tuple(targets), alternatives, label))
        return ClockSource(targets[0], name)

    def candidates(group):
        return group.cands if mode is None else (group.owners[mode],)

    if plan.options.pclk_mode == "pclk_as_phy_output":
        phy = {}

        def physical(lane):
            if lane not in phy:
                phy[lane] = root(f"phy_pclk_out[{lane}]", f"PHY_PCLK{lane}")
            return phy[lane]

        controller_sources = {}
        for cid, controller in sorted(plan.controllers.items()):
            source = physical(plan.pclk_candidates[cid][0])
            controller_sources[cid] = source
            add(f"c{cid}_pclk", source, (f"{controller.lname}_pclk",),
                label=f"{controller.name} PCLK，固定来自 {source.pin}")
        dpr_sources = []
        if plan.options.dpr:
            # The RTL includes every physical lane in DPR's held, glitch-free
            # working-clock select. Do not assume an external mask restriction.
            for lane in range(plan.lane_count):
                dpr_sources.append(add(f"dpr_from_phy{lane}", physical(lane), ("dpr_pclk",),
                                       "dpr_work", f"DPR 工作时钟候选 PHY lane{lane}"))
        for group in plan.groups:
            targets = tuple(f"phy_pclk_in[{lane}]" for lane in group.lanes)
            label = " / ".join(f"lane{lane}" for lane in group.lanes)
            family = f"feedback_g{group.gid}"
            for cid in candidates(group):
                add(f"g{group.gid}_from_c{cid}", controller_sources[cid], targets, family,
                    f"G{group.gid} ({label}) 共用反馈：{plan.controllers[cid].name}")
            for lane, source in enumerate(dpr_sources):
                add(f"g{group.gid}_from_dpr_phy{lane}", source, targets, family,
                    f"G{group.gid} ({label}) 共用反馈：DPR，经 PHY lane{lane}")
    else:
        dpr_source = root("dpr_pclk", "DPR_PCLK") if plan.options.dpr else None
        for group in plan.groups:
            for lane in group.lanes:
                family = f"phy_pclk_lane{lane}"
                for cid in candidates(group):
                    selected = next(m for m in plan.modes if group.owners[m] == cid)
                    ctrl_lane = plan.mapping[selected][lane][1]
                    controller = plan.controllers[cid]
                    source = root(f"{controller.lname}_pclk[{ctrl_lane}]", f"C{cid}_PCLK{ctrl_lane}")
                    add(f"phy{lane}_from_c{cid}", source, (f"phy_pclk[{lane}]",), family,
                        f"PHY lane{lane} PCLK：{controller.name}[{ctrl_lane}]")
                if dpr_source:
                    add(f"phy{lane}_from_dpr", dpr_source, (f"phy_pclk[{lane}]",), family,
                        f"PHY lane{lane} PCLK：DPR")
                rx = root(f"rx_clk[{lane}]", f"RXCLK{lane}")
                for cid in group.cands:
                    selected = next(m for m in plan.modes if group.owners[m] == cid)
                    ctrl_lane = plan.mapping[selected][lane][1]
                    controller = plan.controllers[cid]
                    rx_note = "直连" if (group.is_direct and not plan.options.dpr) else "rx_clk 域门控"
                    add(f"c{cid}_rx{ctrl_lane}_from_phy{lane}", rx,
                        (f"{controller.lname}_rx_clk[{ctrl_lane}]",),
                        label=f"PHY lane{lane} RXCLK -> {controller.name}[{ctrl_lane}]（{rx_note}）")
                if dpr_source:
                    add(f"dpr_rx{lane}", rx, (f"dpr_rx_clk[{lane}]",), label=f"PHY lane{lane} RXCLK -> DPR（rx_clk 域门控）")
    return ClockModel(tuple(sources.values()), tuple(routes), mode)
