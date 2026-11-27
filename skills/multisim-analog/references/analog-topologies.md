# 经典模电拓扑骨架与估算公式

所有拓扑均按 **自左向右信号流、上正下地供电、关键节点附 `0` 参考地** 规范编写，可直接用于 `sim_verify.py` 预仿与 `finalize_ms14.py` 生成 `.ms14`。

---

## 1. 分压偏置单管共射放大电路（`2N3904`）

- **典型供电**：$V_{CC} = 12\text{ V}$。
- **拓扑结构**：
  - 上偏置电阻 $R_{b1}$（`vcc` → `base`）、下偏置电阻 $R_{b2}$（`base` → `0`）构成基极分压；
  - 集电极电阻 $R_c$（`vcc` → `coll`）、发射极直流负反馈电阻 $R_{e1}$（`emit` → `e_tap`）+ 退化电阻 $R_{e2}$（`e_tap` → `0`）与旁路电容 $C_e$（`e_tap` → `0`）；
  - 输入耦合电容 $C_1$（`in_sig` → `base`）、输出耦合电容 $C_2$（`coll` → `out`）、负载电阻 $R_L$（`out` → `0`）。
- **设计估算公式**：
  - 静态目标：$I_{CQ} \approx 1\text{–}3\text{ mA}$，$V_{CEQ} \approx 0.45\text{–}0.55 V_{CC}$（约 $5.5\text{–}6.5\text{ V}$）；
  - 基极电压：$V_B \approx V_E + 0.68\text{ V}$，分压电流 $I_{div} \gg I_{BQ}$（一般取 $I_{div} \ge 10 I_{BQ}$）；
  - 中频电压增益（若发射极全旁路）：$|A_v| \approx \frac{R_c \parallel R_L}{r_e}$，其中 $r_e \approx \frac{26\text{ mV}}{I_{CQ}}$；
  - 若带未旁路退化电阻 $R_{e1}$：$|A_v| \approx \frac{R_c \parallel R_L}{r_e + R_{e1}}$（增益更稳定、THD 更低）。
- **避坑要点**：
  - `out` 端经 $C_2$ 隔直，**必须接负载电阻 $R_L$ 到 `0`**，否则 `out` 节点直流浮空触发奇异矩阵。
  - 若目标要测真实输入/输出波形，$V_{in}$ 串联内阻 $R_s$（如 $50\ \Omega$）或直接作为节点 `in`，探针挂在 `in,base,coll,out`。

---

## 2. Sallen-Key 二阶低通有源滤波器（`LM324AJ` 真实运放）

- **典型供电**：双电源 $\pm 12\text{ V}$（`vcc` = $+12\text{ V}$，`vee` = $-12\text{ V}$）；若用单电源 $+12\text{ V}$，输入/同相端需偏置在 $V_{CC}/2$ 虚地。
- **单位增益 Butterworth 骨架（$Q = 0.707$）**：
  - 等电阻等电容法：$R_1 = R_2 = R$，令 $C_1 = 2 C_2$（精确 Butterworth 满足 $Q = \frac{1}{2}\sqrt{\frac{C_1}{C_2}} = \frac{\sqrt{2}}{2} \implies C_1 = 2 C_2$）；
  - 截止频率：$f_c = \frac{1}{2\pi R \sqrt{C_1 C_2}}$；
  - 运放接为电压跟随器（`out` 直接反馈到 `1IN-`），`n1` 经 $R_1$ 接 `in`、经 $C_1$ 反馈到 `out`；`1IN+` 经 $R_2$ 接 `n1`、经 $C_2$ 到 `0`。
  - 例如 $f_c = 1\text{ kHz}$：取 $C_2 = 10\text{ nF}$、$C_1 = 20\text{ nF}$（或标准值 $22\text{ nF}$），$R = \frac{1}{2\pi \cdot 1000 \cdot \sqrt{20\times 10^{-9}\cdot 10\times 10^{-9}}} \approx 11.25\text{ k}\Omega$（可用 `sweep_tune.py` 在 E24 值中微调至 $f_c = 1000\text{ Hz}$）。
- **避坑要点**：
  - `LM324AJ` 实测网表引脚顺序为 `1IN+ 1IN- VS- VS+ 1OUT`（第 3 脚 `VS-`，第 4 脚 `VS+`），切勿把正负电源顺序写反。
  - 增益带宽积 $1\text{ MHz}$，高频（$>100\text{ kHz}$）会受运放本身主极点叠加，滚降将略陡于 $-40\text{ dB/dec}$；测滤波器滚降建议在 $2 f_c \sim 20 f_c$ 区间取点。

---

## 3. 反相 / 同相比例放大器（`LM324AJ`）

- **反相放大**：$A_v = -\frac{R_f}{R_1}$，$R_p = R_1 \parallel R_f$ 接 `1IN+` 到 `0` 补偿输入偏置电流失调；
- **同相放大**：$A_v = 1 + \frac{R_f}{R_g}$；
- **单电源偏置提示**：使用单电源 $+12\text{ V}$（`VS-` 接 `0`）时，`LM324AJ` 输出最低只能接近 $0\text{ V}$（几十 mV），最高约 $V_{CC} - 1.6\text{ V} \approx 10.4\text{ V}$；交流信号必须以 $V_{CC}/2$ 偏置并加输入/输出隔直电容。

---

## 4. 文氏桥正弦波振荡器（`LM324AJ` + `D1N4001GP` 稳幅）

- 选频网络：$R-C$ 串联与 $R-C$ 并联构成正反馈，振荡频率 $f_0 = \frac{1}{2\pi R C}$，正反馈衰减系数 $1/3$；
- 负反馈网络：起振要求 $1 + R_f / R_g > 3$（通常取 $R_f / R_g \approx 2.1 \sim 2.3$），并反向并联两只 `D1N4001GP` 二极管自动稳幅以降低失真；
- **SPICE 必加起振条件**：在 `sim_verify.py` 中开启 `--tran-uic`，并在电容上加 `.IC V(node)=0.1` 初始扰动。
