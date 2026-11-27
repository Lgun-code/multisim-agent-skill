# Multisim Agent Skill (`multisim-analog`)

**Version-adaptive NI Multisim analog circuit automation for AI coding agents** — auto-discovers your own installed NI Multisim version on Windows, parses your licensed local samples into a clean template/parts index, pre-verifies designs in milliseconds with offline `ngspice`, builds textbook-clean editable `.ms14` schematics (with optional oscilloscope/function generator), and closes the loop via single-session 32-bit COM simulation acceptance.

> **版本自适应设计（对标 Proteus 工具链规范）**：本仓库**不捆绑**任何固定版本模板包或二进制 `.ms14`/`.sqlite` 文件，而是由 `Environment.discover()` + `setup.ps1` 自动探测并解析**用户自己本机安装的正版 Multisim 版本**（14.3 / 14.2 / 14.1 / 14.0 / 13.x 或自定义路径），按需提取当前机器的器件索引并完成闭环自动化。

---

## 核心特性 / Key Features

1. **版本自适应自举（Version-Adaptive Discovery & Bootstrap）**
   - 自动按优先级探测：`MULTISIM_INSTALL_DIR` → Windows 注册表 COM `MultisimInterface.MultisimApp` CLSID & `National Instruments\Circuit Design Suite\*` → `Program Files (x86)` / `Program Files` 扫描。
   - 通过 `probe.py --bootstrap` 以**只读副本**方式解码用户本机授权样例库（`.ms14` / `.ms13` / `.ms12`），生成本机 `cache/local-pack`、`cache/parts_index.sqlite` 与 `cache/version_profile.json`；**绝不接触或破解** NI 受密码保护的 `.prd`/`.prj`/`.usr` 数据库。
2. **双引擎极速闭环（Offline `ngspice` + Single-Session 32-bit COM）**
   - 设计期通过 `sim_verify.py` / `sweep_tune.py` 调用离线 `ngspice` 完成毫秒级 OP / AC / TRAN 预仿与参数寻优；
   - 验收期通过 `finalize_ms14.py` 启动**单次** 32 位 Multisim COM 会话，完成编译校验、原生 OP/AC/TRAN 数值采样、原生 `PNG` 原理图导出（`format=0`）、CSV/SVG 报告生成，并在退出时确保零 `Multisim.exe` 残留进程。
3. **教科书级整洁自动布线（`clean_schematic.py`）**
   - 基于声明式 `layout.json`：支持上正下负水平电源母线（`hbus`）、显式多级 T 型分线节点（`tap` / `multi_tap`）、正交独立走廊（`via_x` / `via_y` / `waypoints`）、每引脚就地独立 `GROUND` 符号（支持 `ground_offsets` / `ground_elbows`）、反镜像标签纠正及无重叠电压探针挂接。
4. **按需挂载虚拟仪器（On-Demand `XSC1` / `XFG1`）**
   - 在共用 `.cir` 末尾按需挂接 `XSC1 ... OSCILLOSCOPE`（双通道差分示波器 `OSC6`）或 `XFG1 ... FGEN`（函数信号源 `XFG3`）；`ngspice_runner.py` 预仿时自动忽略仪器卡片，`clean_schematic.py` 自动注册 `InstrumentsData` 并绕行顶部走廊防止穿体压线。

---

## 效果展示（Class-AB 互补推挽功放 + `XSC1` 双通道示波器）

详见 [examples/ClassAB-Audio-Amp/](examples/ClassAB-Audio-Amp/README.md)（静态输出失调 `6.86 mV`、1 kHz 闭环增益 `3.997` / `12.04 dB`、带宽 `30.5 kHz`、`THD = 0.923%`，Multisim 原生 COM `5/5 PASS`）：

![Class-AB Amplifier Schematic](examples/ClassAB-Audio-Amp/ClassAB_Audio_Amp_schematic.png)

| AC 交流波特图 | 瞬态输出波形 |
|---|---|
| ![Bode Plot](examples/ClassAB-Audio-Amp/ClassAB_Audio_Amp_bode.svg) | ![Transient Waveform](examples/ClassAB-Audio-Amp/ClassAB_Audio_Amp_waveform.svg) |

---

## 仓库结构 / Repository Layout

```text
multisim-agent-skill/
├── plugin.json                              # Antigravity 插件清单
├── pyproject.toml                           # multisim-compat Python 包定义 (MIT)
├── multisim_compat/                         # 核心适配层（版本探测、自举解析、整洁布线、COM封装、SVG绘图）
│   ├── environment.py                       # 自动探测 Multisim 安装目录/版本、samples、ngspice 与 ewd/ewe
│   ├── bootstrap.py                         # 一键解码本机授权样例，生成 cache/local-pack 与 version_profile.json
│   ├── database_index.py                    # 多版本器件与官方案例 SQLite 索引器
│   ├── clean_schematic.py                   # 声明式整洁布局编译器（电源母线/T结点/交错地/仪器绕行）
│   ├── ms14_builder.py                      # 网表到 .ms14 编解码入口
│   ├── ngspice_runner.py                    # 离线 SPICE 仿真器与规格验收（自动兼容 XSC/XFG）
│   ├── plot_svg.py                          # 纯 Python 矢量波特图与瞬态波形生成
│   └── session143.py                        # 32 位 COM 会话封装 MultisimSession (兼容别名 Session143)
├── skills/multisim-analog/                  # Antigravity Agent Skill 本体
│   ├── SKILL.md
│   ├── scripts/{probe.py,sim_verify.py,sweep_tune.py,finalize_ms14.py}
│   └── references/{analog-topologies.md,local-workflows.md,preferred-parts.md}
├── scripts/setup.ps1                        # Windows 一键安装 32 位环境、上游依赖、插件与本机自举脚本
└── examples/ClassAB-Audio-Amp/              # 完整交付示例（含 .cir、layout.json、spec.json 与成图）
```

---

## 快速开始 / Quick Start (Windows)

### 前置依赖
- 已安装任意版本的 **NI Circuit Design Suite (Multisim)**（Windows）
- **32 位 Python 3.10–3.12**（`py -3-32` 可见；因 NI `MSInterface.dll` 为 32 位 COM 组件）
- **Node.js / npm** 与 **Git**
- **ngspice**（可放于 `PATH` 或 `<root>\tools\ngspice\Spice64\bin\ngspice_con.exe`）

### 一键初始化（自动解析本机 Multisim 版本并安装 Antigravity 插件）

```powershell
git clone https://github.com/Lgun-code/multisim-agent-skill.git
cd multisim-agent-skill

# 自动探测本机 Multisim 版本、创建 .venv32、安装 multisim-mcp/ewd、安装 Antigravity 插件并提取本机模板索引
.\scripts\setup.ps1 -InstallAntigravityPlugin
```

### 常用验证命令

```powershell
# 1. 探测本机 Multisim 版本、COM 连通性与检索可用器件
& '.\.venv32\Scripts\python.exe' -X utf8 '.\skills\multisim-analog\scripts\probe.py' --check-com --device LM324AJ --can-generate-only

# 2. 跑通自带 Class-AB 示例离线预仿
& '.\.venv32\Scripts\python.exe' -X utf8 '.\skills\multisim-analog\scripts\sim_verify.py' `
  --cir '.\examples\ClassAB-Audio-Amp\classab_amp.cir' `
  --analyses op,ac,tran `
  --spec '.\examples\ClassAB-Audio-Amp\classab_amp_spec.json'

# 3. 单次 Multisim COM 原生生成并验收
& '.\.venv32\Scripts\python.exe' -X utf8 '.\skills\multisim-analog\scripts\finalize_ms14.py' `
  --cir '.\examples\ClassAB-Audio-Amp\classab_amp.cir' `
  --layout '.\examples\ClassAB-Audio-Amp\classab_layout.json' `
  --out-dir '.\projects\ClassAB-Audio-Amp' `
  --name 'ClassAB_Audio_Amp' `
  --probe-nets in,op_out,out `
  --spec '.\examples\ClassAB-Audio-Amp\classab_amp_spec.json'
```

---

## 合规与致谢 / Compliance & Credits

- 本项目遵循 **MIT License** 开源，不分发任何 NI 受版权保护的二进制元件库或官方 `.ms14` 文件，且严禁绕过受密码保护的 `.prd`/`.prj`/`.usr` 数据库。
- 感谢以下上游开源项目：
  - [`yxy050208/multisim-mcp`](https://github.com/yxy050208/multisim-mcp) (MIT) — NI Multisim COM Automation API 与 XML 构图基座
  - `electronics-workbench-decoder` — `.ms14` / `.xml` 编解码器
  - `ngspice` — 高速离线 SPICE 仿真器
