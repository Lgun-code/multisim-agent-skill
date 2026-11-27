# Multisim 版本自适应工作流与排错手册

## 1. 运行环境与版本自动探测顺序

`Environment.discover()` 像 Proteus 工具链一样自动探测并解析用户本机安装的 NI Multisim 版本，而非写死单一版本号或固定盘符：

1. **安装路径与版本识别（按优先级，多版本时优先最新版本号）**：
   - `MULTISIM_INSTALL_DIR` 环境变量（显式覆盖）；
   - Windows 注册表 COM `HKCR\MultisimInterface.MultisimApp\CLSID` 指向的 `LocalServer32` / `InprocServer32` 目录；
   - 注册表 `HKLM\SOFTWARE\WOW6432Node\National Instruments\Circuit Design Suite\*` 与 `HKLM\SOFTWARE\National Instruments\Circuit Design Suite\*`；
   - 标准安装目录扫描：`Program Files (x86)\National Instruments\Circuit Design Suite *` 与 `Program Files\National Instruments\Circuit Design Suite *`。
2. **官方样例库探测（用于本机自举解析器件与模板）**：
   - `MULTISIM_SAMPLES_DIR` 环境变量；
   - `%PUBLIC%\Documents\National Instruments\Circuit Design Suite <detected_version>\samples`（如无精确匹配版本，按版本号降序回退任意已存在的 `samples` 目录）。
3. **工具链路径与配置文件**：
   - 工作区根目录（依次检查 `MULTISIM_AI_ROOT` -> 仓库根目录 -> 兼容旧目录 / `%USERPROFILE%\MultisimAI`）；
   - `.venv32\Scripts\python.exe`：32 位 Python 虚拟环境；
   - `tools\ngspice\`：离线 `ngspice_con.exe`（也兼容系统 `PATH`）；
   - `tools\ewd\node_modules\electronics-workbench-decoder\dist\`：`ewd.js` 与 `ewe.js`；
   - `cache\local-pack\` 与 `cache\parts_index.sqlite`：通过 `probe.py --bootstrap` 从用户自己授权安装的官方样例只读解析生成；
   - `cache\version_profile.json`：记录本次自举识别出的本地版本与器件统计摘要。

> 注意：`Environment.discover().apply_runtime_env()` 会自动注入 `MULTISIM_MCP_TEMPLATE_DIR`、`MULTISIM_MCP_EWD` 与 `MULTISIM_MCP_EWE`，无需手工设置环境变量。

---

## 2. COM 常见问题与恢复策略

1. **64 位 Python 误调用 COM 报错（`Class not registered`）**：
   - 原因：`MSInterface.dll` 为 32 位进程内/本地 COM 服务器，64 位 Python 无法加载。
   - 处理：统一使用 `scripts/setup.ps1` 创建的 `.venv32\Scripts\python.exe`。
2. **`gen_py` 缓存损坏（`FileNotFoundError ... *.temp` 或 `CLSIDToClassMap` 缺失）**：
   - 原因：上次 COM 异常中断导致 `%TEMP%\gen_py` 残留残缺缓存。
   - 处理：`MultisimSession` 内部调用 `repair_com_cache()` 自动清理并回退动态分派。
3. **`ReportNetlist` 返回 `E_ACCESSDENIED`**：
   - 说明：部分 Multisim 版本或工程权限配置会拒绝 `ReportNetlist` 导出；`finalize_ms14.py` 已做软降级，仍通过 `EnumComponents` 与 `EnumOutputs` 完成核对。
4. **官方样例对照只读原则与数据库合规边界**：
   - **严禁**破解、读取或修改受密码保护的 `.prd` / `.prj` / `.usr` 数据库；
   - **严禁**修改安装目录及 `%PUBLIC%\Documents\National Instruments\...` 下任何文件；需要对照或仿真官方案例时先复制副本到 `<root>\archive\` 再打开。

---

## 3. SPICE 收敛排错阶梯

1. **检查拓扑与参考地**：确认存在 `0` 节点；检查电容串联中点或耦合后级是否纯浮空（补 `100M` 泄放电阻到 `0`）；检查电感/电压源是否形成纯零阻回路。
2. **检查引脚顺序**：确认 BJT 为 `Qname C B E model`，MOS 为 `Mname D G S SUB model`，四运放 `LM324AJ` 为 `Xname 1IN+ 1IN- VS- VS+ 1OUT LM324AJ`。
3. **检查单位大小写**：SPICE 不区分大小写，`1M` 是 `1e-3`（毫）而非兆，`1MΩ` 必须写 `1MEG`；`1F` 是 1 法拉。
4. **瞬态收敛 / 起振**：加入 `.IC` 初值或启用 `--tran-uic`，将 `tstep` 细化为信号周期的 $1/100$。
