# misplug：插错了会烧什么？

`#嘉立创EDA AI生态热身赛` · 工具生态赛道

底板和模块可以各自通过 DRC，插反或错位时却把电源接到了地或信号脚。misplug 读取嘉立创 EDA 工程中的焊盘坐标和网络，列出模型可枚举的候选插法，给出涉及的具体脚对，并为合适的排针提出堵孔、剪针方案。

DRC 是设计规则检查，分别检查每块板。要看两块板接在一起会发生什么，可以先运行下面的离线演示。打开主控 v2 报告，先看转 180° 时谁碰到了谁，再展开「网格扩展检查」，看只插进几根针时会怎样。

![步进滑台底板的 PCB 视图](cases/base.png)

## 安装与运行

检查使用 Python 3.11 标准库。下载完整仓库，在本目录运行下面的命令即可离线复现 16 项检查。输出目录必须是新目录，打开其中的 `index.html` 可查看报告、终端记录和源文件校验结果。

```text
python verify_demo.py --out demo-results
```

检查自己的工程时，替换下面命令中的文件名和位号。

```text
python misplug.py --help
python misplug.py "底板.epcb2@J2" "模块.epcb2@J1" --face front --expect J2.1=J1.2 --html check.html
```

- 输入用 `路径@位号`。一个模块有多个对插接插件时，写成 `路径@J3,J4`。有多块 PCB 的 `.eprj3` 工程请指定其中一个 `.epcb2`。工具也能读取只含一块 PCB 的工程目录、`.eprj3` 或 `.epro2`。
- 外购模块可用 `.csv`，列为 `num,net,x,y`，坐标从模块正面俯视，单位 mm。按所用型号的引脚图和实物方向录入。只输入一侧时，工具会按对方接口与其完全对应做自检。
- 已知装配关系时，用 `--face front` 或 `--face back` 指定模块朝上的一面，通过一个或多个 `--expect 主板脚=模块脚` 指定必须接合的脚对。引脚号全接口唯一时可省略位号，例如 `--expect J6.1=1`。`--expect` 只决定模块插在哪里，这些脚对的名字和电气仍照常核对，防呆建议也会保留它们。两边名字不同、但已对照原理图确认是同一根信号时，用 `--alias 主板网络=模块网络` 逐对声明，例如 `--alias SHT_SDA=GPIO6`。它只认原样写明的完整名字（写了 `SHT_SDA` 不代表 `SHTSDA` 也核对过），只用于信号名，压不掉电源、地和电压告警。输入不足时，工具会尝试推定姿态，并标明需要复核的歧义。
- 已知两张图的相对朝向时，可配合 `--face` 使用 `--turn 0`、`90`、`180` 或 `270`。坐标按 x 向右、y 向上理解，背面先反转 y，再逆时针旋转。允许约 2.9° 的计算偏差。角度只约束参考姿态，其他方向仍参与错插检查。省略时报告会标出推定角度，请对照实物确认。
- 检查网络角色及电压后再读结论。可重复用 `--role` 覆盖，如 `--role module:VMOT=12V`、`--role host:SHLD=GND`，负电压写成 `--role module:VEE=-5V`。名字里带负号的网络（如 `-5V`、`VCC_-12V`）会自动识别为负电压；名字里没有负号的负电源（如 `VEE_5V`）会被当成 +5V，请查手册后用 `--role host:VEE_5V=-5V` 写明。省略 `host:` 或 `module:` 时设置作用于两侧同名网络。
- `--max-shift` 默认枚举最多错一个针距。按相对同朝向最深插接位置的直线距离判断，保留未堵孔时的基准，计算容差为 0.1 个针距。右移一位且上移一位约为 1.41 个针距，用 `--max-shift 2` 才会纳入。HTML 报告显示参考姿态、候选姿态、逐脚匹配和两侧网络角色。
- `--audit-grid` 另查正反两面、四个直角方向的所有整格平移，涵盖横插和仅部分接触。选择防呆脚位时仍使用 `--max-shift` 的范围。扩展检查发现需复核的接法时也会返回 1。详见[模型边界](#模型边界)。
- 防呆默认只用两边都没接线的脚。只靠这些脚挡不全时，报告会建议在设计里预留一个两边都不接的针位，或换带防呆结构的插座。确认载流够用后，可加 `--key-redundant`，允许剪重复的地、电源、信号脚（同一对网络接了不止一对）。只有一边接线的脚始终不用，因为另一边可能正缺这根线。写回的是工程里的防呆标记，不等于实物已经改装。
- 按图纸插时，如果模块的某路电源一根也没接到主板，会提示「可能没供电」并返回 1。模块另有供电，或这根是输出脚时，加 `--allow-float 网络名` 关掉这条提示。错插时不单独报缺供电，只看实际接触会不会烧。

| 退出码 | 含义 |
|---|---|
| 0 | 依据当前输入和模型，参考插法可用且未发现需复核的风险 |
| 1 | 有高风险候选姿态，或参考插法、网络角色、接线需要复核 |
| 2 | 参考姿态有明确电气冲突，或当前约束下找不到完整插法 |
| 3 | 输入、文件或嘉立创 EDA 操作出错 |

## 三个可运行案例

[步进滑台示例工程](cases/misplug-demo) 含一块底板和两版主控小板，[v3 工程](cases/misplug-v3) 是把主控接口加宽一列空针的改版。底板上的主控、A4988 和 OLED 插座分别对应三个案例。A4988 和两种 OLED 引脚表随仓库提供，代表下面演示的接线版本。

### 案例 1 · 主控小板的引脚画镜像了

v1 主控板的双排针放在背面，脚位仍按底板的正面顺序放置。用正常叠装方向和两个脚位锚点检查两版主控板。

```text
python misplug.py cases/misplug-demo/pcb/base_pcb.epcb2@J2 cases/misplug-demo/pcb/mcu_v1_pcb.epcb2@J1 --face front --expect J2.1=J1.2 --expect J2.12=J1.11 --html mcu-v1.html
python misplug.py cases/misplug-demo/pcb/base_pcb.epcb2@J2 cases/misplug-demo/pcb/mcu_v2_pcb.epcb2@J1 --face front --expect J2.1=J1.2 --expect J2.12=J1.11 --html mcu-v2.html
```

v1 预期退出码 2，主板 J2.1 的 12V 接到模块 J1.2 的 GND。v2 预期退出码 1，指定的接线通过检查，其他姿态中有 14 种存在高风险。打开报告的逐脚对照表即可核对两块板的差异。

#### 将防呆标记写回 EDA 副本

写回需要嘉立创 EDA 专业版桌面客户端，已在 Windows 上用 4.1.128 测试。程序先只读检查工程是否已加载、目标 PCB 是否齐全。客户端刚启动时，若这一步明确超时，程序会在同一会话再检查一次。连续两次超时、目标板不符或遇到其他预检错误，均不会写入本工程。写入超时不会自动重试。请先查看报错阶段和输出目录，核对副本状态。仅当系统找不到客户端时才需要设置路径。

```powershell
# 如需手动指定客户端，取消下一行的注释，并填入本机路径
# $env:LCEDA_PRO = 'C:\路径\lceda-pro\lceda-pro.exe'
python misplug.py cases/misplug-demo/pcb/base_pcb.epcb2@J2 cases/misplug-demo/pcb/mcu_v2_pcb.epcb2@J1 --face front --expect J2.1=J1.2 --expect J2.12=J1.11 --fix out-mcu --audit-grid --html mcu-fix.html
python misplug.py cases/misplug-demo/pcb/base_pcb.epcb2@J2 cases/misplug-demo/pcb/mcu_v2_pcb.epcb2@J1 --face front --expect J2.1=J1.2 --expect J2.12=J1.11 --key-redundant --fix out-mcu-redundant --audit-grid --html mcu-fix-redundant.html
```

使用原工程之外尚未创建的输出目录。写回使用 `.eprj3` 工程内的主板 PCB 和明确指定的模块 PCB 或 CSV。工具在工程副本的原理图、PCB 写入防呆脚属性，在 PCB 丝印上标 `KEY`。模块为 CSV 时，在其副本中移除计划剪除的引脚。工具核对属性和丝印落盘，逐项比较 PCB DRC 违规，并在没有新增违规、复查又与模拟一致时发布副本。

Windows 偶尔会短暂占用已核验的副本目录。若发布受阻，程序会在独立副本上短暂等待，最多额外尝试 4 次目录改名，总等待不超过 1.85 秒。这个过程不会重新调用 EDA 写入。目标目录已经存在时会停止，避免覆盖。

打开 `mcu-fix.html` 查看写回前后结果。默认只用两边都没接线的脚：堵住主板 J2.7、剪掉模块 J1.8，高风险候选姿态从 14 种降到 2 种，正插保留 11 对脚，两块 PCB 的 DRC 计数均为 0 → 0。报告同时提示可以预留空针位，或改用带防呆结构的插座。

宣传短视频展示的是第二条命令：加 `--key-redundant` 后再堵 J2.2、剪 J1.1（一根重复的地线），高风险从 14 种降到 0，正插保留 10 对脚，DRC 同样为 0 → 0。正面转 180° 时，堵孔 J2.7 会挡住 J1.5，J2.2 会挡住 J1.12。剪地线之前要确认剩下的地线载流够用。

**两种方案的复查预期退出码都是 1。** `--key-redundant` 方案在默认错一位的范围内，另有 3 种翻面加错位仍能部分插合。其中两种地线不通，一种未见异常。高风险计数只统计模型分为「高风险」的姿态。剩余并联脚位的载流能力和机械阻挡效果还需实测。

#### v3 · 接口加宽一列空针，不剪地线

v2 只剪空脚时还剩 2 种高风险。[v3 工程](cases/misplug-v3) 把主控接口从 2×6 加宽到 2×7，新增的一列放在原 1、2 脚外侧，两边都不接线，原第 n 脚变成新第 n+2 脚，其余连线与 v2 相同。两块板的原理图 0 错误、0 警告，PCB 0 违规。

```text
python misplug.py cases/misplug-v3/pcb/base_v3_pcb.epcb2@J2 cases/misplug-v3/pcb/mcu_v3_pcb.epcb2@J1 --face front --expect J2.3=J1.4 --expect J2.14=J1.13 --html mcu-v3.html
```

预期退出码 1，19 种错插中 15 种高风险。默认方案只用两边都没接线的脚：堵住主板 J2.2、J2.9，剪掉模块 J1.1、J1.10，模型中的高风险降到 0，不用剪地线。焊反面加向下错 1 位时两块板的地不通，这一种需要复核。命令末尾加 `--fix out-mcu-v3` 可以写回，两块 PCB 的 DRC 均为 0 → 0，正插保留 12 对脚。

当前检查没有可写回的方案时，`--fix` 会打印提示并返回本次检查的退出码。此时 `--html` 记录原始检查结果。

### 案例 2 · A4988 步进驱动插反

对称的双排针允许模块旋转 180°。按本案例使用的电源指定 VMOT 和 VDD 电压。

```text
python misplug.py cases/misplug-demo/pcb/base_pcb.epcb2@J3,J4 cases/a4988.csv --role module:VMOT=12V --role module:VDD=3.3V --html a4988.html
```

预期退出码 1。检查旋转 180° 的候选姿态，可见主板 J4.1 的 12V 与模块 L8 的 DIR 相接。报告也会列出参考接线中 `MS` 和 `MS1` 等命名差异，按底板原理图核对。

把这次反插作为实际装配方向检查，在命令中添加 `--face front --turn 180`。参考接线本身会报 12V 接 DIR，退出码变为 2。

这块驱动板没有两边都空的脚，默认找不到防呆方案，加 `--fix` 也只打印提示、不写副本。确认载流够用后加 `--key-redundant`，可以用一根重复的地线写回。使用上述客户端与另一个新目录。

```text
python misplug.py cases/misplug-demo/pcb/base_pcb.epcb2@J3,J4 cases/a4988.csv --role module:VMOT=12V --role module:VDD=3.3V --key-redundant --fix out-a4988 --html a4988-fix.html
```

实测主板标注 J4.2，模块引脚表副本移除 R2。主板 PCB DRC 计数为 0 → 0，模型中的高风险候选姿态从 10 种降到 0。复查仍会提示参考接线的信号命名差异，退出码为 1。

### 案例 3 · OLED 屏买错了脚位版本

两种 OLED 的前两脚对调。两条命令使用同一装配方向和脚位对应关系检查两种引脚表。

```text
python misplug.py cases/misplug-demo/pcb/base_pcb.epcb2@J6 cases/oled_vcc.csv --face front --expect J6.1=1 --role module:VCC=3.3V --html oled-vcc.html
python misplug.py cases/misplug-demo/pcb/base_pcb.epcb2@J6 cases/oled_gnd.csv --face front --expect J6.1=1 --role module:VCC=3.3V --html oled-gnd.html
```

VCC 在前的版本预期退出码 2，主板 J6.2 的 3.3V 与模块 GND 相接。GND 在前的版本能按指定姿态使用，预期退出码 1，因为错插候选仍需复核。对 GND 在前的版本省略 `--role` 再运行一次，可在报告看到 `VCC` 电压未知和复核提示。

### 样例外复现 · 树莓派 40 针 GPIO

[rpi40.csv](cases/rpi40.csv) 依据[树莓派官方 GPIO 引脚图](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html#gpio)录入（2×20，针距 2.54 mm）。只输入一个文件，假设另一侧逐脚对应。这是独立于步进滑台的引脚表自检，未使用真实扩展板或改动实物。

```text
python misplug.py cases/rpi40.csv --face front --expect 1=1 --expect 2=2 --html rpi40.html
```

预期退出码 1。转 180° 时 2 脚 5V 碰 39 脚 GND，左右错一位时 4 脚 5V 碰 6 脚 GND，上下错一排和焊反面时 5V 接到 3.3V。一个针距内共 19 种错插，其中 17 种高风险。另 2 种只插进一排，模型未见异常。这个接口没有两边都空的脚，默认不给防呆方案。假设对接件可以更改并确认载流后，加 `--key-redundant` 模拟把第 14、39 两对重复的地脚用于防呆，这个范围内高风险从 17 种降到 0。保留树莓派原有排针时，请改用带定位结构的转接件并另行验证。

### 带防呆外壳的接插件怎么用

先看报告里的「预期插法」，核对每一脚，再看其他插法能否被实物的外壳挡住。以 Qwiic 为例，[厂商说明](https://www.sparkfun.com/sparkfun-qwiic-cable-kit.html)中这款四针接头有方向限制，针距 1 mm。[示例 CSV](cases/qwiic.csv) 按[公开针序](https://learn.adafruit.com/introducing-adafruit-stemma-qt/technical-specs)手工录入 GND、3V3、SDA、SCL。这里假设线缆两端按编号逐脚对应，用同一份针表模拟对端。

```powershell
python misplug.py cases/qwiic.csv --face front --turn 0 --max-shift 0 --html qwiic.html
```

预期结果为正插 4/4 脚对上，没有正插告警。另有「转 180°」的候选报「地没接上」，所以整条命令退出 1。`--face` 和 `--turn` 只指定参考方向，`--max-shift 0` 只排除平移。程序没有外壳模型，仍会检查反插。

确认实物接头确实挡住反插后，才能排除这一项。若换成裸排针、转接线或自制线束，请用实际两端的针表重跑。外壳无法纠正线束内部接错、供电不符或图纸里的信号对调。

## 验收复现

```text
python test_misplug.py
```

上述 33 项测试包含独立网格穷举、错误注入、Qwiic 对照、模拟 EDA 超时及副本发布受阻，不需要安装 EDA。请使用正常模式运行，避免 `python -O` 禁用断言。

安装嘉立创 EDA 专业版后可一次运行 23 项检查，并在临时副本上逐板检查 DRC。下列命令会保留四份写回后的工程：主控 v2 和 v3 的默认方案各一份，`--key-redundant` 方案两份。

```text
python verify_demo.py --eda --out demo-eda
```

打开 `demo-eda/index.html`。验收脚本核对实际诊断、退出码、HTML、写回脚位和 24 个原始输入文件的 SHA-256。所有预期得到满足时脚本返回 0。具体案例出现预期的冲突或输入错误也算通过。只读预检最多检查两次。预检通过后，若只读 DRC 调用明确超时，验收脚本会关闭会话，换新副本重试一次并记录。写回失败会中止验收。

### 立项目标验收表

表中的文件位于验收输出目录。函数名可在 [test_misplug.py](test_misplug.py) 与 [verify_demo.py](verify_demo.py) 查找。

| 立项目标 | 可复查的证据 | 本次结果 |
|---|---|---|
| 离线读取、三组可运行案例、带图报告 | `index.html`、`mcu-v1.html`、`a4988-180.html`、`oled-vcc.html` | 镜像时 12V 碰地，驱动反插时 12V 碰 DIR，屏幕版本不符时 3.3V 碰地。三项指定错误装配均返回 2 |
| 旋转、翻面、错位的接线逐一核对 | `test_no_pose_is_missed`、`test_grid_audit_matches_exhaustive_offsets_and_crosswise_contacts` | 对随附接口按接触脚对集合比对。主控 v2 与 A4988 防呆前后，整格平移含横插均与独立穷举一致 |
| 注入错误检出率 ≥ 95% | `test_injected_faults_are_found` | 同一示例底板三个接口的 550 个单点错误，自动推定 548/550（99.6%），已知正面 0° 时 550/550 |
| 正插保留、示例高风险降至 0 | `mcu-eda-default.html`、`mcu-eda.html`、`a4988-eda.html`、`mcu-v3-eda.html` | 默认只剪两边都空的脚：主控 v2 为 14 → 2，A4988 没有可用方案。加 `--key-redundant`（剪一根重复的地线，需确认载流）：一个针距内 14 → 0、10 → 0，正插保留 10、15 对脚，两项仍需复核。主控 v3 加一列空针后，默认方案即为 15 → 0，正插保留 12 对脚，不剪地线，一项需复核。扩大范围的结果见下表 |
| 原理图与 PCB 设计检查，副本写回不新增 PCB 违规 | `summary.json` 的 `board_drc`、`cases` 和四份工程副本 | 示例工程三块板和 v3 工程两块板的原理图各 0 错误、0 警告，PCB 各 0 违规。修改前后逐项对比 PCB 违规，核对属性和 KEY 丝印，均通过 |
| 缺文件、错位号、无 EDA 均安全退出 | `terminal.log`、`summary.json` 的 `source_sha256` | 三个异常均返回 3，未发布不完整副本，24 个原始输入文件校验一致 |
| 中文说明、标准库工具、公开交付 | 本文、[主程序](misplug.py)、[报告](report.py)、[调用指南](SKILL.md) | 本地已验证，已在 GitHub 以 MIT 许可证开源，宣传短视频已发布 |

注入测试只统计按原姿态插入时接通网络发生变化的样本。相对原板新增诊断计为检出。自动推定漏掉的两例是 OLED 镜像和 A4988 整排倒序。此时模块旋转 180° 后仍能找到与原板相似的接线，工具无法据此知道实际安装方向。第二组测试事先固定了这批图纸的正面和角度。两组使用相同的 550 个样本，结果只描述这组回归测试，不能外推到其他工程。

## 模型边界

**把同一份副本的搜索范围加倍，会怎样？** `verify_demo.py --eda` 写回后会直接重读副本，保留原来的防呆脚位，将最大错位从 1 个针距改成 2 个针距。结果如下。

| 防呆副本 | 最多错一个针距 | 最多错两个针距 | 新增范围内的高风险接触举例 |
|---|---:|---:|---|
| MCU v2 · `--key-redundant` | 0 种高风险 | 2 种高风险 | 右移一位并上移一位，J2.4 GND 碰到 J1.2 12V |
| A4988 · `--key-redundant` | 0 种高风险 | 3 种高风险 | 下移两位，J4.3 M2B 碰到 R1 VMOT（12V） |
| MCU v3 · 默认，只剪空脚 | 0 种高风险 | 3 种高风险 | 转 180° 并左移两位，J2.6 GND 碰到 J1.6 3V3 |

选择检查范围时要看实物可能移动多少。如果外壳没有限制这种偏移，需要继续调整机械结构。

**如果把模块横过来，只插进几根针呢？** 在常规命令末尾加 `--audit-grid`。下面的命令无需打开 EDA。

```text
python misplug.py cases/misplug-demo/pcb/base_pcb.epcb2@J2 cases/misplug-demo/pcb/mcu_v2_pcb.epcb2@J1 --face front --expect J2.1=J1.2 --expect J2.12=J1.11 --audit-grid --html mcu-grid.html
python misplug.py cases/misplug-demo/pcb/base_pcb.epcb2@J3,J4 cases/a4988.csv --role module:VMOT=12V --role module:VDD=3.3V --audit-grid --html a4988-grid.html
python misplug.py cases/misplug-v3/pcb/base_v3_pcb.epcb2@J2 cases/misplug-v3/pcb/mcu_v3_pcb.epcb2@J1 --face front --expect J2.3=J1.4 --expect J2.14=J1.13 --audit-grid --html mcu-v3-grid.html
```

| 同一防呆方案 | 允许任意整格错位，0° / 180° | 另查横插，90° / 270° | 合计高风险接法 |
|---|---:|---:|---:|
| MCU v2 · 默认，只剪空脚 J2.7 / J1.8 | 33 | 64 | 97 |
| MCU v2 · `--key-redundant` | 18 | 19 | 37 |
| A4988 · 默认，没有方案（原接口） | 102 | 81 | 183 |
| A4988 · `--key-redundant` | 43 | 59 | 102 |
| MCU v3 · 默认，只剪空脚 J2.2、J2.9 / J1.1、J1.10 | 22 | 52 | 74 |

主控板正面右移四格，防呆后仍有三对脚能对上，其中模块 J1.2 的 12V 会碰到底板 J2.9 的 STEP。扩展检查只支持与图纸坐标轴对齐、落在同一针距网格上的接口。正反两面均计算，针遇到堵孔则排除，未落入孔中的针按悬空处理，至少两对针孔接触。相同脚对集合只算一次。角度相对输入坐标，展开报告中的接法表可按朝向和定位脚对重现。模型没有计算外壳是否真的允许插入，计数也不代表损坏概率。

**多大的接插件能算？** 下表为本机（Windows 11，Python 3.11）单次运行时间，含防呆搜索。80 针、96 针为合成的自配排针，不随仓库提供。

| 接插件 | 针数 | 用时 |
|---|---:|---:|
| 示例主控插座（2×6） | 12 | 约 0.5 秒 |
| 树莓派 GPIO（2×20） | 40 | 约 1 秒 |
| 合成双排（2×40） | 80 | 约 6 秒 |
| 合成三排（3×32） | 96 | 约 7 秒 |

- 针孔按焊盘中心匹配，默认容差 0.4 mm。适合单排或多排排针的检查，输入多个接插件时按整个模块计算。板框、器件碰撞、接插件外壳、排线及其锁扣需单独检查。
- 电气分析依赖角色和电压。两路电源相连而电压不明时需复核。电源碰地、高于 3.6 V 或低于 0 V 的电源接信号脚都标为高风险。保护电路、限流、特殊耐压和主动驱动方向需单独核对。
- 防呆搜索最多选择两对脚，默认只在两边都没接线的脚里选；加 `--key-redundant` 时才考虑重复网络的脚，并保留必接脚和每种有效网络连接的最后一对；只有一边接线的脚始终不选。先用原有错插估出每个方案的下限，再按下限从小到大逐案重新枚举并重放原姿态，下限不可能更优时停止，所选方案与逐个复算相同。优先减少剩余高风险，再减少剪针数，同等条件优先悬空脚。重复网络减少并联脚可能降低载流能力。写回的是工程标记，用于指导装配，不代表实物已改装。
- HTML 的线框按焊盘范围绘制，仅作为脚位对照示意。

## 让 AI 调用

[SKILL.md](SKILL.md) 说明如何确定接插件、补充装配条件、核对电气角色和生成报告。可以将整个项目目录放入支持 Skill 的工具，例如 `~/.claude/skills/misplug`。

## 许可证

[MIT](LICENSE)
