# 可编辑示例（Starsky 四种架构/DPR 组合）

更新日期：2026-11-30。每套示例的输入位于 `<示例>/config/`；生成后同级出现
`rtl/`、`tb/`、`sdc/`、`docs/`、`flist.f` 和 `.plm/`，生成产物不进入版本管理。自动测试使用独立的
[`tests/fixtures/`](../tests/fixtures/README.md)，不会覆盖这里的配置。

四套示例共用同一份 8 lane、4 controller、3 mode 的 Starsky 配置（`pcie0/1/2/3` 最大宽度分别为 `×8 / ×2 / ×4 / ×2`，`mode=3` 非法）：

| mode | 通道划分 | lane0–1 | lane2–3 | lane4–5 | lane6–7 |
| --- | --- | --- | --- | --- | --- |
| 0 | ×8 | pcie0[1:0] | pcie0[3:2] | pcie0[5:4] | pcie0[7:6] |
| 1 | ×4+×4 | pcie0[1:0] | pcie0[3:2] | pcie2[1:0] | pcie2[3:2] |
| 2 | ×2+×2+×2+×2 | pcie0[1:0] | pcie1[1:0] | pcie2[1:0] | pcie3[1:0] |

## 四套示例与 CLI 参数

| 示例 | 架构与 DPR 组合 | CLI 需要传入的生成选项 |
| --- | --- | --- |
| `starsky_original_nodpr` | `original_pipe` / `pclk_as_phy_output` / 无 DPR（comb） | 无（默认） |
| `starsky_original_dpr` | `original_pipe` / `pclk_as_phy_output` / 启用 DPR（sync） | `--dpr` |
| `starsky_serdes_nodpr` | `serdes` / `pclk_as_phy_input` / 无 DPR（comb） | `--arch serdes --pclk-mode pclk_as_phy_input` |
| `starsky_serdes_dpr` | `serdes` / `pclk_as_phy_input` / 启用 DPR（sync） | `--arch serdes --pclk-mode pclk_as_phy_input --dpr` |

## 启动与生成

在仓库的 `plm/` 目录执行：

```powershell
uv sync --extra qt --locked
uv run plm validate --config starsky_original_nodpr
uv run plm generate --config starsky_original_dpr --dpr
uv run plm generate --config starsky_serdes_dpr --arch serdes --pclk-mode pclk_as_phy_input --dpr
uv run python run.py -gui
```

CLI 不读取 `config/gen_flags.txt`；该文件只记忆 Qt 中保存的生成选择（各示例的 `gen_flags.txt` 已与对应组合对齐）。
命令行的 DPR、架构、Connection 总线类型及命名前缀应通过相应参数传入。
只传 `--arch serdes` 时，CLI 也会自动选择匹配的 `pclk_as_phy_input`。

安装 GNU Make 的环境可使用 `make list`、`make <示例>` 或 `make`。
顶层 [Makefile](../Makefile) 已为上述四套示例分别配置 `SETFLAGS_*`。Windows 未安装 Make 时，
直接使用以上 CLI 命令；`make clean` 删除示例的 `rtl/`、`tb/`、`sdc/`、`flist.f`、`.plm/`（含兼容清理旧 `filelists/`）
及 `docs/clock_tree.svg`、`docs/rx_clk_tree.svg`、`docs/clock_mode*.svg`、`docs/rst_mux.svg`，保留 `docs/` 中其他资料。
Windows 也可执行 `uv run python scripts/clean_outputs.py examples/<示例>`。

- Qt 自动发现 `examples/`，仍兼容已有旧 `test/`、`configs/` 下的工作区，也可通过“打开项目”选择任意外部工作区。
- wheel 和源码发行包不包含可编辑示例；安装包用户可创建或打开自己的工作区。

完整参数见[工具使用说明](../src/plm/docs/tool_usage.md)，
操作方式见[Qt 使用指南](../src/plm/docs/qt_frontend_guide.md)。
