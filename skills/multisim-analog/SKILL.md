---
name: multisim-analog
description: 在 Windows 上自动探测并解析用户本机已安装的任意 NI Multisim 版本，结合离线 ngspice 预仿、参数寻优、整洁可编辑电路图生成与 32 位 COM 原生 OP/AC/瞬态验收。用于「Multisim」「模电仿真」「放大电路」「有源滤波」「波特图」「静态工作点」「失真度/截止频率验收」等模拟电子技术工程任务。
---

# NI Multisim 模电自动化（版本自适应）

本 Skill 通过 `multisim_compat` 自动适配用户本机安装的 **NI Circuit Design Suite**（支持 14.3 / 14.2 / 14.1 / 14.0 / 13.x 或自定义路径，自动识别 `MultisimInterface.MultisimApp` COM 接口与本机授权样例目录 `samples\`）。**所有 COM 与构建脚本必须使用 32 位 Python 解释器**（`<root>\.venv32\Scripts\python.exe`），严禁使用 64 位 Python 直调 32 位 `MSInterface.dll`。

## 一、环境探测与本机版本自举（首次运行必做）

像 Proteus 工程适配工作流一样，任何会话开始时先探测用户本机的真实 Multisim 版本与本地模板/器件库：

```powershell
# 1. 自动探测本机 Multisim 版本、COM 连通性与器件库状态
& '.\.venv32\Scripts\python.exe' -X utf8 '.\skills\multisim-analog\scripts\probe.py' --check-com

# 2. 若本机尚无 local-pack 或 parts_index.sqlite，从用户自己的官方样例目录解析生成（只读副本，绝不修改原目录）
& '.\.venv32\Scripts\python.exe' -X utf8 '.\skills\multisim-analog\scripts\probe.py' --bootstrap --rebuild-index
```

- 探测顺序：`MULTISIM_INSTALL_DIR` 环境变量 -> Windows 注册表（COM `MultisimInterface.MultisimApp` CLSID 与 `National Instruments\Circuit Design Suite\*`）-> `Program Files (x86)` / `Program Files` 扫描。
- 严禁尝试解密或绕过 NI 受密码保护的 `.prd` / `.prj` / `.usr` 数据库；所有模板与器件检索均来自用户本机合法解码生成并写入的 `cache/local-pack` 与 `cache/parts_index.sqlite`。

## 二、默认极速交付流程

1. **只读核查与估算**：
   - 运行 `probe.py --device <型号> --can-generate-only` 确认本机已解包核验的可用器件（通用规律见 [常用模电器件与模型说明](references/preferred-parts.md)）。
   - 参照 [经典模电拓扑骨架](references/analog-topologies.md) 完成偏置、增益与截止频率解析估算，写出规范 SPICE 网表（`.cir`）与验收规约（`spec.json`）。
2. **离线 `ngspice` 预仿 + 闭环寻优（不启动重型 GUI）**：
   - 运行 `sim_verify.py` 完成毫秒级 OP / AC / TRAN 预检，验证静态工作点、增益、$-3\text{ dB}$ 截止频率、THD 与电源轨裕量。
   - 若指标未达标，使用 `sweep_tune.py` 自动扫描 `{{PARAM}}` 占位符或 COM RLC 参数，直到预仿全部 PASS。
3. **单次真机会话总装验收**：
   - 预仿通过后，仅执行 **1 次** `finalize_ms14.py`：一次完成「生成工程 → 启动 1 次 32 位 COM 会话打开核对元件/网表 → 原生运行 OP/AC/TRAN 取数 → 导出 `PNG` 原理图（`format=0`）→ 断开 COM 并确认零残留 `Multisim.exe` → 写出 CSV、SVG 波特图/波形图、`acceptance.json` 与 `README.md`」。
   - **交付级排版铁律**：多级或交付级工程必须传 `--layout <layout.json>` 启用 `build_clean_ms14`（自左向右级联对齐 + 竖直对称 + 上正下负电源母线 + 局部多 `GROUND` 符号 + 独立反馈通道 + 空旷线段挂探针），并在生成后委派视觉子代理检查 `_schematic.png`（主对话避免直接载入 PNG 图片），确认无压线、无压字、无游离红点。

```powershell
# 离线 ngspice 预仿验证
& '.\.venv32\Scripts\python.exe' -X utf8 '.\skills\multisim-analog\scripts\sim_verify.py' --cir '<draft.cir>' --analyses op,ac,tran --spec '<spec.json>' --out-dir '.\archive\precheck'

# 参数扫描寻优
& '.\.venv32\Scripts\python.exe' -X utf8 '.\skills\multisim-analog\scripts\sweep_tune.py' --cir '<template.cir>' --param R_SET --values 1k,2.2k,4.7k,10k --metric ac.f_high_3db_hz --target 1000

# 单次 Multisim 原生 COM 总装验收（带整洁排版 JSON）
& '.\.venv32\Scripts\python.exe' -X utf8 '.\skills\multisim-analog\scripts\finalize_ms14.py' --cir '<verified.cir>' --layout '<layout.json>' --out-dir '.\projects\<ProjectName>' --name '<Stem>' --probe-nets in,out --analyses op,ac,tran --spec '<spec.json>'
```

## 三、实测避坑铁律

1. **必须使用 32 位 Python 跑 COM，且严禁残余 `Multisim.exe`**：统一经 `MultisimSession` 上下文管理器打开与 `disconnect()`，异常退出后核查无残留进程。
2. **严格区分真实模型与理想模型**：
   - 本地可生成的真实运放常见为 **`LM324AJ`**（内置 `LM158_4` 宏模型，**实测网表引脚顺序为 `1IN+ 1IN- VS- VS+ 1OUT`**，第 3 脚接 `VS-`、第 4 脚接 `VS+`）；不同版本用户的可用真实模型以 `probe.py --device` 实测为准；
   - **`OPAMP5`** 是理想受控源，无真实压摆率与饱和特性，不得冒充实物运放验收结论；
   - 三极管 `Q... C B E <MODEL>`（如 `2N3904` / `2N3906`）与二极管 `D1N4001GP` 可结合 `.MODEL` 自定义参数。
3. **电源与激励源严禁混写**：纯直流电源用 `VCC vcc 0 DC 12`，正弦小信号激励用 `VIN in 0 DC 0 AC 1 SIN(0 amp freq)`。
4. **必须存在参考地 `0` 与泄放路径**：电容耦合浮空节点需接负载或 $1\text{ M}\Omega \sim 100\text{ M}\Omega$ 泄放电阻到 `0`。
5. **瞬态步长匹配信号频率**：保证每周期至少 $50 \sim 200$ 个采样点，并截取稳态半段算 THD。
6. **探针读取优于示波器截图，按需挂载双通道示波器/函数源**：
   - 自动化数值验收默认依赖 `--probe-nets` 挂载的原生可枚举探针（`OutProbe*`）；导出原理图 PNG 必须传 `format=0`；
   - 若用户要求原理图带有可视化仪表，可在共用 `.cir` 末尾按需挂接 `XSC1 A+ A- B+ B- nc_extp nc_extn OSCILLOSCOPE` 或 `XFG1 out ref nc_sync FGEN WAVE=SINE FREQ=1k AMPLITUDE=1 OFFSET=0`。`ngspice_runner.py` 会自动剥离 `XSC*`/`XFG*` 行确保同一网表在离线与原生双通；`clean_schematic.py` 支持 `ground_offsets`、`ground_elbows`（交错放置示波器 `A-`/`B-` 独立地端）和 `waypoints`（绕行仪表顶部走廊，避免穿体压线）。
7. **故障排查见** [本机工作流与排错手册](references/local-workflows.md)。

## 四、交付区规范

最终交付工程统一放入 `<root>/projects/<ProjectName>/`（仅保留最终 `.ms14`、匹配 `.cir`、原生原理图 `.png`、波特图/波形图 `.svg`、`.csv`、`acceptance.json` 与 `README.md`）；草稿与扫描中间产物放入 `<root>/archive/`。
