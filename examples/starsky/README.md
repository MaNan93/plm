# Starsky：×8 / ×4+×4 / ×2+×2+×2+×2

2026-11-27 使用本地 PLM 3.0.9 构建生成。8 条物理 lane，4 个 controller，
`arch=original_pipe`、`pclk-mode=pclk_as_phy_output`、comb，不启用 DPR。
pcie0/pcie1/pcie2/pcie3 的最大宽度分别为 ×8/×2/×4/×2；
同一组 RTL 通过 2-bit `mode` 选择下表中的三种分配，`mode=3` 非法。

| mode | 通道划分 | lane0–1 | lane2–3 | lane4–5 | lane6–7 |
| --- | --- | --- | --- | --- | --- |
| 0 | ×8 | pcie0[1:0] | pcie0[3:2] | pcie0[5:4] | pcie0[7:6] |
| 1 | ×4+×4 | pcie0[1:0] | pcie0[3:2] | pcie2[1:0] | pcie2[3:2] |
| 2 | ×2+×2+×2+×2 | pcie0[1:0] | pcie1[1:0] | pcie2[1:0] | pcie3[1:0] |

从仓库根目录重现（CLI 不读取 gen_flags，故显式传参）：

```powershell
uv run plm validate --config examples/starsky/config
uv run plm generate --config examples/starsky/config --arch original_pipe --pclk-mode pclk_as_phy_output
```

本次在 WSL 工作区 `/home/manan/eda-work/plm-starsky-example-20261127` 生成，
完整复制生成的 `rtl/`、`tb/`、`sdc/` 到本目录，并校验三份 manifest 中所有文件的 SHA256。
生成输出文件以 `filelists/rtl-manifest.json`、`filelists/tb-manifest.json`、`filelists/sdc-manifest.json` 为准。

在 WSL 工作区运行自检及查看波形：

```sh
cd /home/manan/eda-work/plm-starsky-example-20261127/tb
make all
make verdi
```

RTL 清单：[filelists/flist.f](filelists/flist.f)。主模块：
[pipe_lane_mapper.sv](rtl/src/pipe_lane_mapper.sv)。逐信号接口 wrapper：
[pipe_lane_mapper_connection.sv](rtl/src/pipe_lane_mapper_connection.sv)。

## 逻辑门级时钟复位图

Generate 现在直接输出以下 SVG，无需另外运行画图脚本：

- [实际时钟 mux 结构](docs/clock_tree.svg)
- [mode 0：×8 路由](docs/clock_mode0.svg)
- [mode 1：×4+×4 路由](docs/clock_mode1.svg)
- [mode 2：×2+×2+×2+×2 路由](docs/clock_mode2.svg)

完整结构图显示 5 个实际时钟 mux；模式图显示有效路由。
时钟图以生成 RTL 的实际连接为准，尚未做工艺库映射，不代表 DC 映射后的具体标准单元。
分支连接以圆点表示，交叉而无圆点则不连接；共享反馈输出合并显示。
复位逻辑见生成的 [pipe_lane_rst_mux.sv](rtl/src/pipe_lane_rst_mux.sv)。

- pcie0/1/2/3 的标量 pclk 固定取自 phy_pclk_out[0/2/4/6]，不随 mode 改变。
- G0 反馈时钟直连 pcie0_pclk；G1/G2 各用一个组合 MUX，没有时钟 AND。
  G3 将三个时钟补齐一个 tie0，以三个 MUX 构成完整两级平衡树。
  生成器对 6/12 候选同样补齐到 8/16 叶子，形成 3/4 级完整树。
  每个节点按左子树选择位 OR 决定归属。本场景仅使用合法静态 mode。
  保留补零 MUX 的 RTL 结构不等于保证综合后保留该单元；物理平衡需结合工艺单元映射及实现约束。
- pcie*_rst_n 按 owner 经 AND/OR 选择至 phy_rst_n。G0 直连 pcie0_rst_n。
- 此架构没有 SerDes 的 perst_n、rx_clk，也没有 DPR。
- mode 在上电前配置为合法值，运行期间保持静态。sel_tgt 直接连接组合译码，
  不例化选择同步器，不添加全零过渡态保护；非法 mode 的时钟输出不作为接口保证。
- 图及本目录约束适用于 original PIPE / 无 DPR / PCLK as PHY output。

## 时钟约束

仅输出 [sdc/pipe_lane_mapper.sdc](sdc/pipe_lane_mapper.sdc)，包含三个合法模式的全部候选时钟，
不输出 mode*.sdc，不对 mode 写 set_case_analysis。反馈 lane 对共用一个生成时钟对象，
互斥关系只声明在同一反馈输出的候选源之间。使用前按文件头替换实例路径和顶层源时钟名字。

`rtl/` 只保存 RTL 源文件。编译清单位于 [filelists/flist.f](filelists/flist.f)，生成记录集中在
`filelists/*-manifest.json`；图放在 `docs/`，工程原有手写文档会保留。

## 实际验证

- 2026-11-27：8 lane、3 mode、4 controller 的配置校验通过，
  manifest 确认 original_pipe / pclk_as_phy_output / comb / dpr=false。
- 16 个 SystemVerilog 文件通过 Verible 语法检查。
- 在 WSL Rocky Linux 8.10 使用生成的 `tb/makefile` 执行 `make all`，
  VCS X-2025.06-SP1 编译和自检通过；[sim.log](verification/sim.log) 中
  `TB_RESULT: PASS`，clock/reset/m2p/p2m/tie_off/safe_state 均为 0 errors。
- [compile.log](verification/compile.log) 保存编译记录；
  [waves.fsdb](verification/waves.fsdb) 是本次自检波形；
  [summary.json](verification/summary.json) 记录模式、架构及工作区位置。
- SDC 已在 WSL 的 DC X-2025.06-SP3 中结合当前 RTL 和 TSMC N28 LVT 库完成
  analyze/elaborate/link 后的真实层级约束加载检查。按每对反馈 lane 合并后，
  全模式有 12 个生成时钟对象，三种固定模式各有 8 个；每个反馈时钟对象
  同时覆盖两个输出，合并前后所有 pin 的源时钟连接保持一致。
  [sdc-check.log](verification/sdc-check.log) 保存检查记录；测试用根时钟周期只用于
  验证连接，不作为用户设计的频率要求。本次没有执行工艺映射 compile 或时序签核。
- 3.0.8 自动生成的 SDC 另外覆盖两种架构、DPR 开关、模块前缀与三个固定模式，
  共 20 个 DC 场景通过；导出的源 pin、目标 pin 和 master clock 均与生成计划一致。
  [生成约束检查](verification/generated-sdc-check.log)、
  [场景计数](verification/generated-sdc-summary.json)。时钟与复位专项回归已统一使用 VCS，
  四项仿真测试包含 9 次编译运行，全部通过。

`rtl/`、`tb/`、`sdc/`、`verification/` 是可再生的本地产物，不进入版本管理。
