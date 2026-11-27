# Class-AB Complementary Audio Amplifier Example (with `XSC1`)

本示例展示完整的「SPICE 网表设计 -> 离线 `ngspice` 预仿 -> 教科书级整洁布局与按需挂载示波器 `XSC1` -> 单次 Multisim COM 原生仿真验收与出图」交付件。

## 1. 电路规格与设计指标

- **拓扑**：`LM324AJ` 真实运放宏模型前级驱动 + 双二极管（`D1N4001GP` × 2）交叉失真偏置 + `2N3904` / `2N3906` 互补推挽输出级（带 `10 Ω` 发射极稳流电阻），深度电压串联负反馈闭环增益 $A_v = 1 + \frac{R_F}{R_G} = 4.0$（约 `12.04 dB`），负载 $R_{LOAD} = 100\ \Omega$。
- **按需虚拟仪器**：右上角挂载原生双通道差分示波器 **`XSC1`**（Channel A 接输入 `in` 顶部走廊走线，Channel B 接输出 `out`，两通道地端正交错开各自就地接地）。
- **输入配置**：
  - [classab_amp.cir](classab_amp.cir)
  - [classab_layout.json](classab_layout.json)
  - [classab_amp_spec.json](classab_amp_spec.json)

## 2. 实测验收结果（Multisim 14.3 原生 COM — `5/5 PASS`）

| 验收项 | 指标定义 | 目标约束 | Multisim 原生实测 | 结论 |
|---|---|---|---|---|
| `dc_offset` | 静态输出失调 `op.nodes.out` | `-0.1 V ~ +0.1 V` | `0.006859 V` | **PASS** |
| `ac_gain_1k` | 1 kHz 闭环电压增益 `ac.gain_1khz` | `4.0 ± 5%` | `3.997` (`12.035 dB`) | **PASS** |
| `bandwidth_fh` | -3 dB 高频截止频率 `ac.f_high_3db_hz` | `>= 20000 Hz` | `30526.2 Hz` | **PASS** |
| `tran_vpp` | 输出峰峰值 `tran.vpp` | `4.0 V ± 8%` | `3.991 V` | **PASS** |
| `tran_thd` | 总谐波失真 `tran.thd_percent` | `<= 1.5%` | `0.923%` | **PASS** |

## 3. 原生导出原理图与波形预览

### 原生导出原理图（带 `XSC1` 双通道示波器）

![Class-AB Amplifier Schematic](ClassAB_Audio_Amp_schematic.png)

### AC 交流扫频波特图 & 瞬态波形

| AC Bode Plot | Transient Waveform |
|---|---|
| ![Bode Plot](ClassAB_Audio_Amp_bode.svg) | ![Transient Waveform](ClassAB_Audio_Amp_waveform.svg) |

## 4. 本地复现命令

```powershell
# 1. 离线 ngspice 毫秒级预仿（自动剥离 XSC1 虚拟仪器行）
& '.\.venv32\Scripts\python.exe' -X utf8 '.\skills\multisim-analog\scripts\sim_verify.py' `
  --cir '.\examples\ClassAB-Audio-Amp\classab_amp.cir' `
  --analyses op,ac,tran `
  --spec '.\examples\ClassAB-Audio-Amp\classab_amp_spec.json' `
  --out-dir '.\archive\precheck_classab'

# 2. 单次 Multisim COM 原生生成 .ms14 + 仿真验收 + 导出 PNG/SVG/CSV
& '.\.venv32\Scripts\python.exe' -X utf8 '.\skills\multisim-analog\scripts\finalize_ms14.py' `
  --cir '.\examples\ClassAB-Audio-Amp\classab_amp.cir' `
  --layout '.\examples\ClassAB-Audio-Amp\classab_layout.json' `
  --out-dir '.\projects\ClassAB-Audio-Amp' `
  --name 'ClassAB_Audio_Amp' `
  --probe-nets in,op_out,out `
  --analyses op,ac,tran `
  --spec '.\examples\ClassAB-Audio-Amp\classab_amp_spec.json'
```
