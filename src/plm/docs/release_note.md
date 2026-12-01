# PLM 版本更新记录

本文件统一记录版本与同版本内的修订，按发布时间从新到旧排列。
后续版本更新继续修改本文件，记录改动、兼容性/迁移方法及验证结果。
2026-10-17 清理了已被新实现替代的阶段资料和重复截图；历史条目中提到的旧路径
可从对应 Git 提交查看，现用仓库文档统一由 `docs/README.md` 索引。

## 3.0.10（2026-12-01）

### 2026-12-01：Generation 页面、CLI 与 RTL 解码新增 `default mode` 回退选项，版本升级至 3.0.10

- `src/plm/core/gen_flags.py`、`src/plm/core/plan.py`、`src/plm/core/validation.py`、`src/plm/core/workspace.py`：
  新增 `GenerationOptions.default_mode: int = 0`（对应 `gen_flags.txt` 中的 `default-mode` 字段），
  默认值为 `0`；校验其为非负整数且必须存在于当前工程 `lane_mapping.csv` 的有效 `modes` 集合中，
  同时写入清单基线以参与构建哈希与过期检测。向后兼容未包含 `default-mode` 的旧版 `gen_flags.txt`
  （默认回退为 mode `0`）。
- `src/plm/core/generator/rtl.py`、`src/plm/core/exporter.py`：`pipe_lane_mode_dec`
  的 `case (mode)` `default:` 分支由清零输出改为按所配置的 `default_mode` 译码输出，
  使输入未定义的无效 `mode` 编码（例如 6 模式 `mode[2:0]` 配置为 `6`/`7`，或 3 模式 `mode[1:0]`
  配置为 `3`）时，下游选择信号、复位、时钟路由及 M2P/P2M 通路均按 `default_mode` 工作。
- `src/plm/core/generator/tb.py`：生成测试平台中的预期归属查询（`owner_of` / `ctrl_lane_of`）
  与无效编码刺激检查同步采用 `default_mode`；当有效 `mode` 数少于 `2 ** mode_width` 时，
  自检会驱动未定义编码并校验 DUT 行为与 `default_mode` 一致，随后切回末尾有效模式。
- `src/plm/cli/main.py`、`src/plm/frontend/qt/widgets/config_editor.py`、`src/plm/frontend/qt/views/config_page.py`、
  `src/plm/frontend/qt/services/workspaces.py`：CLI `plm generate` 新增 `--default-mode MODE` 参数（默认 `0`）；
  Qt 前端 Generation 页面 Architecture 卡片新增可撤销/重做的 **Default Mode** 下拉框，
  随 `lane_mapping` 有效模式列表实时同步。
- 同步更新 `docs/design_notes.md`、`src/plm/docs/tool_usage.md`、`src/plm/docs/qt_frontend_guide.md`、
  `tests/test_core.py`、`tests/test_cli.py`、`tests/test_qt_generation.py`、全部四套
  `tests/fixtures/samples/*/expected.json`（仅更新 `rtl/src/pipe_lane_mode_dec.sv` 与
  `tb/tb_pipe_lane_mapper.sv` 哈希）及四套 `examples/starsky_*` 示例工程。
- 版本升级至 `3.0.10`：同步更新 `pyproject.toml`、`src/plm/__init__.py`、`uv.lock`、`README.md`、
  `docs/README.md` 及 `scripts/check_wheel.py`，重新构建并校验 `dist/plm-3.0.10-py3-none-any.whl`
  与 `dist/plm-3.0.10.tar.gz`。
- 验证：本轮修改后重新生成四套 `examples/starsky_*`，通过核心、CLI、生成回归、前缀、连接总线、DPR、
  Qt Generation / Workflow / Frontend 全部回归用例（1 项需要 `PLM_RUN_RTL_SIM=1` 的 VCS 仿真用例按环境条件跳过）、
  `uv build` + `scripts/check_wheel.py`（独立隔离虚拟环境检查 CLI 与 Qt wheel 冒烟测试）及
  `git diff --check`；未在本地运行 VCS/DC 综合与仿真。

## 3.0.9（2026-11-30）

### 2026-11-30：`serdes` 未使用 `rx_clk` 门控关断、独立 `rx_clk_tree.svg` 与工作区 `flist.f` / `.plm/` 迁移

- `src/plm/core/generator/rtl.py`：`serdes`（`pclk_as_phy_input`）下，无论是否开启 `--dpr`，
  所有可切换 lane（非 `direct` group，以及 `--dpr` 下的全部 group）都在 `pipe_lane_sel_gen`
  中例化以 `rx_clk[lane_idx]` 为时钟的 `pipe_lane_sel_sync`（`u_rxclk_sel_sync_gN_lL`），
  将 `seltgt_gN_lL` 同步进 `rx_clk[lane_idx]` 域生成 `rxclk_en_gN_lL`。
- `pipe_lane_clk_router` 为上述可切换通路的每个候选 `{c}_rx_clk[port]` 以及 `--dpr` 下的
  `dpr_rx_clk[lane_idx]` 例化 `pipe_lane_clk_gate`（`u_rxclk_gate_gN_lL_b*` /
  `u_rxclk_gate_gN_lL_dpr`），使当前未拥有该 lane 的控制器端口与未接管时的 DPR
  `rx_clk` 门控关断为 `0`；未开启 `--dpr` 的固定 `direct` group 保持直连，从未映射端口
  维持 `1'b0`。`pipe_lane_mapper` 中 `u_data_p2m` 同步连接 `rxclk_en_gN_lL` 以与 RX 时钟
  归属保持同域；`original_pipe`（`pclk_as_phy_output`）输出保持字节级不变。
- `src/plm/core/generator/tb.py`：恢复 NOV 监测中基于 `rxclk_en_g*` 的 `chk_p2m` 条件；
  在 `check_mode()` 校验当前未分配 PHY lane 的 `{c}_rx_clk[p] === 1'b0` 及稳态 `dpr_rx_clk === '0`；
  在 `check_dpr()` 校验接管期间原 owner `{c}_rx_clk[op] === 1'b0`、未接管与释放后 `dpr_rx_clk` 关断。
- `src/plm/core/generator/clock_diagram.py`、`src/plm/core/exporter.py`、`scripts/clean_outputs.py`：
  `serdes` 模式下将 `rx_clk` 原理图拆分为独立的 `docs/rx_clk_tree.svg`（仅展示 `rx_clk[] -> {c}_rx_clk[]`
  及 DPR 下的 `dpr_rx_clk[]`），`docs/clock_tree.svg` 仅保留 `phy_pclk` 路由；`original_pipe`
  模式不生成 `rx_clk_tree.svg` 且输出字节不变。同步纳入 manifest 校验、缺失/篡改修复、架构切换清理与
  `README.md` / `src/plm/docs/tool_usage.md`。
- 同步更新 `src/plm/core/clocking.py`、`tests/test_dpr_phy_input.py`、`tests/test_comb_clock_mux.py`、
  `tests/test_clock_artifacts.py`、`tests/test_clean_outputs.py`、`tests/test_core.py`、
  `tests/fixtures/samples/maxpclk/expected.json`（新增 `docs/rx_clk_tree.svg` 并更新 `maxpclk` 产物哈希，
  `bifurcate`/`dpr`/`finegrain` 保持不变）、`docs/design_notes.md`，
  并重新生成四套 `examples/starsky_*`。
- `flist.f` 与 manifest 目录迁移（`src/plm/core/generator/rtl.py`、`src/plm/core/tb_makefile.mk`、
  `src/plm/core/exporter.py`、`src/plm/frontend/qt/services/workspaces.py`、`scripts/clean_outputs.py`）：
  `flist.f` 改为直接生成在工作区根目录（内容路径相对工作区根目录，即 `rtl/common/*`、`rtl/src/*`；
  `tb/makefile` 改用 `-F ../flist.f`）；各输出的 `*-manifest.json` 迁入工作区 `.plm/` 目录。
  读取与展示继续向后兼容已生成旧工程的 `filelists/*-manifest.json`（并受同等的路径安全校验保护）；
  在新版本重新生成时会在原子提交中删除旧 `filelists/` 目录并产出新的 `flist.f` 与 `.plm/*-manifest.json`
  （若安装失败则回滚恢复旧 `filelists/`）。
- 同步更新 `README.md`、`examples/README.md`、`src/plm/docs/tool_usage.md`、`src/plm/docs/qt_frontend_guide.md`、
  `scripts/check_wheel.py`、`.gitignore`、`tests/test_generation_regressions.py`、`tests/test_core.py`、
  `tests/test_clean_outputs.py`、`tests/test_clock_artifacts.py`、`tests/test_generation_prefixes.py`、
  `tests/test_dpr_phy_input.py`、`tests/test_connection_bus_type.py`、`tests/test_qt_generation.py`、
  `tests/test_workspace_artifact_listing.py` 及全部四套 `tests/fixtures/samples/*/expected.json`
  （仅移除 `filelists/flist.f` 并改为根目录 `flist.f`，其余 RTL/TB/SDC/SVG 基线不变）。
- 验证（本提交尚未重新构建发行 wheel）：全量 `uv run python -m unittest discover -s tests -v`
  （`QT_QPA_PLATFORM=offscreen`）运行 461 项，456 项通过、4 项 `PLM_RUN_RTL_SIM=1` VCS 仿真跳过，
  1 项 `test_controller_table_fixed_dimensions_and_whole_row_hover` 在 `offscreen` 下像素对比失败；
  随后在常规 Windows Qt 环境下单独重跑 `test_qt_frontend.py` 全部 45 项通过（含该用例）。
  `git diff --check` 通过；未运行 VCS/DC。

### 2026-11-30：生成 `rst_mux` 复位原理图、统一 `u_clk_router` 命名并精简 `pipe_lane_sel_sync`

- 新增 `plm.core.generator.rst_diagram`，直接解析生成的 `pipe_lane_rst_mux` RTL，
  在 `docs/rst_mux.svg` 绘制与时钟图同风格的 EDA 原理图：支持 `original_pipe`
  （`phy_rst_n`）和 `serdes`（`phy_rst_n` 与 `phy_perst_n`）、直连通路、DPR 接管及
  `N` 路 `pipe_lane_data_mux`（`safe=1'b0`），控制信号使用 mapper 内部连线 `dec_tgt.gN`。
- 扩展 `schematic.py` 的 `MUX` 符号以支持 `N > 2` 多路复位选择，并支持直连多输出就近分组对齐
  （如 `phy_rst_n[0..N]` 紧邻源线垂直接出）；保持原有 2 路时钟 MUX 与全部已有 `clock_mode*.svg`
  输出字节不变。
- `pipe_lane_mapper` 中时钟路由实例名由 `u_clk_mux` 改为 `u_clk_router`，`original_pipe`
  非 DPR 反馈时钟树 `pipe_lane_clk_mux` 实例及中间信号前缀由 `pin_mux_g*` 改为 `clk_mux_g*`
  （`u_clk_mux_g{gid}_d{depth}_n{index}`），同步更新 `clock_tree.svg` 图注、图元及保留标识符列表；
  `pipe_lane_mapper.sdc` 仅引用顶层边界 pin，不受影响。
- 精简 `pipe_lane_sel_sync.sv`：移除已不再使用的 `parameter bit SYNC` 与 `g_comb` 旁路分支，
  `serdes`（`pclk_as_phy_input`）非 DPR 下的 `seltgt_gN_lL` 改为直接 `assign dec_tgt.gN`，
  同步移除 `pipe_lane_mapper` / `pipe_lane_mapper_connection` / `pipe_lane_sel_gen` 上
  多余的 `SEL_SYNC` 参数。已有使用顶层默认无参例化与非 DPR/DPR 行为不变。
- `serdes`（`pclk_as_phy_input`）下控制器侧 `{c}_rx_clk[]` 改为直接 `assign` 连接至
  `rx_clk[]`（无论是否启用 DPR、当前 mode 或控制器/lane 开关状态，均不再例化 `u_rxclk_mux_*`
  或控制器侧 `u_rxclk_gate_*`），并按控制器及 lane 顺序分块输出。非 DPR 下
  `pipe_lane_sel_gen` 不再生成 `rxclk_en_gN_lL` 或接收 `rx_clk`；DPR 下仍保留
  `rxclk_en_gN_lL` 用于门控 `dpr_rx_clk[]` 与 `data_p2m`。同步更新 `clocking.py`、
  `pipe_lane_mapper.sdc`、`docs/clock_tree.svg` / `clock_mode*.svg` 及 `maxpclk` 固定基线。
- `exporter.py`、`plan.py`、`scripts/clean_outputs.py` 及 `scripts/check_wheel.py`
  同步纳入 `docs/rst_mux.svg` 的 manifest 校验、缺失/篡改自动修复、事务回滚与清理；
  `tests/fixtures/samples/*/expected.json` 同步更新对应哈希。
- 整理 `examples/` 为四套 Starsky 组合（`starsky_original_nodpr`、`starsky_original_dpr`、
  `starsky_serdes_nodpr`、`starsky_serdes_dpr`），同步对齐各自 `config/gen_flags.txt`、
  顶层 `Makefile`、`examples/README.md`、`README.md`、`plm --help` 示例、文档与 `.gitignore`。
- 验证：4 套 `starsky_*` 配置的 `list_configs()`、`plm validate` 与 Qt `output_state == up_to_date`
  检查全部通过；`test_cli`、`test_packaging`、`test_qt_services`、`test_clean_outputs`、
  `test_core` 共 72 项全部通过（退出码 0）；`test_dpr_phy_input`、`test_comb_clock_mux`、
  `test_clock_artifacts`、`test_generation_regressions` 共 22 项中 19 项通过、3 项
  `PLM_RUN_RTL_SIM=1` VCS 仿真默认跳过；`rst_mux.svg` 16 组几何/正交/无重叠检查与
  `git diff --check` 通过。未重跑 VCS/DC 或全量 Qt UI 回归。

### 2026-11-27：生成物清理与示例维护

- `make clean` / `make clean-<SET>` 通过 `scripts/clean_outputs.py` 清理 RTL、TB、SDC、
  filelists 和 PLM 时钟 SVG；保留工程其他文档、PNG、输入配置和验证记录。
  不再需要 POSIX 的 `rm`；Windows 可直接用 `uv run python scripts/clean_outputs.py <workspace>`。
- 移除 Starsky 说明中的旧图断链，更新输出目录与清理说明。
- 修复 Qt GUI 入口的延迟导入：把 `QtWidgets`、`MainWindow` 暴露为模块级惰性属性，
  使测试和调用方可在 `main()` 前打桩，同时保留 `--help` 不加载 PyQt5 的行为。
- 编译清单校验改为相对 `filelists/flist.f` 所在目录解析；移除 RTL 导出中的不可达分支。
- 示例 CSV、生成参数及工作区标记统一为 LF；按当前 PATH 中的 Verible 重新生成本地示例。
  配置语义与生成接口不变；本次未发布新版本。
- 验证：74 项清理、核心、时钟图/SDC、命名前缀、固定输出快照及产物列表回归全部通过；
  五套示例重新生成后 manifest 与文件哈希全部匹配当前 CLI 环境。
  修复后的 GUI 入口 3 项测试及 worker 生命周期测试全部通过；
  无 Qt 环境下 `plm-gui --help` 正常退出。文档本地链接、Python 编译及
  `git diff --check` 通过；未重跑完整 Qt 回归或 VCS/DC。

### 2026-11-27：工程输出目录与唯一 SDC

- `rtl/` 严格只保留 RTL 源文件；图迁移至工程根目录 `docs/`，编译清单及生成记录迁移至
  `filelists/`。`tb/makefile` 从 TB 目录编译，仿真临时文件不写进 RTL 目录。
- `sdc/` 仅生成一份 `pipe_lane_mapper.sdc`，保留全部合法时钟候选和局部互斥关系；
  移除 mode*.sdc 及对 mode 的 set_case_analysis。
- 保留工程 docs 中的手写资料，旧 RTL 图目录中的 PNG 随生成迁移；manifest schema 升至 4。
- 仅做 4 项目录、单 SDC、前缀及 Qt 文件列表检查，全部通过；未做全量回归或 VCS/DC 重跑。

### 2026-11-27：原理图与 PNG 导出

- 时钟图改用极简 EDA 原理图：白底、黑色标准 MUX/门/端口符号、青绿色主路径、
  紫色选择路径。共享源使用顶部主干及截止于末端 tap 的垂直分支；只在真实分支画圆点。
- 从实际生成的 router 网表确定性布局，选择位 OR 的独立 assign 展开为逻辑门；
  曼哈顿布线将单元和文字作为障碍，保留原始实例名，常量靠近对应输入引脚。
- 新增 `plm export-png input.svg -o output.png --scale 2`；Qt 图形预览右键可导出 PNG。
  SVG 生成仍不依赖 Qt，PNG 导出使用 Qt extra；修复 Windows offscreen 导出时系统字体未加载的问题。
- 本次只做两项绘图定向检查：架构/DPR 连线、图元、正交线段、文字避让和真实连接点检查通过；
  实际 SVG/PNG 已渲染查看。四套快照只变更 SVG，RTL/TB/SDC 内容 hash 不变。
  未重复 VCS/DC 或全套回归；仅本地构建。

## 3.0.8（2026-11-27，本地构建）

### 2026-11-27：SDC 目录修正

- SDC 改为工程根目录的 `sdc/`，与 `rtl/`、`tb/` 平级；重新 Generate 后移除旧的
  `rtl/constraints/` 产物。时钟 SVG 位置不变，约束内容不变。
- `sdc/manifest.json` 与 RTL/TB 一起校验和事务替换；缺失或编辑 SDC 后会重新生成，
  任一目录替换失败时恢复整套输出。manifest schema 升至 3，旧输出需重新生成。
- Qt 文件列表、使用说明、打包检查及示例入口同步使用工程根目录的 `sdc/`。
- 验证：Windows 118 项核心、生成快照、目录迁移、SDC 修复/回滚及 Qt 集成检查通过；
  既有约束文件只迁移路径，黄金文件中的内容 hash 不变。

### 2026-11-27：自动时钟约束、结构图与 VCS 回归

- Generate 在 CLI 和 Qt 中同时生成 `sdc/` 的逐条展开 SDC，以及
  `rtl/docs/clock_tree.svg` 和各模式路由图。无需额外脚本或 Graphviz。
- 共享反馈 pin 共用时钟对象，候选源互斥只施加到选择输出处的生成时钟；
  SerDes 的独立 lane 时钟分别约束。固定 mode 的 DPR 场景保留运行时接管候选。
- 完整结构图从实际生成的时钟 router 中提取 MUX/GATE/OR 和导线，显示级联、
  选择/门控信号、共享输出；模式图显示静态路由，时钟控制同步器不在路径图中展开。
  Qt Artifacts 原生显示 SVG，支持缩放和平移。
- SDC/图纳入同一暂存、校验、manifest 和回滚流程；编辑或删除后 Generate 自动修复。
  使用时按 SDC 文件头替换实例与源时钟名字；项目定制约束应保存到生成目录外。
- RTL 仿真脚本统一改用 VCS，移除 C++ 驱动及公共 runner 的旧仿真安装任务；
  新入口 `scripts/check_rtl_vcs.py`。修复生成 TB 在 DPR 任务引用 SETTLE 后才声明的问题，
  将常量移到模块声明区，兼容 VCS 编译；RTL 电路不变。
- 验证：Windows 相关测试 121 项，117 通过、4 项默认不启用许可仿真；
  WSL 开启 VCS 后 121 项全部通过（含 9 次 RTL 编译仿真），Starsky ×8/×4+×4/四组×2
  生成 TB 另经 VCS 自检通过。
  WSL DC X-2025.06-SP3 对两种架构、DPR 开关及前缀配置共 20 个场景加载检查通过，
  导出的每个生成时钟与计划中的源 pin、目标 pin、master 一致。既有 RTL 哈希不变，
  TB 只移动 SETTLE 声明位置。
  独立 wheel 的 CLI（不装 Qt）和 Qt 生成/图形预览检查通过。仅本地构建，尚未发布。

## 3.0.7（2026-11-18）

### 2026-11-27：反馈 lane 对共用时钟约束

- Starsky 的 lane 0/1、2/3、4/5、6/7 各共用一个 RTL 反馈信号；SDC 改为
  每个候选 generated clock 同时覆盖该对的两个输出 pin，去掉逐 lane 的独立时钟对象。
  互斥约束按共享 mux 的候选源声明一次，不在同组两条 lane 之间添加互斥。
- 综合场景的生成时钟对象从 20 个减为 12 个，三个固定模式从各 12 个减为各 8 个；
  顶层源时钟名与实例路径的替换方式不变，不修改 RTL 或时钟网络。
- 验证：DC X-2025.06-SP3 四场景检查通过；每个反馈时钟对象的两个目标 pin
  均已核对，所有 pin 的源时钟连接与合并前相同。综合场景的候选源互斥约束为 3 组。

### 2026-11-27：Starsky SDC 改为逐条展开

- SDC 移除 namespace、proc、数组、循环与模式分支，直接列出源 pin、目标 pin、
  master clock 和同一反馈输出处的互斥关系，并添加中文连接说明。
- 综合使用 `pipe_lane_mapper.sdc`；三种固定模式 STA 分别使用 `mode0_x8.sdc`、
  `mode1_x4_x4.sdc`、`mode2_x2_x2_x2_x2.sdc`，每个场景只加载一份。
  旧版 `PLM_INSTANCE`、`PLM_SOURCE_CLOCKS`、`PLM_MODE` 接口退出；使用时直接
  替换文件中的实例路径和四个源时钟名。时钟连接、数量和约束范围保持原有含义。
- 验证：DC X-2025.06-SP3 对四份显式 SDC 加载检查通过，无工具错误；
  综合场景 20 个生成时钟，三个固定模式各 12 个，源 pin/目标 pin/master clock
  与前版四个场景逐项比较一致。

### 2026-11-27：Starsky SDC 与 DC 层级验证

- Starsky 子设计约束改用 `PLM_SOURCE_CLOCKS(0/2/4/6)` 显式引用顶层已有时钟，
  修复原文件使用 DC 不支持的 `get_clocks -of_objects` 导致未正确建立生成时钟的问题。
  保留顶层实例作用域；源时钟周期、IO 预算及复位例外仍由顶层决定。
- 可选 `PLM_MODE=0/1/2` 分别用于 ×8、×4+×4、×2+×2+×2+×2 的独立 STA 场景；
  未指定时保留全部模式，仅对同一反馈输出的候选时钟设置逻辑互斥。
- 验证：WSL DC X-2025.06-SP3 对当前生成 RTL 完成 analyze/elaborate/link，
  全模式建立 20 个生成时钟，三个固定模式各建立 12 个，四场景均通过且无工具错误。
  本次为约束对象与连接检查，未执行工艺映射或时序签核。

### 2026-11-27：实例端口连接只使用信号

- 平衡时钟 mux 树的多位选择 OR 提取到独立 `logic` 信号及 `assign`，
  实例 `s` 端口只连接该信号。接口、逻辑功能、mux 数量与树深度不变；
  已有示例需重新生成 RTL/TB。同步更新 bifurcate、maxpclk 的时钟路由文件基线。
- 验证：两种架构及 DPR 开关共 16 组、256 个生成 SV 文件的端口组合运算检查通过；
  定向回归 95 项，91 通过、4 项可选 Verilator 仿真跳过；独立 wheel 的 CLI、
  Qt 与四种架构/DPR 组合检查通过。

### 2026-11-27：Starsky 三模式示例

- 整理并重新生成现有 Starsky 配置：8 条物理 lane，mode 0/1/2 分别为
  ×8、×4+×4、×2+×2+×2+×2，采用 original PIPE / comb / 无 DPR。
  输入配置及接口不变；示例说明补充模式表、生成与 WSL 仿真命令。
- 验证：16 个 SV 文件通过 Verible；WSL 使用生成的 Makefile 完成 VCS 编译与
  自检，clock/reset/m2p/p2m/tie_off/safe_state 均为 0 errors，TB_RESULT: PASS。
  RTL/TB manifest 的全部文件 SHA256 已核对，日志及 FSDB 保留在示例 verification/。

### 2026-11-27：统一 comb PCLK 的平衡 mux 树

- PHY-input 非 DPR 的 PCLK 从带默认零分支的优先 mux 链改用现有平衡树，
  与 original PIPE 的 comb 路径统一。两源从两个串联 mux 减为一个，
  四源从四级、四个 mux 减为两级、三个 mux；单源仍直连，
  非 2 的幂候选保留补齐叶子的完整平衡树规则。
- 仅优化 comb PCLK；DPR 无毛刺切换、选择同步器及 RXCLK 按目的端关断的
  逻辑保持原有实现。接口和参数不变，已有 RTL/TB 需要成套重新生成。
  PCLK 不再保证全零非法选择时输出 0；调用方必须提供合法且稳定的 mode，
  comb 路径的切换仍需满足已有的复位约束。
- 验证：WSL/Python 3.12 定向回归 95 项，91 通过、4 项可选 Verilator 仿真
  跳过；另用 VCS 通过 1/2/3/4/6/8/12/16 候选树的 3,407,872 次电平检查、
  两种架构的 256 组静止时钟/选择检查，以及五套示例的非 DPR 自检仿真。
  8 组 DPR 时钟路由与修改前逐字节一致；四套固定基线仅 maxpclk 的时钟路由
  文件变化，其 PCLK mux 从 24 个减为 15 个，RXCLK mux 仍为 24 个。
  本次为 3.0.7 本地修订构建，独立 wheel 的 CLI、Qt 与四种架构/DPR 组合检查通过。

### original PIPE 静态配置时钟树

- N 路组合时钟选择递归生成完整平衡二叉树，叶子补齐到下一个 2 的幂。
  3/6/12 候选分别补齐到 4/8/16 叶子、2/3/4 级 MUX；常量分支仍保留 MUX
  实例以表达逻辑级数。两候选仅一个 MUX，不添加时钟 AND 或全零选择保护。
  此为 RTL 拓扑，综合可能继续优化常量分支；物理平衡仍需目标库和后端约束。
  仅适用于 original PIPE / pclk_as_phy_output / 无 DPR；SerDes、
  pclk_as_phy_input 以及所有 DPR 路径保持原有实现。
- 使用前提为合法 mode 在上电前配置、运行期间保持静态；mode 组合译码直接
  连接 sel_tgt，不例化选择同步器，不承诺非法 mode 或全零选择时的时钟输出。
  端口与配置格式不变，已有 RTL/TB 需重新生成。
- 验证：两种架构组合时钟 Verilator 穷举回归通过，覆盖 32 种输入电平及
  单选、全零、多选和静止时钟下的选择变化；3/6/12 候选平衡树分别覆盖
  4096 种选择输入和 16 种时钟电平模式，全部通过。5 项生成回归通过，
  original PIPE 的 bifurcate/finegrain 仅路由及选择生成文件基线变化，
  PHY-input 的 maxpclk 和 DPR 基线保持原值。
  本地 Starsky 输出已重新生成并通过本次自检仿真，时钟复位图按完整连线同步更新。
- 本地构建 3.0.7 wheel 与源码包，独立 Python 3.12 环境安装验证通过：CLI 六种生成组合、
  Qt 四种时钟/DPR 组合、资源/文档/前缀/flat 接口；9 项打包测试通过。
  源码通过 Git 提交并推送；wheel 保存在本地 dist/，未上传 PyPI 或创建远端 Release。

## 3.0.6（2026-11-16）

### 2026-11-16：修复 Qt 单元格编辑错误与 LaneMapping 编辑框错位

- 普通配置表和 lane mapping 的 mode 列编辑器改用公开 Qt API 构造样式参数，
  避免对 Qt 默认 delegate 在 C++ 中创建的 `QLineEdit` 调用受保护的
  `initStyleOption()`，修复双击编辑时的 `no access to protected functions`
  回调错误。
- 单元格编辑框改为贴合单元格边界，通过内部文字边距保持绘制与编辑的文字位置，
  避免 mode 编辑框越过单元格边界。LaneMapping 的 lane 列也使用同一布局流程，
  避免默认样式和全局控件高度造成编辑框下移或缩窄；lane 数据编辑时保持居中。
- 兼容性与迁移：配置文件和 RTL 输出不变；已安装用户需重新安装本次源码构建，
  关闭旧进程后重新启动 GUI。版本号仍为 3.0.6。
- 验证：Linux/Python 3.12、Qt offscreen 下，新增 4 项测试通过，覆盖默认
  delegate 编辑器布局/提交、双击输入提交和原生文字边距（有/无边框、只读及样式表）；
  应用实际样式和全局控件高度时的 mode/lane 编辑框边界、居中与滚动后定位；
  现有失焦提交、已删除编辑器重布局及 lane 双击编辑 3 项回归通过，共 7 项。
- 本次提交源码、测试与版本记录，并在本地重新安装验证；版本号仍为 3.0.6，
  未上传安装包或创建远程 Release。

### 非 DPR 组合时钟选择与公共 clock mux

- 两种 PCLK 架构下，非 DPR 的 PCLK、反馈时钟及 RXCLK 均改为组合时钟选择，
  RX 归属直接使用组合译码，不再强制经过 RXCLK 域同步器。
- 新增公共模块 `common/pipe_lane_clk_mux.sv`，接口为 `clk0/clk1/s/clk_out`，
  默认实现为 `assign clk_out = s ? clk1 : clk0;`。多路 one-hot 选择用该模块级联，
  RXCLK 的未选分支接 0；单源直连和 DPR 的无毛刺切换保持原有行为。
- wrapper 预留 `PIPE_USE_CLKMUX_CELL` / `PIPE_CLKMUX_CELL` 宏，后续替换内部实现
  或适配 `A/B/S/Q` 端口即可接入 standard cell。模块、文件、宏命名前缀同步支持。
- 原生成时钟路由模块改名为 `pipe_lane_clk_router`，避免与公共模块重名。
  同步更新生成器、实例、输出自检、filelist 及四套样例基线；common 模块数由 5 增为 6。
- 同步更新版本号、锁文件、使用指南、设计说明与安装包检查脚本；包检查脚本适配
  Qt 入口的延迟导入路径，未修改 Qt 入口的产品实现。

兼容性与迁移：顶层端口及配置接口不变。已有 RTL/TB 必须重新生成，使用新的
`flist.f`（包含 `common/pipe_lane_clk_mux.sv` 和 `src/pipe_lane_clk_router.sv`）；
直接引用旧生成路由模块的集成需同步改名。已重新生成本机已有的 bifurcate 示例输出。
非 DPR 只允许在受影响 lane 的新旧 owner 同时处于复位期间切换 `mode`，
不支持工作中的动态时钟切换。

验证结果：

- 独立 Verilator 仿真覆盖两种时钟架构，共 320 组输入/选择检查通过，
  包括保持输入时钟为高时更新选择；更新后 bifurcate 的实际 `flist.f` 检查通过，
  15 个源文件均存在且模块名无重复，旧路由模块文件已移除。
- 5 项固定样例生成回归、9 项命名前缀检查、6 项 DPR/组合选择检查通过；
  完整 RTL 集成仿真在普通测试中为可选跳过项。
- 本地 Python 3.12 独立安装检查通过：版本信息、无 Qt 的 CLI、6 组生成组合、
  flat 端口、命名前缀，以及 Qt 入口、资源、设置、文档和 4 组时钟架构/DPR 生成。
  wheel 从本次 sdist 构建，源码与资源字节一致性检查通过。
- 已知验证限制：此前完整 RTL 集成仿真的两个 DPR 组合通过，两个非 DPR 组合
  在本机 Windows Verilator 以访问冲突 `0xC0000005` 退出，尚未取得通过结果。
  此前完整 Python/Qt 回归为 437 项：432 通过、2 跳过、3 项 Qt 入口测试错误
  （缺少 `APP_ICON_PATH` / `QtWidgets` 属性及窗口关闭测试超时）。

本版本提交源码、测试与版本历史；`dist/` 下的 wheel/sdist 为本地验证产物，
未上传安装包或创建远程 Release。生成的示例输出不纳入 Git，使用配置重新生成即可。

## 3.0.5（2026-10-17 更新）

### 2026-10-17：统一 uv 源码运行方式（环境配置更新）

- 增加 `.python-version`，源码环境默认使用 Python 3.12；更新锁文件。
- 默认 uv 依赖组 `gui` 安装 PyQt5，源码目录可直接执行 `uv run plm-gui`，
  CLI 使用 `uv run plm ...`。无需 `--extra qt`；已安装 wheel 的 Qt 依赖仍为可选项。
- CLI 专用源码环境可使用 `uv sync --locked --no-default-groups` 和
  `uv run --no-default-groups plm ...`；同步帮助、README 与开发环境说明。

验证：九个项目的统一命令、解释器版本与锁文件检查通过，PLM 默认 Qt 依赖可导入；
PLM 打包与格式化/预览专项 27 项通过。全新 wheel/源码包构建、隔离安装后的
CLI/GUI 帮助及 Qt 可选依赖元数据检查通过。本轮未发布新安装包。

### 2026-10-17：命令行帮助补充启动示例（源码更新）

- `plm --help`、`generate --help`、`validate --help` 补充从源码仓库执行的
  `uv run` 示例，包括示例配置、DPR 生成和 Qt 启动方式。
- `plm-gui --help`、`plm -gui --help` 和 `run.py -gui --help` 输出帮助后退出；
  在解析帮助之后才加载 Qt，帮助不再创建窗口，也不要求已经安装 PyQt5。
- 保留 Qt 的平台等启动参数并原样传递。本次不更改生成和界面业务逻辑。

验证：7 个帮助入口、无 PyQt5 环境的 GUI 帮助及 Qt 平台参数传递检查通过；
无新增语法或静态检查问题。本轮为源码更新，未发布新安装包。

### 2026-10-17：独立仓库迁移（仓库配置更新）

- PLM 改为独立 Git 仓库，远端为 `MaNan93/plm`；源码、示例与截图的仓库内路径不变。
- 将回归、功能检查和截图工作流迁入本仓库 `.github/workflows/`，工作目录、
  路径触发条件和产物路径改为相对本仓库根目录；功能检查跟随 `main` 分支。
- 父工作区其余工具迁入 `misc/`，本项目不依赖父仓库包含 PLM 源码。

验证：工作流 YAML 结构和路径检查通过；本轮只调整仓库配置，未发布新安装包。

### 2026-10-17：代码审查问题修复与交互性能优化（源码更新）

- 保存与生成使用可重入的进程间工作区锁，覆盖磁盘修订检查、配置保存、输出替换与
  回滚；并发写入会报告工作区忙。自动维护的 `.plm-lock` 已加入忽略及打包排除规则。
  新配置安装和旧配置恢复同时失败时，保留旧配置备份并报告恢复位置。
- 修复项目置顶导致行控件被延迟删除、乱序 mode 的错误定位、保存点被前缀输入的
  撤销合并覆盖，以及表格、LaneMapping、项目菜单关闭后对象仍持续累积的问题。
- 迁移本仓库 `test/` → `examples/` 的路径偏好，包括置顶、归档、最近打开与项目路径；
  保留已有目标偏好，不合并仍存在的旧项目或同名外部工作区。
- 统一核心与编辑器的重复 CSV 表头检查；保留未知架构/PCLK/总线选项供草稿校验，
  防止保存后静默回到默认值。纯十进制整数支持前导零，不将其解释为八进制。
- 普通生成也检查格式化前后的词法标记，拒绝字符串内容或运算符边界变化。
  TB 对暂时无 lane 的控制器使用固定 base lane 计算 `tie_off=lane0`，并为自定义
  信号提供来源相关激励；四套回归样例只更新 TB 基线，RTL 内容保持一致。
- 校验复用一份生成计划并保留磁盘 CSV 的原始身份；控制器未改变时跳过调色板重建。
  工具参数行按需创建编辑控件，保留草稿、键盘导航与主题切换后的焦点状态；
  同时修复 OptionSwitch 以生成器传入选项时的重复消耗。

验证：新增 18 项回归通过；完整回归 436 项，434 通过、2 项可选 RTL 仿真跳过。
另在 WSL / Verilator 5.050 下，对暂时无 lane、动态 lane0 tie-off、自定义收发信号
完成两种时钟架构 × DPR 开关的 4 组实际仿真，全部 PASS。
Windows 原生 Qt 在 1 / 1.25 / 1.5 / 2 倍缩放下的 176 个页面状态检查通过，
并同步更新 `docs/screenshot/` 当前图库。
Windows 原生 Qt 的工具页换肤首帧中位数由约 291ms 降至 123ms（各 2 次采样），
控件数从 711 降至 426；该测量用于比较本机改动，不作为跨机器时限保证。
本轮为源码修订，本地 wheel/源码包仅用于验收，未发布新安装包。

### 2026-10-17：当前文档同步（文档更新）

- 增加 `examples/README.md`，列出四套示例、CLI 所需选项、Makefile 用法及
  从旧 `test/` 目录迁移的方法；补充源码启动与安装包用户的路径区别。
- 更新 README 与文档索引中的启动、性能测量、截图及完整发行包检查命令，
  说明回归基线、可选 RTL 仿真和示例输出的目录职责。
- 更新包内 CLI/Qt 指南，说明生成参数和命名前缀的来源、Qt 示例发现与旧目录
  兼容方式、三个命名前缀及主题切换；架构文档补齐现用组件和编辑对齐行为。

验证：核心、CLI 与文档专项 59 项全部通过；14 份 Markdown 的 36 个本地链接、
四套示例路径和 7 个文档命令入口检查通过。本轮只更新文档，未构建或发布新安装包。

### 2026-10-17：可编辑示例迁至 examples（源码与目录更新）

- 将 `test/<示例>/config/` 改为 `examples/<示例>/config/`，保留所有配置内容和
  工作区标记；`tests/fixtures/` 继续保存独立的自动回归基线。
- CLI 按名称从 `examples/` 解析，`--config dpr` 等调用不变；显式引用仓库旧
  `test/<示例>` 路径的命令需改为 `examples/<示例>`。任意外部工作区路径仍可使用。
- Qt 从 `examples/` 发现示例，并兼容已有的旧 `test/`、`configs/` 工作区；
  项目重命名和删除使用同一组允许目录，保持路径边界及工作区标记检查。
- 更新 Makefile、文档、临时测试/性能项目路径、生成输出忽略规则与源码包排除检查。

验证：完整回归 418 项，416 通过、2 项可选 RTL 仿真因未启用而跳过，无失败。
CLI、项目服务和打包专项 25 项通过；按名称调用的 4 套实际示例、Makefile 列表与
生成命令检查通过，44 个页面状态通过。wheel / 源码包内容检查与独立安装的
CLI/Qt 生成检查通过。15 个示例文件原样迁移，未发布新安装包。

### 2026-10-17：目录与资料整理（源码及文档更新）

- 删除 245 个已跟踪的过期文件：历史截图与副本、阶段提示词/审查报告、旧性能
  数据、旧代理记忆，以及示例工程中可重新生成的 RTL/TB。
- 清理本地旧构建、1.0.5 安装包、日志、字节码及工具缓存，共计 1514 个文件、
  约 95 MB；清理使用 Windows 回收站，保留 `.venv`、现用源码、示例配置和测试基线。
- 保留单一 `docs/screenshot/` 最新图库，重拍 43 张图片；增加文档/目录索引，
  更新过时的 Signals 图标、日志显隐和架构说明，补齐生成产物的忽略规则。

验证：核心、CLI、打包与文档专项 67 项全部通过，现存本地文档链接检查通过，
43 张截图生成完成。wheel 和源码包构建、内容检查及独立安装后的 CLI/Qt 生成
检查通过。示例输出可由 `make` 或 CLI 重新生成；配置无需迁移，未发布新安装包。

### 2026-10-17：冗余实现清理（源码更新）

- 删除始终隐藏的旧底部日志条、摘要同步调用与信号，以及相应样式和尺寸常量。
  日志继续使用标题栏开关和面板内的清空按钮，保留动画、失败展开及高度记忆。
- 删除已停用的 Artifacts 渐变阴影控件及其事件过滤，抽屉保留现用的平面边框。
- 删除无调用者的按钮组工厂与样式、旧调色/缩放辅助函数、整屏截图函数，
  以及只写不读的光标缓存、输出状态副本和过期常量。
- 清理依赖旧控件的测试断言，继续验证实际日志状态、抽屉边界与页面布局；
  缩放脚本改为检查现用的标题栏日志入口。

验证：完整回归 417 项，415 通过、2 项可选 RTL 仿真因未启用
`PLM_RUN_RTL_SIM=1` 跳过，无失败或错误；界面专项 27 项、Windows 原生四档
缩放 176 个页面状态、43 张页面截图检查通过。源码编译、Ruff F/E9 与差异检查
通过。配置与生成接口不变，无需迁移，未发布新安装包。

### 2026-10-17：表格编辑对齐同步（本地源码更新）

- 文本编辑器创建时读取单元格的对齐角色，定位时同步样式选项的对齐方式，
  修复右对齐数字或居中文本进入编辑后跳到左侧的问题。
- 定位前使用当前索引初始化样式选项，避免 Qt 传入的默认左对齐覆盖单元格对齐。

验证：深浅主题下左、右、居中共 6 组实际编辑及窗口缩放检查通过；文本像素与
Esc 取消、已删除控件重布局、编辑中关闭与保存 3 项回归通过。配置无需迁移，
本次为本地源码更新，未构建或发布新安装包。

### 2026-10-17：Signals 选项切换微标（本地源码更新）

- OptionSwitch 将常驻双向箭头改为 12px、`text_sub` 色的下拉微标：静止隐藏，
  悬停沿用现有 150ms 动画淡入/淡出，键盘聚焦时完整显示。
- 文字始终预留图标宽度与间距，显隐不改变排版；绘制图标后恢复画笔透明度，
  保留禁用态透明度及主题切换刷新。点击、空格、方向键切换语义不变。

验证：OptionSwitch 与 Signals 撤销/保存专项共 3 项通过；深浅主题共 10 个实际
绘制状态检查通过，覆盖静止隐藏、阈值、半透明、悬停、Tab 聚焦及文本布局稳定。
本次仅修改本地源码与更新记录，未构建或发布新安装包。

### 2026-10-16：第五阶段界面收口（本地源码更新）

- 隐藏底部折叠日志条，保留标题栏日志开关、展开高度记忆及生成失败时自动
  展开；动画结束时立即回收分隔器手柄，消除偶发的 6px 底部空隙。
- LaneMapping 单元格与行头菜单统一为带矢量图标的中文插入、删除操作。
- 设置和文档复用主配置页的圆角画布与外边距；返回按钮置于卡片内并与分类
  标签左对齐，切换页面时外框位置与圆角像素保持一致。
- 修正文本单元格编辑器的尺寸、边距和文字位置，保留原生文本内缩；项目名
  重命名与原标签共享字号、字重及对齐，顶部标题同时保留相邻状态与路径位置。
- 深色主题改用炭黑和中性冷灰，并调整辅助文字、按钮交互色与状态色。

验证：最终本地全量回归 417 项，415 通过、2 项可选 RTL 仿真因未启用
`PLM_RUN_RTL_SIM=1` 跳过，无失败或错误。新增 6 项回归在 Windows 原生
100%、125%、200% 缩放下全部通过，共 18 次专项执行、108 张验证图片；
日志与侧栏边距场景连续复验 20 次通过，完整页面截图 43 张。暗色中性背景的
文字最低对比度为 4.94:1，主按钮文字最低为 4.74:1；源码编译与差异检查通过。
配置格式不变，无需迁移；本节为前次提交后的本地修改，未构建或发布新安装包。

### 2026-10-16：界面一致性与交互整改（源码更新）

- 统一表单标签列、设置页内容宽度、分类下划线、标题和保存状态样式；控制器
  色块保留编号、按名称省略并自动换行，补齐表格行操作图标。
- 整合收起日志栏及清空按钮，调整控制器色板间距；标题栏新增可持久保存的
  明暗主题切换按钮，并同步已打开的设置页且保留其他设置草稿。
- 移除 Artifacts 抽屉遮罩阴影，修复搜索清除按钮的原生尺寸与垂直居中，
  统一复选框边框、勾选和禁用样式，简化“添加行”按钮文字。
- 修复截图脚本临时项目路径解析，新增 `docs/screenshots/2026-10-16-r0/`
  截图资料、索引和任务说明，清理旧的独立界面图片。

验证：最终本地全量回归 411 项，409 通过，2 项可选 RTL 仿真因未启用
`PLM_RUN_RTL_SIM=1` 跳过；Windows 原生 100%、125%、200% 缩放各 8 项
交互与像素专项全部通过，共 24 次执行、108 张验证图片。源码编译及差异空白
检查通过。配置格式不变，无需迁移；本次提交源码与资料，未构建或发布新安装包。

### 2026-10-16：失焦结束编辑（源码更新）

- 修复点击标签或空白区域时，表格单元格及顶部、侧栏项目重命名仍停留在编辑
  状态的问题：点击编辑框外部会提交当前输入并退出编辑，名称未修改时也会退出。
- 保留编辑框内部点击、输入框右键菜单和 Esc 取消；焦点处理随窗口显示、关闭
  注册和移除，不改变配置格式，无需迁移。

验证：新增 4 项交互回归在 Windows 原生窗口与 Qt offscreen 下均通过，覆盖
三张表格、两处重命名、名称未修改、编辑框内部点击、右键菜单、Esc 取消和窗口切换。
完整 Qt 回归 270 项全部通过，源码编译检查通过。本次为本地源码修复，未构建发布安装包。

### 2026-10-16：方案逐项收尾与 CI 修复（源码更新）

- 文档标题采用 18/15/14px 层次，增加品牌色装饰条和原生可选择文本下方的圆角
  深色代码块，代码块与紧随其后的表格保留间距；Diff 删除区域改为更淡底色，
  保留独立行号区及前景对比度。
- 收起日志增加清空按钮，清空同时重置状态摘要；数据行与表头补上细分割线。
- 主按钮补齐可读的按压色，并修复禁用后悬停仍被主色覆盖的问题。
- 根据 macOS 实测结果修复 Generation 两张卡片输入框错列：显式设置表单左对齐，
  按标签实际尺寸提示统一列宽，按控件外框布局，避免原生样式与中文字体造成起点偏差。
  外框布局策略在原生样式初始化完成后应用，避免初始化时安装的控件边距覆盖它。
  标签变宽后同步重算两张卡片的布局缓存，修复窄窗口仍复用旧 120px 列宽的问题。
- 动画回归等待实际完成信号，分隔条悬停检查先等待日志展开，消除平台时序差异。
  中间帧检查使用可控动画时间轴，单击涂抹等待实际变更信号；CI 在全量之前先检查这些边界。
- 未安装 Verible 的机器也可生成全部界面截图，验证缺失工具提示和空结果。
- 修复远端 RTL 仿真 CI 的 `sample_data` 导入失败，并补跑独立 PERST 路由仿真。
  回归矩阵增加 macOS / Python 3.12，三平台输出四档缩放报告与截图，截图任务上传完整图库。

最终验证：源码 `91f0c51` 的远端回归 8 个任务全部通过，另有完整截图任务通过。
Windows / Linux 的 Python 3.9、3.12 和 macOS 的 Python 3.12 五组全量各
393 项，391 通过、2 项可选仿真跳过；独立 RTL 任务实际执行 DPR/PERST 仿真通过。
三平台四档缩放各 176 个页面状态、合计 528 个状态通过，Windows / Linux wheel
构建及包检查通过。最终 43 张截图及索引位于 `docs/screenshot/`，尺寸与清单一致。
回归链接及逐项完成表见 `docs/UI_REDESIGN_CHECKLIST.md`。

本轮先前本地验证：Windows 全量 391 项，389 通过、2 项可选仿真跳过；WSL Linux 开启
Verilator 后全量 391 项全部通过。随后补充表格间距回归，两平台文档专项各 3 项通过，
两平台工作区交互专项各 13 项通过。Windows 与 WSL Linux
四档缩放各 176 个页面状态通过，Linux 无 Verible 环境的完整 43 张截图生成通过。
逐项实施记录见 `docs/UI_REDESIGN_CHECKLIST.md`，远端各任务结果见相应提交的 Actions。
主题切换完整帧中位数：主界面 89ms、参数页 175ms、预览页 197ms、文档 153ms。
后续平台修订的 Windows Generation 26 项、主题 16 项、通知 6 项通过；
Linux 的对齐/分隔条专项 2 项、通知 6 项通过。完整截图与图库清单一同提交。
配置无需迁移，未发布新安装包。

### 2026-10-15：日志动画与真实格式化预览（源码更新）

- 日志展开/收起增加 200ms 动画，可连续点击反向切换，保留高度记忆与失败时自动展开。
- Formatter 增加可编辑源码与结果双栏预览，后台使用当前未保存路径和参数调用真实
  Verible；250ms 防抖并丢弃旧结果，切走停止排队，不自动保存设置或写入项目。
- 交互预览限制 64 KiB、超时 3 秒；缺失工具、无效参数、语法错误或异常输出会清空
  旧结果并提示原因。生成器继续沿用原有格式化超时和失败回退行为，无需迁移。
- 保存时自动定位被分类或预览页隐藏的无效整数参数；截图脚本增加深浅主题预览页。
- 窗口退出子进程测试改用当前 Python 解释器，消除测试对本机 `uv` 命令的依赖。

验证：Windows 全量 387 项测试，385 通过、2 项可选 Verilator 仿真跳过；
100%、125%、150%、200% 缩放共 176 个页面状态检查通过，43 张页面截图检查通过。
WSL Ubuntu 的 Qt offscreen 全量 387 项测试同样 385 通过、2 跳过，四档缩放的
176 个页面状态通过；Linux 抓图借用 Windows 字体，未做 macOS 原生验证。
本机 Verible 验证未保存缩进参数确实改变输出、无效 SV 返回错误。六次主题切换完整帧
中位数：主界面 101 ms、参数页 173 ms、预览页 186 ms、文档 145 ms。
详见仓库 `docs/ui_polish_validation_2026-10-15.md`。本次提交源码，未构建发布安装包。

### 2026-10-15：工作区布局与编辑入口调整（源码更新）

- 日志默认收起为 34px 状态条，生成开始或失败时展开；再次展开恢复上次调整的高度。
- 增加项目路径与保存状态，配置标签改为下划线；Controller/Signals 增加行操作、
  复制与搜索，过滤不修改配置。复制时生成不重名的编号与名称，保留撤销、校验和右键操作。
- LaneMapping 合并通道数与画笔工具栏，按实际背景和选中/悬停叠色计算可读字色。
- Generation 按架构与命名分组；通用设置收拢为卡片；Formatter 支持分类和跨分类搜索，
  保存保留隐藏参数。文档改为最大宽度可收缩容器，支持 960 × 640 窗口。
- 保留配置格式、信号方向、架构/PCLK 联动及 RTL/TB 生成语义，无需迁移。

验证：全量 377 项测试，375 通过、2 项可选 Verilator 仿真跳过；新增 8 项交互回归。
原生 Windows 深浅主题及窄窗口截图检查通过。主题切换完整帧耗时中位数：
主界面 83 ms、通用 85 ms、工具 182 ms、文档 147 ms，保持上一轮性能改进。
Ruff F/E9 与 `git diff --check` 通过。详见仓库 `docs/ui_redesign_2026-10-15.md`。
本次提交源码，未重新构建发布安装包。

### 2026-10-15：深浅主题切换性能修复（本地源码修改）

- 切换主题时暂停顶层窗口重绘，卸载旧样式表后安装目标样式，避免 Qt 5
  对缓存控件及其子树反复应用样式、重复计算字体和表格布局。
- 保留原本禁用重绘的窗口状态；继续保留未保存编辑、选区、撤销历史、
  滚动位置及日志，并刷新图标、语法高亮、差异和文档颜色。
- 新增可复测的主题性能脚本和样式事件数量回归测试。Windows 原生 Qt 5.15.2
  下六次交替切换的完整帧耗时中位数：主界面 413 → 90 ms，工具页
  1,029 → 178 ms；工具页样式变更事件从 9,118 次降至 1,368 次。

验证：主题专项 16 项测试通过；全量 369 项测试，367 通过、2 项可选
Verilator 仿真跳过；原生 Windows 深浅主题截图检查通过。
修改涉及的 Python 文件通过 Ruff F/E9 检查，`git diff --check` 通过。
详见仓库 `docs/theme_switch_performance_2026-10-15.md` 与对应基准 JSON。
本次只修改本地源码，未重新构建或发布安装包；配置无需迁移。

### 2026-10-15：第一阶段 Qt 界面现代化（源码提交）

- 界面改为 13px 字号、32px 控件、16px 图标和 6px 控件圆角；保留 56px 折叠轨道、44px 标题栏及 16px 面板外圆角。
- 使用清爽中性色阶及统一面板边框，导航按钮与项目行继续共用图标、文字对齐基线。
- Generation 输入控件最大宽度为 360px，生成操作条保持可见；Formatter 按参数内容分配列宽并限制整体宽度。
- 日志显式使用等宽字体，清理开发占位标题，统一生成及前缀文案，并保留折叠导航的辅助名称。
- 更新对应的尺寸、颜色、路径省略和布局回归断言。

验证：全量 347 项测试，345 通过、2 项可选 Verilator 仿真跳过；Windows 下
125%、150%、200% 缩放检查与截图验收通过，Ruff F/E9 和 `git diff --check` 通过。
本轮更新为源码提交；10 月 13 日的本地 wheel/sdist 未包含上述 UI 改动，本轮未重新构建安装包。

### 2026-10-13：本地打包

从 `3.0.4` 升级为 `3.0.5`，基于当前源码重新构建本地 wheel 和 sdist。
同步包版本、锁文件、安装示例及独立 wheel 校验脚本中的版本断言。
本次版本更新不改变 CLI、Qt 界面或 RTL/testbench 生成行为，无需迁移配置。

验证：CLI、打包及生成回归共 24 项测试通过；使用独立环境检查 wheel/sdist
源码与资源、CLI 生成及 Qt 界面。当时仅完成本地构建，未单独提交或发布。

## 3.0.4（2026-10-11）

发布日期：2026-10-11。从 `3.0.3` 升级为 `3.0.4`。本版只调整 Qt 前端的面板层次，
功能、核心生成器和生成结果不变。

3.0.3 的靛蓝色板下，白色面板与背后的底色只有 1.13:1 的对比度，配置面板、输出面板、
产物面板和底色读起来像一整片；设置页和文档页则是整块白底直接贴着侧栏。

- 面板背后的底色（侧栏、标题栏）加深为 `#DDE2F3`，与白色面板的对比度提高到 1.29:1。
- 配置面板和输出面板加 1px 外框（`#BCC5E3`）。
- 设置页和文档页改为与配置面板同样的带外框圆角面板，返回按钮留在面板上方的底色上。
- 产物面板的外框加深，工具栏底色加深，并在左缘向配置面板投下一道柔和阴影。
- 侧栏选中项改为白色底，悬停色加深，两者在加深后的底色上都能分辨。
- muted 文字色加深为 `#596088`，在加深后的底色上保持 4.5:1 以上。

验证：全量 347 项测试，344 通过，2 跳过，1 失败（macOS 下的路径省略用例，与本版无关）。
界面在 offscreen 模式下逐页截图核对。

## 3.0.3（2026-10-11）

发布日期：2026-10-11。从 `3.0.2` 升级为 `3.0.3`。本版只改 Qt 前端的界面和文档，
核心生成器、CLI 和生成的 RTL/testbench 不变。

### 界面

- **配色改为靛蓝色板。** 主色 `#4F46E5`，侧栏、标题栏、表头和输入框的灰色带上主色
  的色调，与白色内容区拉开层次；次要文字和 Lucide 图标随之一起带色调。取值与对比度
  记录在 `docs/color_scheme_recommendation.md`。
- Generate 按钮挪到 Generation 页左下角，产物面板打开时不再被盖住。
- 表格下方新增错误摘要条：显示第一条错误和错误总数，点击跳到出错的单元格。
- 没有打开项目时四个配置页只能查看、不能编辑。
- 文档页的分页标签改为中文：使用入门、配置文件、生成命令。

### 修复

- 切换项目后，输出面板底部仍显示上一个项目的“生成完成：N 个文件”。
- 文档页里代码块前一段正文被染成代码块底色，代码行之间有条纹，末尾多一行空行。
- 设置页“浏览…”按钮文字被裁切。
- 侧栏长项目名被硬截断；现在显示省略号，悬停显示全名。
- Generate 按钮禁用时外观与可用时相同。
- 输出状态标签显示为方角。
- 设置页和文档页盖住了窗口右下角的圆角。
- 产物面板标题把文件名从中间省略（`pipe_...te.sv`），难以区分；现在保留尾部。

### 文档

- `qt_frontend_guide.md`：按实际界面改写了项目管理、lane 分配方式、lane 数选择、
  数值格式、Formatter 默认值、预览入口和设置分页名称等描述。
- `tool_usage.md`：补上三个前缀参数；注明“切换无重叠”“空窗值无毛刺”只在开 DPR 时
  成立，以及不开 DPR 时切 mode 的复位要求；修正目录树、章节编号（原 5–8 节改为
  4–7 节）和 staging 目录位置。

### 验证

`QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests`：347 项，
344 通过，2 跳过，1 失败（macOS 下的 `test_toolbar_path_tracks_selection_and_elides_without_moving_buttons`，
与本版改动无关）。界面改动另在 offscreen 模式下逐页截图核对；未在 Windows/Linux
字体和真实显示器上核对。

## 3.0.2（2026-10-11）

发布日期：2026-10-11。从 `3.0.1` 升级为 `3.0.2`。本版只改 Qt 前端和生成
日志的输出方式，生成的 RTL/testbench 文本不变。

### 修复

- 校验错误标到错误的 controller 行：`controllers.csv` 的行不按 `ctrl_id`
  排序时，3.0.1 会把错误标在别的行上。
- 有未保存修改时切换项目并选择"保存"后，侧栏高亮停在旧项目。
- 在标题栏重命名项目失败（如目标名已存在）后，标题仍显示新名字。
- `test/`、`configs/` 下 CSV 不在 `config/` 子目录里的目录不再出现在
  项目列表中（它们本来就打不开）。
- 生成日志改为通过回调收集，不再在工作线程里重定向进程级 `sys.stdout`。

### 行为变化

- **保存不再要求校验通过。** 表格里有不合法的格子也能存盘，校验结果照常
  显示；生成仍要求配置合法，并在失败时定位到出错的单元格。不能写入的
  前缀（如含路径分隔符的 `file_prefix`）仍会拒绝保存。
- Generate 按钮和输出状态固定在 Generation 页底部，不随表单滚动。
- 前缀输入框里连续输入算一步撤销，不再每个字符一步。
- 新增的 mode 行使用下一个空闲的 mode 编号，并复制上一行的 lane 分配。
- 外部编辑器设置可以带参数（如 `code -g`）。
- 未保存内容的校验信息不再带内部占位路径 `<editor>/config/`。

### 验证

`QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests`：341 项，
338 通过，2 跳过，1 失败（macOS 下的 `test_toolbar_path_tracks_selection_and_elides_without_moving_buttons`，
与本版改动无关）。未在无合成器的 X11 环境下验证无边框透明窗口。

## 3.0.1（2026-10-11）

发布日期：2026-10-11。从 `3.0.0` 升级为 `3.0.1`。本版去掉了 `--sel-mode`
并把顶层参数改为 `localparam`，已有的命令行脚本和例化代码需要按下面的
迁移说明调整。

### 选择方式改为由 DPR 决定

`--sel-mode` 参数、Qt Generation 页的"选择方式"下拉框和 `gen_flags.txt`
的 `sel-mode` 键已移除。开 DPR 时选择信号走 `sync`，不开时走 `comb`。
不开 DPR 时只能在受影响的 lane 处于复位时切换 `mode`。

迁移：命令行去掉 `--sel-mode`；旧 `gen_flags.txt` 里的 `sel-mode` 键会被
忽略，下次保存时消失。不开 DPR 的配置重新生成后，`pipe_lane_mapper`、
`pipe_lane_mapper_connection`、`pipe_lane_sel_gen` 的 `SEL_SYNC` 默认值从
`1'b1` 变为 `1'b0`。

`pipe_lane_mapper` 和 `pipe_lane_mapper_connection` 的 `NL`、`NC`、`SEL_SYNC`
由 `parameter` 改为 `localparam`：它们由生成时的配置固定，例化时不能再
覆盖。迁移：例化这两个模块时去掉 `#(...)` 参数列表。

不开 DPR 时生成的 testbench 改为先拉低相关 controller 的复位再切换
`mode`，并新增监视块：在未复位的 lane 上切换 `mode` 判 FAIL。生成的
可综合 RTL 不含断言。

### 其他改动

- controller 数量与最小颗粒度不对齐由报错降为警告，警告显示在报告开头的
  `Warnings` 段；`--quiet` 生成时打到 stderr。x16 拆成 x8+x4+x4 这类
  三个 controller 的拓扑现在可以生成。
- CSV 接受 UTF-8 BOM（Excel 的"CSV UTF-8"导出）。
- `--arch` / `--pclk-mode` 只传一个时自动补全另一个。
- `ctrl_id`、`max_width`、`width`、`mode`、lane 单元格只接受纯十进制；
  `safe_state`、`tie_off` 只接受十进制或 `0x`/`0b`/`0o` 字面量。`0_4`、
  `+1` 这类写法现在报格式错误。
- 全直连拓扑（如单模式配置）下 `pipe_lane_sel_gen` 的 `sel_tgt` 不再无驱动。
- 校验错误定位到正确的 controller 行（名字互为前缀时不再错位）。
- 生成时的暂存目录建在工作区内，不再要求工作区的父目录可写。
- `--config` 路径下找不到 CSV 时一律报错，不再回退到包内置配置。
- 删除 `test/quad` 示例（非法拓扑反例保留在 `tests/fixtures/samples/quad`）；
  `test/bifurcate` 的 controller 名和 mode 行顺序整理。

### 验证

`QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests`：332 项，
329 通过，2 跳过，1 失败（macOS 下的 `test_toolbar_path_tracks_selection_and_elides_without_moving_buttons`，
与本版改动无关）。四套示例 × 两种时钟架构 × 开关 DPR 共 16 种组合：
Verilator `-Wall` lint 无诊断，生成的 testbench 仿真全部 PASS。未安装
verible，格式化路径未覆盖。

## 3.0.0（2026-10-10）

发布日期：2026-10-10。当前开发版本从 `2.0.8` 升级为 `3.0.0`。
本次合并包含 `plm-ui-refactor` 分支尚未进入 main 的界面、生成器和测试改动。
由于生成 RTL 的复位端口接口发生变化，采用大版本号。

2026-10-10 修订：`perst_n` 限定为 serdes 的 MAC→PHY 复位；
三类前缀自动补齐末尾 `_`；差异比较采用带红绿底色和双行号的 GitHub 风格。

### 新增独立的 perst_n 复位

`perst_n` 仅适用于 `serdes` 架构，是 MAC→PHY 方向的低有效复位。
它与原有 `rst_n` 使用相同的控制器归属选择和 DPR 覆盖规则，
但两路信号独立，互不影响。新增端口如下：

| 位置 | 新端口 | 用途 |
| --- | --- | --- |
| 顶层及 connection wrapper | `<controller>_perst_n` | 每个控制器的低有效复位输入 |
| 顶层及 connection wrapper | `phy_perst_n[NL-1:0]` | 每条 PHY lane 的低有效复位输出 |
| 启用 DPR 的顶层及 wrapper | `dpr_perst_n` | DPR 通路的低有效复位输入 |
| reset mux 内部 | `ctrl_perst_n` / `phy_perst_n` | 按 lane group 路由第二路复位 |

这些端口适用于 serdes 的 bus/flat 接口和 `pclk_as_phy_input` 模式。
`original_pipe` 不生成这组复位端口、内部连线及 testbench 检查。无需在
`pipe_signals.csv` 增加复位行。复位通过原始目标归属 `dec_tgt` 路由；
多源选择无有效归属时输出为 0，DPR 被选中时采用 DPR 复位输入。
单源、无 DPR 的 lane group 继续直接连接唯一控制器，与原有 `phy_rst_n` 相同。
原有选择同步和时钟切换仍使用 `ctrl_rst_n`。

生成的 testbench 连接新端口，并检查各模式下的归属、独立脉冲、释放和
DPR 覆盖，统计新增 `err_perst` 类别。名称校验会阻止用户信号与这些固定端口冲突。

### Generation 命名前缀

Generation 页面新增三个输入框，保存到工作区 `config/gen_flags.txt`：

| 设置 | 作用范围 | 示例 |
| --- | --- | --- |
| `module_prefix` | 模块、公共模块、package、testbench 名称及引用 | `soc` → `soc_pipe_lane_mapper` |
| `file_prefix` | 所有生成的 `.sv` 文件及 flist/makefile 引用 | `rtl` → `rtl_pipe_lane_mapper.sv` |
| `macro_prefix` | 五个 PLM 宏及对应编译 define | `SOC` → `SOC_DUMP_FSDB` |

宏清单为 `PIPE_USE_ICG_CELL`、`PIPE_ICG_CELL`、`PIPE_USE_CLKOR_CELL`、
`PIPE_CLKOR_CELL`、`DUMP_FSDB`。三类前缀分别独立设置。
非空前缀自动补齐末尾 `_`，已有末尾 `_` 时不重复添加；空前缀保留旧名称。
配置和 manifest 保留输入值，生成名称使用补齐后的前缀。

输入框支持配置恢复、撤销/重做和修改状态。非法前缀在保存或替换生成结果前
报错；切换前缀会使旧输出过期，再生成时同步替换 RTL/TB 并清理旧文件名。
用户端口、信号、字段、实例和参数名称保持原样；`flist.f`、`makefile`、
`manifest.json` 的文件名也保持原样。

CLI 通过显式参数使用同样功能，仍不读取 Qt 的 `gen_flags.txt`：

```text
plm generate --config /path/to/workspace --module-prefix soc --file-prefix rtl --macro-prefix SOC
```

前缀的字符限制、完整作用范围和集成说明见开发文档
`docs/generation_prefixes.md`。

### 界面与代码质量

- Configuration 和 Log 内容距离窗口布局边缘保留 4 个逻辑像素。
- ArtifactsPanel 四边统一为 1 像素 `#D1D9E0` 框线、16 像素圆角；
  裁剪内部内容，修复预览背景覆盖圆角框线的问题。
- 差异预览的删除行为红色、新增行为绿色、区块标题为浅蓝色；
  同时显示旧/新行号，行号栏也使用对应底色。退出差异模式恢复普通代码预览。
- 合并已有的导航图标/文字对齐、紧凑控件、表格与弹出控件尺寸、
  bus/flat 接口选项，以及 Qt 绘制性能优化。
- 清理无用导入，修复测试等待已发出信号的竞态；Windows offscreen 测试
  在字体库为空时加载真实字体，防止无文字截图误通过。
- 增加独立的面板几何、边框像素、前缀持久化与输出、复位路由及互不干扰测试。
  Artifacts 圆角测试包含取消裁剪的负向检查，确认能发现原始问题。

### 从 2.x 迁移

1. serdes 工作区重新生成成套 RTL/TB，更新已有顶层和 wrapper 实例的端口连接。
   每个控制器接入 `<controller>_perst_n`，接出 `phy_perst_n`；启用 DPR 时
   还需接入 `dpr_perst_n`。暂不使用第二路复位时，应将其输入连接到 `1'b1`。
   original_pipe 保持原有固定复位接口。
2. serdes 不要把 `perst_n` 添加到 `pipe_signals.csv`；若已有同名自定义信号，
   需先重命名，以免与固定端口冲突。
3. 旧工作区没有前缀配置时继续使用原来的模块、文件和宏名称。
   旧前缀若未以 `_` 结尾，重新生成后会补齐分隔符；已带 `_` 的配置保持原输出。
   设置前缀后，
   外部模块引用、编译文件列表及 ICG/clock-OR 集成的宏定义应同步更新。
   生成的 makefile 会自动使用带前缀的 `DUMP_FSDB`。
4. 生成器版本改变会使历史 manifest 过期；请重新生成，不要混用新旧 RTL/TB。

### 验证与构建

2026-10-10 修订后的完整测试共 321 项：319 通过，2 项可选 RTL 仿真跳过。
前缀生成 RTL 的 Verilator 语法检查覆盖 8 种 PCLK/DPR/bus-flat 组合，均通过。
面板回归已覆盖 100%、125%、200% 缩放。

此前本机可选 `perst_n` 编译仿真的结果比较输出为 PASS，但 Verilator 进程随后
以 Windows 异常码 `0xC0000005` 退出，因此该项未计为通过。

发布构建使用 Python 3.12：先构建新 sdist，再从该 sdist 构建 wheel；
`scripts/check_wheel.py` 在独立环境中检查包内容、CLI 和 Qt 生成流程。

```text
uv build --sdist --python 3.12 --out-dir dist
uv build --wheel dist/plm-3.0.0.tar.gz --python 3.12 --out-dir dist
uv run --python 3.12 python scripts/check_wheel.py dist/plm-3.0.0-py3-none-any.whl --sdist dist/plm-3.0.0.tar.gz
uv pip install "dist/plm-3.0.0-py3-none-any.whl[qt]"
```

## 2.0.8（2026-10-10，本地构建）

- 将 Configuration 和 Log 内容到窗口布局边缘的距离统一为 4px。
- ArtifactsPanel 增加四边框线，并通过裁剪内部内容补齐圆角处被覆盖的框线。
- 重新检查代码质量，增加面板几何、边框像素、真实文字绘制及交互回归测试；
  修复信号等待竞态和 Windows offscreen 字体缺失导致的测试误判。
- Generation 新增 `module_prefix`、`file_prefix`、`macro_prefix`，
  同时支持配置保存与恢复、CLI 参数和生成结果中的名称及引用更新。
- 构建并验证 `plm-2.0.8-py3-none-any.whl`；随后增加独立 `perst_n`
  复位及其测试，并重新构建验证同版本 wheel。

该版本曾在本地构建，没有独立发布提交；上述改动与新增复位接口最终一起
进入 `3.0.0` 的发布提交 `169889d`。因此 Git 中包版本从 `2.0.7`
直接变为 `3.0.0`，本文保留实际发生过的 `2.0.8` 迭代记录。

## 2.0.7（2026-10-09）

日期：2026-10-09。Python 包版本由 `2.0.6` 升级为 `2.0.7`。

- 导航按钮的图标位置与有无文字解耦，折叠动画期间使用一致的绘制区域。
- 新增派生常量 `NAV_ICON_INSET`，使图标在展开态和折叠态都对齐到 56px 折叠轨道的中心。
- 项目行使用相同的内边距和图标文字间距，文件夹图标与其他导航图标对齐，项目名称与其他导航文字对齐。
- 移除折叠态专用 padding 补丁，保留 32px 按钮、原有导航布局及标题栏切换按钮位置。
- 窗口截图像素回归覆盖全部导航项、全部项目行及双向动画；实际 Windows 窗口截图已验收。

完整测试：282 项，280 通过、2 项跳过。

```powershell
uv build
uv run python scripts/check_wheel.py dist/plm-2.0.7-py3-none-any.whl --sdist dist/plm-2.0.7.tar.gz
```

发布提交：`25c2899`；同版本后续改动：`8aa6f51`。

## 2.0.6 / r6（2026-10-09）

日期：2026-10-09。Python 包版本由 `2.0.5` 升级为 `2.0.6`。

### 本轮改动

- 修复 Qt 主窗口、标题栏、导航栏及 Artifacts 面板的布局和折叠交互；统一尺寸、字体、图标及表格卡片样式。
- 缓存按钮尺寸和窗口阴影，合并表格更新与校验，减少项目加载时的重复处理。
- 设置页按需创建 Formatter 参数表；文档在独立文档对象中完成解析和格式化后一次显示，缩短打开时间。
- 实施统一冷灰色板，区分浅蓝选中态、灰色 hover 和交替行；修正 muted 文字对比度并移除 QSS 硬编码色值。
- Generation 页和 CLI 新增 Connection 总线类型选项 `bus` / `flat`，默认 `bus`。
  - `bus` 保持现有二维数组 `logic [W-1:0] a [0:NL-1]`。
  - `flat` 将每个端口展平为一维向量 `logic [NL * W - 1:0] a`；lane 0 位于低位，lane i 对应 `[i * W +: W]`。
  - 保留各控制器独立端口，选择会保存到工作区，并参与生成状态和撤销/重做。

### 构建与验收

```powershell
uv build
uv run python scripts/check_wheel.py dist/plm-2.0.6-py3-none-any.whl --sdist dist/plm-2.0.6.tar.gz
```

发布检查覆盖包内源码及资源一致性、独立环境中的 CLI 和 Qt 入口、两种 PHY 架构、DPR、flat Connection 端口、设置页及文档页。

Git: `fda1026`.

## 2.0.5（2026-10-08，后续沿用至 r4）


- 增加项目重新加载功能，重新读取磁盘配置并将输出标记为过期，下一次生成强制刷新。
- 修复项目菜单打开期间操作按钮隐藏、悬停状态和菜单边缘/阴影等问题。
- 同版本后续调整全局字体、控件、表格、下拉菜单、项目行及间距，统一紧凑布局。
- r4 继续统一桌面 UI 和交互，修复 Formatter 行内控件初始高度，
  清理无调用方的 API 及已被校验禁止的多源 Controller PCLK 生成分支。

发布提交：`cb5a79f`；紧凑界面改动：`54ccc0f`。
后续 r4 改动详见本节下文；r4 改动期间包版本仍为 `2.0.5`。

日期：2026-10-09。r4 标记本轮桌面 UI 调整，Python 包版本沿用 `2.0.5`。

### 界面与交互

- 全局设计 token 统一系统中英文字体栈、16px 字号、圆角及按钮焦点底色。
- 图标使用 Lucide 官方 SVG：18px 图形、20px 居中容器，保留原始路径和线宽。
- 项目菜单和参数下拉列表共用白色圆角菜单、胶囊高亮与柔和阴影；删除项使用红色提示。
- 导航栏恢复分组分割线，项目之间留出 2px 间隔，更多按钮保持圆形焦点背景；折叠状态图标位置与展开状态对应。
- Artifacts 开关移至标题栏，图标与导航开关区分；预览面板采用暖灰底色，与配置页和日志面板分开。
- 设置、文档、通用、工具统一中文名称；次级页面返回箭头与标题组成一个完整按钮。
- 工具设置加宽并与标签页对齐；参数行背景连续，下拉框边界可见，文本框与下拉标签起点一致。
- Verible 在打开设置页面时自动检测，检测成功直接显示路径，移除自动检测按钮和重复成功提示。
- 删除和归档确认弹窗使用不透明白色背景；静态未修改状态隐藏，修改状态通过高亮标记显示。

### 验证

- 全量 unittest 共 270 项：267 通过、2 跳过，发现 1 处仍要求行内控件高 40px 的旧断言。
- 更新该断言为 40px 行内的 36px 控件后，生成集成测试 8 项全部通过；未重复执行全量测试。
- 原生 Windows 菜单测试 5 项通过，覆盖键盘选择、禁用项及取消选择；全量运行中的菜单字体跳过项由原生平台检查补充。
- Python 编译检查、提交差异空白检查通过。
- 原生 Windows 截图检查通过，包含设置、菜单、确认弹窗、折叠导航和 Artifacts 面板。

本轮提交包含 PLM 工作区的现有样例配置编辑与审查记录，以及对应的 CI 测试入口更新。

### R4 冗余代码清理（2026-10-09）

- 删除 `TopologyIndexes.widths` 对外字段及其仅供断言使用的检查；局部 `widths` 统计仍用于 `minimum_widths` 和拓扑校验。
- 删除未被使用的 `Config._min_granularity()` 转发方法，统一访问 `topology_indexes().minimum_widths`。
- 删除 `TaskRunner.submit()` 和 `submit_latest()` 无调用方依赖的 task ID 返回值；内部 `_prepare()` 仍返回 ID 并继续管理任务生命周期。
- 移除项目时显式释放 `takeItem()` 返回的 `QListWidgetItem`。
- 不改动 RTL/TB 生成逻辑、DPR、PCLK 模式、格式化逻辑以及 `test/` 示例数据。

### CI 行内控件高度修复

- Formatter 参数表行高保持 40px，ComboBox/LineEdit 在创建时就固定为 36px，供上下各 2px 内边距使用。
- 不再依赖 `ButtonSizingController` 在后续事件中把默认 40px 高度调整成 36px；这使 Linux/Windows 的最小高度断言一致。

### 不可达时钟分支清理

- `validate()` 已禁止任何 Controller 的 PCLK 源随 mode 变化，删除 `gen_decoder`、`gen_sel_gen`、`gen_clk_mux_phy_output` 和顶层连接中只服务于多候选 Controller PCLK 的生成分支。
- 保留 Controller 固定 PHY PCLK 直连；DPR 仍使用独立的 glitch-free 时钟选择器；两种 PCLK 架构均保留。
- 为保证 R4 已审核的 RTL golden hash 稳定，暂保留生成文件的静态注释与未使用接口参数，避免引入纯文本输出差异。

## 2.0.4（2026-10-08）


- 增加 `plm --version` 和统一的包版本导出，更新安装说明及发布检查。
- 修复 Artifacts 生成前后基线和差异预览，完善文件按需加载及对应回归测试。
- 调整界面样式、图标、设置和文档页面，改善生成过程中的显示与交互。
- 构建并验证 wheel 和 sdist。

发布提交：`5d4a484`。

## 1.0.5（2026-09-29，r3 检查于 2026-10-07）

初次重构提交：`c4e90f6`，重建 Qt 前端布局，包版本升级到 `1.0.5`。
以下保留当时的 r3 审查与验证记录；这些历史验证边界不代表当前版本的状态。

检查日期：2026-10-07。范围为当前 PLM 核心、CLI、PyQt5 前端、资源、内置文档和发行包。
本次沿用现有发行包版本 `1.0.5`，不变更版本号。

### 清理结果

- 删除项目悬停卡片遗留的 `hoverEntered` / `hoverLeft` 信号及发送代码；保留项目行归档、打开目录、更多菜单和重命名操作。
- 文件选择入口统一使用 `path_button`，移除 `tree_button` / `file_selector` 重复别名与重复初始化。
- 删除没有调用方的 `SHADOW_MD` / `SHADOW_LG`；保留 LaneMapping 弹出编辑器仍在使用的 `SHADOW_SM`。
- 删除没有对应控件的 `Card` 样式、重复的 ConfigTabs pane 样式和旧阴影间距注释。
- 删除闲置的 `braces.svg`、`external-link.svg`、`file.svg`，同步图标下载清单与资源测试；剩余 28 个图标均有源码引用。
- `ICON_SIZE_SM` 改为直接从设计 token 模块导入，不再通过 common 模块转导出。
- 更新内置指南中已删除的添加行工具栏、语法高亮开关、复制完整内容与文件夹工具按钮说明。

### 检查与修复

初次全量回归发现两项过时断言：卡片阴影间距、底栏状态/行数位置。
现已按 r3 行为更新断言，仍检查真实布局、无图形阴影效果、输出状态和编辑器信息。

截图脚本及 wheel 安装检查原先按同步行为使用控制器，未等待后台加载/生成完成。
现在共用 `scripts/qt_smoke_support.py` 等待工作任务与延迟校验，截图脚本也使用现行字体和图标尺寸 token。

发行包检查发现旧 `build/` 缓存将已删除的悬停卡片代码及图标重新打入 wheel。
旧缓存已移至系统临时目录备份并重新构建；wheel 检查增加前端源码/资源清单比对，
遇到缺失文件或额外旧文件会直接失败，避免发布带有过时缓存的包。

### 验证结果

| 检查 | 结果 |
| --- | --- |
| 全量 unittest | 185 项：184 通过、1 跳过；无失败、无错误，示例基线隔离方式见下文 |
| Python 源码语法与 QSS token 替换 | 通过 |
| 28 个保留图标的引用、存在和渲染检查 | 通过 |
| 截图脚本的页面、菜单和交互断言 | 通过，生成 14 张控件截图 |
| 离线构建 wheel | 通过，使用 uv 默认隔离构建环境 |
| 临时目录安装 wheel | CLI、Qt 资源、Settings、Documentation 和 4 种时钟/DPR 组合通过 |
| git diff --check | 通过 |

全量测试覆盖配置编辑、保存/撤销/重做、项目管理及恢复、异步任务、生成失败保护、
输出完整性与过期检测、文件浮层、搜索/Diff、侧栏、窗口与焦点反馈。

### 工作区数据与验证边界

本地 `test/maxpclk/config/` 中 controllers、signals 和生成参数已有用户编辑。
原样运行示例黄金文件测试时，当前配置与已提交 manifest 的配置哈希不一致。
本次没有覆盖配置或重新生成用户输出。全量复测仅在黄金文件比较用例中使用临时复制的示例目录，
并以 HEAD 中的这三个配置文件还原该用例的基线；其他用例仍使用当前工作区。
因此直接对当前工作区运行 unittest，仍会报告这一个已知示例基线不一致。

跳过的一项为需显式设置 `PLM_RUN_RTL_SIM=1` 的 RTL 仿真，未执行外部仿真器验证。
Qt 检查使用 Windows offscreen 平台，字体像素渲染有限，不能据此确认真实桌面的文字观感。
首次 wheel 冒烟子进程曾在此平台原生异常退出；开启 faulthandler、将意外弹窗转为断言后复跑通过，
原生异常的根因未确认。

### 常用复查命令

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
$env:PYTHONPATH = 'src;tests'
uv run python -m unittest discover -s tests
uv build --wheel --offline
uv run python scripts/check_wheel.py dist/plm-1.0.5-py3-none-any.whl
```

删除源码或资源后，构建前需移开旧的生成目录 `build/`，避免 setuptools 带入遗留文件。
测试与构建日志、wheel、截图均保存在系统临时目录，本次提交不包含用户的示例配置编辑。
