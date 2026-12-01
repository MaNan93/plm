# PIPE Lane Mapper

`plm generate --config <workspace>` 同时生成 RTL、TB、时钟 SDC 和 SVG 原理图（时钟与复位）；
Qt 的 Generate 使用相同流程，无需另外运行脚本。

- `sdc/pipe_lane_mapper.sdc`：全部合法模式共用的唯一时钟约束，不写 mode 的 set_case_analysis。
- `flist.f`：编译清单（位于工作区根目录）；各输出的生成记录 `*-manifest.json` 保存在 `.plm/`。
- `rtl/`：仅包含 RTL 源文件。
- `docs/clock_tree.svg`：与实际 RTL 对应的 mux、gate、OR 和共享时钟连接（`serdes` 模式下仅展示 `phy_pclk` 路由）。
- `docs/rx_clk_tree.svg`：`serdes` 模式下单独绘制 `rx_clk[] -> {c}_rx_clk[] / dpr_rx_clk[]` 的时钟门控与直连结构图。
- `docs/clock_modeN.svg`：各模式的有效时钟路由。
- `docs/rst_mux.svg`：与实际 `pipe_lane_rst_mux` 对应的复位多路选择与直连路由。

SDC 使用前按文件开头说明替换实例路径和顶层已有源时钟名字；周期与 IO 预算由顶层设置。
只生成一份 SDC，不固定 mode；共享反馈 lane 共用一个时钟对象。
SVG 可在 Qt Artifacts 中直接预览（滚轮缩放、拖动平移、双击适应窗口），也可用浏览器打开。
这些文件随 RTL/TB 一起更新并受 manifest 管理；项目定制约束应复制到生成目录外保存。
WSL 的时钟/复位仿真使用 VCS：`uv run python scripts/check_rtl_vcs.py`。

时钟图使用白底 EDA 风格、标准 MUX/OR/端口符号与正交布线；青绿色表示主路径，紫色表示选择信号。
Qt 预览右键选择“导出 PNG…”，或运行（需 Qt extra）：

```bash
plm export-png <workspace>/docs/clock_tree.svg -o clock_tree.png --scale 2
```

PLM validates controller, lane mapping and PIPE signal CSVs, then generates a
matched SystemVerilog RTL and testbench output set. The Qt editor is optional.

Build distributions with `uv build`, then install the wheel with
`uv pip install dist/plm-3.0.10-py3-none-any.whl`,
or include the editor with
`uv pip install "dist/plm-3.0.10-py3-none-any.whl[qt]"`.
Python 3.9 or newer is required.

```text
plm validate --config /path/to/workspace
plm generate --config /path/to/workspace
plm --version
plm-gui
```

The workspace contains a `config/` directory holding `controllers.csv`,
`lane_mapping.csv` and `pipe_signals.csv`. Generation writes `rtl/` and `tb/`
beside `config/`. The Qt editor can create a workspace with default content.
Usage and editor documentation are included in the installed package.

The Qt window opens at 1280 × 800. Configuration tables share light grid lines;
the Artifacts viewer uses a GitHub-inspired light palette with Lucide file icons.

From the `plm/` source directory, `.python-version` selects Python 3.12.
The default uv dependency group installs Qt, so the editor launches directly.
The installed wheel still keeps Qt optional (`plm[qt]`). For a CLI-only source
environment, use `uv sync --locked --no-default-groups` and
`uv run --no-default-groups plm --help`.

Run from the source directory:

```sh
uv sync --locked
uv run plm validate --config starsky_original_nodpr
uv run plm generate --config starsky_original_dpr --dpr
uv run plm-gui
```

Run regression checks with `uv run python -m unittest discover -s tests -v`.
Tests use their own fixtures and temporary workspaces; editable example projects
under `examples/` are separate.

Current documentation and the directory layout are indexed in
[docs/README.md](docs/README.md). The latest Qt screenshots are in
[docs/screenshot/index.html](docs/screenshot/index.html).

Editable examples under `examples/` retain their input `config/` only. Generate
their ignored `rtl/`, `tb/`, `sdc/`, `docs/*.svg`, `flist.f` and `.plm/` outputs with `make`,
or for example `uv run plm generate --config starsky_original_dpr --dpr`. Automatic tests
continue to use the independent, reviewed inputs and golden hashes under `tests/fixtures/`.
See [the examples guide](examples/README.md) for the four Starsky combinations and
their generation options. After migrating from `test/`, update explicit paths
such as `test/<SET>` to `examples/<SET>` or your own workspace path.

Rendering and theme performance can be measured with `scripts/profile_ui.py`
and `scripts/profile_themes.py`. Write temporary reports to `build/`; build
outputs, logs and caches are ignored and can be regenerated.

Build the wheel and source distribution with `uv build`. Validate release
contents, console commands, generation and the Qt editor in an independent
temporary environment with:

```text
uv run python scripts/check_wheel.py dist/plm-3.0.10-py3-none-any.whl --sdist dist/plm-3.0.10.tar.gz
```

The wheel includes the application and its runtime resources. The source
distribution also includes tests, immutable fixtures and validation scripts.

Version 3.0.1 removes `--sel-mode` (the select strategy now follows `--dpr`)
and fixes the top-level parameters as localparams; 3.0.0 changed the
generated reset port interface. See the
[release history and migration guide](src/plm/docs/release_note.md)
before updating existing RTL integrations.
