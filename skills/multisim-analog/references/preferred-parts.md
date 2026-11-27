# 常用模电器件与模型表（本机自举核验参考）

不同 NI Multisim 版本内置的官方样例集合略有差异。使用前请先在本机执行：

```powershell
& '.\.venv32\Scripts\python.exe' -X utf8 '.\skills\multisim-analog\scripts\probe.py' --device "<型号关键词>" --can-generate-only
```

核对用户当前版本已解析入 `cache/parts_index.sqlite` 的实际可用器件，再写入 SPICE 网表。

## 一、核心基础模电器件与虚拟仪器（通用模板族）

| 器件 / 族 | 对应 SPICE 写法 | 典型模型 / 类型 | 引脚顺序（重要） | 适用场景与避坑 |
|---|---|---|---|---|
| 电阻 `R` | `R1 n1 n2 10k` | `VIRTUAL_RESISTANCE` | `1, 2` | 支持工程单位 `k` / `meg` / `m`；COM 支持 `SetRLCValue` 在线改值 |
| 电容 `C` | `C1 n1 n2 100n` | `VIRTUAL_CAPACITANCE` | `1, 2` | 注意 `1m` 在 SPICE 中是 $1\text{ mF}$ 不是兆；耦合/滤波优先 `n`/`u` |
| 电感 `L` | `L1 n1 n2 10m` | `VIRTUAL_INDUCTANCE` | `1, 2` | 与电容并联谐振时建议串联小寄生电阻防奇异 |
| 直流/交流电源 `V` / `VDC` | `VCC vcc 0 DC 12`<br>`VIN in 0 DC 0 AC 1 SIN(0 10m 1k)` | `VDCP` / `VACS` | `+, -`（首节点为正） | 多分析共用时正弦源建议同时写 `AC 1 SIN(0 amp freq)` |
| 脉冲源 `VPULSE` | `V1 in 0 PULSE(0 5 0 1u 1u 0.5m 1m)` | `PULSE_VOLTAGE_SOURCE` | `+, -` | 阶跃响应、开关、比较器测试 |
| 电流源 `I` | `I1 n1 n2 DC 1m` | `IDCS` | `1, 2` | 电流偏置与镜像测试 |
| 通用二极管 `D` | `D1 a k D1N4001GP` | `D1N4001GP` | `1(阳极), 2(阴极)` | 可附 `.MODEL` 自定义参数 |
| NPN 三极管 `QNPN` | `Q1 c b e 2N3904` | `2N3904` | `C, B, E` | 通用小信号放大、推挽上臂；可显式附 `.MODEL` |
| PNP 三极管 `QPNP` | `Q2 c b e 2N3906` | `2N3906` | `C, B, E` | 与 `2N3904` 互补对管；整洁对称图建议 `orientation: "mirror-y"` 使 `E` 在上 |
| NMOS / PMOS | `M1 d g s sub NMOS`<br>`M2 d g s sub PMOS` | `NMOS` / `PMOS` | `D, G, S, SUB` | 4 端 MOS，衬底 `sub` 必须接源极或电源轨 |
| **真实四运放 `LM324AJ`** | `XU1 inp inn vee vcc out LM324AJ` | `LM158_4` 宏模型 | `1IN+, 1IN-, VS-, VS+, 1OUT` | 真实器件首选（实测第 3 脚 `VS-`、第 4 脚 `VS+`，切勿写反） |
| **理想运放 `OPAMP5`** | `XU1 inp inn vcc vee out OPAMP5` | `5T_Virtual` | `in+, in-, v+, v-, out` | 仅作理想拓扑快验，不可冒充实体运放验收 |
| 双通道示波器 `OSC6` | `XSC1 A+ A- B+ B- nc_extp nc_extn OSCILLOSCOPE` | `OSC6` | `A+, A-, B+, B-, EXT+, EXT-` | 仅方便 GUI 观察；`ngspice_runner.py` 会自动忽略此行，验收取数用探针 |
| 函数信号源 `XFG3` | `XFG1 out ref nc_sync FGEN WAVE=SINE FREQ=1k AMPLITUDE=1` | `XFG3` | `+, COM, SYNC` | 可视化激励仪表；同理离线预仿自动忽略 |

## 二、样例库常见真实芯片关键词（用 `probe.py --device` 核验）

- **运算放大器 / 比较器**：`LM324`、`LM358`、`UA741` / `LM741`、`TL071`、`LF356`、`AD8009`、`LM339`
- **晶体管 / 二极管 / 稳压**：`2N2222A`、`2N3904`、`2N3906`、`1N4001GP`、`1N4148`、`LM317`
