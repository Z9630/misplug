# misplug：插错了会烧什么？

`#嘉立创EDA AI生态热身赛` · 工具生态赛道

底板和模块可以各自通过 DRC，插反或错位时却把电源接到了地或信号脚。misplug 读取嘉立创 EDA 工程中的焊盘坐标和网络，列出模型可枚举的候选插法，给出涉及的具体脚对，并为合适的排针提出堵孔、剪针方案。

![步进滑台底板的 PCB 视图](cases/base.png)

## 安装与运行

检查使用 Python 3.11 标准库。下载完整仓库，在本目录运行下面的命令即可离线复现 10 项检查。输出目录必须是新目录，打开其中的 `index.html` 可查看报告、终端记录和源文件校验结果。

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
- 已知装配关系时，用 `--face front` 或 `--face back` 指定模块朝上的一面，通过一个或多个 `--expect 主板脚=模块脚` 指定必须接合的脚对。引脚号全接口唯一时可省略位号，例如 `--expect J6.1=1`。这些脚对仍接受电气检查，防呆建议也会保留它们。输入不足时，工具会尝试推定姿态，并标明需要复核的歧义。
- 已知两张图的相对朝向时，可配合 `--face` 使用 `--turn 0`、`90`、`180` 或 `270`。坐标按 x 向右、y 向上理解，背面先反转 y，再逆时针旋转。允许约 2.9° 的计算偏差。角度只约束参考姿态，其他方向仍参与错插检查。省略时报告会标出推定角度，请对照实物确认。
- 检查网络角色及电压后再读结论。可重复用 `--role` 覆盖，如 `--role module:VMOT=12V`、`--role host:SHLD=GND`。省略 `host:` 或 `module:` 时设置作用于两侧同名网络。
- `--max-shift` 默认枚举最多错一个针距。HTML 报告显示参考姿态、候选姿态、逐脚匹配和两侧网络角色。

| 退出码 | 含义 |
|---|---|
| 0 | 依据当前输入和模型，参考插法可用且未发现需复核的风险 |
| 1 | 有高风险候选姿态，或参考插法、网络角色、接线需要复核 |
| 2 | 参考姿态有明确电气冲突，或当前约束下找不到完整插法 |
| 3 | 输入、文件或嘉立创 EDA 操作出错 |

## 三个可运行案例

[步进滑台示例工程](cases/misplug-demo) 含一块底板和两版主控小板。底板上的主控、A4988 和 OLED 插座分别对应三个案例。A4988 和两种 OLED 引脚表随仓库提供，代表下面演示的接线版本。

### 案例 1 · 主控小板的引脚画镜像了

v1 主控板的双排针放在背面，脚位仍按底板的正面顺序放置。用正常叠装方向和两个脚位锚点检查两版主控板。

```text
python misplug.py cases/misplug-demo/pcb/base_pcb.epcb2@J2 cases/misplug-demo/pcb/mcu_v1_pcb.epcb2@J1 --face front --expect J2.1=J1.2 --expect J2.12=J1.11 --html mcu-v1.html
python misplug.py cases/misplug-demo/pcb/base_pcb.epcb2@J2 cases/misplug-demo/pcb/mcu_v2_pcb.epcb2@J1 --face front --expect J2.1=J1.2 --expect J2.12=J1.11 --html mcu-v2.html
```

v1 预期退出码 2，主板 J2.1 的 12V 接到模块 J1.2 的 GND。v2 预期退出码 1，指定的接线通过检查，其他姿态中有 14 种存在高风险。打开报告的逐脚对照表即可核对两块板的差异。

#### 将防呆标记写回 EDA 副本

写回需要嘉立创 EDA 专业版桌面客户端。在 Windows 4.1.128 上，主控板案例已验证从 EDA CLI 未连接状态启动，以及客户端已就绪时写回。若遇到连接超时，可先手动打开客户端，等主界面就绪后重试。对于 PATH 之外的客户端，可以用 PowerShell 环境变量指定位置。

```powershell
$env:LCEDA_PRO = 'C:\路径\lceda-pro\lceda-pro.exe'
python misplug.py cases/misplug-demo/pcb/base_pcb.epcb2@J2 cases/misplug-demo/pcb/mcu_v2_pcb.epcb2@J1 --face front --expect J2.1=J1.2 --expect J2.12=J1.11 --fix out-mcu --html mcu-fix.html
```

使用原工程之外尚未创建的输出目录。写回使用 `.eprj3` 工程内的主板 PCB 和明确指定的模块 PCB 或 CSV。工具在工程副本的原理图、PCB 写入防呆脚属性，在 PCB 丝印上标 `KEY`。模块为 CSV 时，在其副本中移除计划剪除的引脚。工具核对属性和丝印落盘，逐项比较 PCB DRC 违规，并在没有新增违规、复查又与模拟一致时发布副本。

打开 `mcu-fix.html` 查看写回前后结果。两块 PCB 的 DRC 计数均为 0 → 0。按报告模拟堵住主板 J2.7 和 J2.2、剪掉模块 J1.8 和 J1.1 后，高风险候选姿态从 14 种降到 0，正插保留 10 对脚。正面转 180° 时，堵孔 J2.7 会挡住 J1.5，J2.2 会挡住 J1.12。

**复查预期退出码为 1。** 默认错一位的范围内，另有 3 种翻面加错位仍能部分插合。其中两种地线不通，一种未见异常。高风险计数只统计模型分为「高风险」的姿态。剩余并联脚位的载流能力和机械阻挡效果还需实测。

当前检查没有可写回的方案时，`--fix` 会打印提示并返回本次检查的退出码。此时 `--html` 记录原始检查结果。

### 案例 2 · A4988 步进驱动插反

对称的双排针允许模块旋转 180°。按本案例使用的电源指定 VMOT 和 VDD 电压。

```text
python misplug.py cases/misplug-demo/pcb/base_pcb.epcb2@J3,J4 cases/a4988.csv --role module:VMOT=12V --role module:VDD=3.3V --html a4988.html
```

预期退出码 1。检查旋转 180° 的候选姿态，可见主板 J4.1 的 12V 与模块 L8 的 DIR 相接。报告也会列出参考接线中 `MS` 和 `MS1` 等命名差异，按底板原理图核对。

把这次反插作为实际装配方向检查，在命令中添加 `--face front --turn 180`。参考接线本身会报 12V 接 DIR，退出码变为 2。

此案例也可写回。使用上述客户端与另一个新目录。

```text
python misplug.py cases/misplug-demo/pcb/base_pcb.epcb2@J3,J4 cases/a4988.csv --role module:VMOT=12V --role module:VDD=3.3V --fix out-a4988 --html a4988-fix.html
```

实测主板标注 J4.2，模块引脚表副本移除 R2。主板 PCB DRC 计数为 0 → 0，模型中的高风险候选姿态从 10 种降到 0。复查仍会提示参考接线的信号命名差异，退出码为 1。

### 案例 3 · OLED 屏买错了脚位版本

两种 OLED 的前两脚对调。两条命令使用同一装配方向和脚位对应关系检查两种引脚表。

```text
python misplug.py cases/misplug-demo/pcb/base_pcb.epcb2@J6 cases/oled_vcc.csv --face front --expect J6.1=1 --role module:VCC=3.3V --html oled-vcc.html
python misplug.py cases/misplug-demo/pcb/base_pcb.epcb2@J6 cases/oled_gnd.csv --face front --expect J6.1=1 --role module:VCC=3.3V --html oled-gnd.html
```

VCC 在前的版本预期退出码 2，主板 J6.2 的 3.3V 与模块 GND 相接。GND 在前的版本能按指定姿态使用，预期退出码 1，因为错插候选仍需复核。对 GND 在前的版本省略 `--role` 再运行一次，可在报告看到 `VCC` 电压未知和复核提示。

## 验收复现

```text
python test_misplug.py
```

上述测试使用独立网格穷举和错误注入，不需要安装 EDA。请使用正常模式运行，避免 `python -O` 禁用断言。

安装嘉立创 EDA 专业版后可一次运行 12 项案例，并在临时副本上逐板检查 DRC。下列命令会保留两份写回后的工程。

```text
python verify_demo.py --eda --out demo-eda
```

打开 `demo-eda/index.html`。验收脚本核对实际诊断、退出码、HTML、写回脚位和 14 个原始输入文件的 SHA-256。所有预期得到满足时脚本返回 0。具体案例出现预期的冲突或输入错误也算通过。只读 DRC 调用如遇 `REQUEST_TIMEOUT`，会在关闭原会话后换新副本重试一次并记录。写回失败会中止验收。

| 立项目标 | 怎么核验 |
|---|---|
| 读取焊盘和网络，分析插反、翻面和错位 | 用示例工程运行三个案例，查看参考姿态和其他候选的逐脚结果。测试用独立 2.54 mm 网格枚举与示例接口比对 |
| 错误注入检出率达到 95% | 同一示例底板的三个接口，550 个改变接通网络的单点错误。自动推定检出 548 个（99.6%），预先指定正面 0° 时检出 550 个。相对原板新增诊断计为检出 |
| 建议的防呆在模型内消除高风险姿态 | 对案例 1 的 v2 运行 `--fix`，用同一份 HTML 对照前后候选数量并核对原理图、PCB 中的属性和丝印 |
| 通过嘉立创 EDA 写回工程副本并复核 | Windows 上使用嘉立创 EDA 4.1.128 验证。底板、MCU v1、v2 原理图均为 0 错误、0 警告，PCB 均为 0 违规。两次写回逐项比较修改前后 PCB 违规，原文件校验一致 |
| 异常能定位到输入或 EDA 操作 | 离线测试覆盖错误文件路径、位号和 EDA 不可用场景。也可把案例 1 中的 `@J2` 改成 `@J999`，演示诊断和退出码 3 |

自动推定漏掉的两例是 OLED 镜像和 A4988 整排倒序。此时模块旋转 180° 后仍能找到与原板相似的接线，工具无法据此知道实际安装方向。第二组测试事先固定了这批图纸的正面和角度。两组使用相同的 550 个样本，结果只描述这组回归测试，不能外推到其他工程。

## 模型边界

- 针孔按焊盘中心匹配，默认容差 0.4 mm。适合单排或多排排针的检查，输入多个接插件时按整个模块计算。板框、器件碰撞、接插件外壳、排线及其锁扣需单独检查。
- 电气分析依赖角色和电压。两路电源相连而电压不明时需复核。电源碰地和高于 3.6 V 的电源接信号脚都标为高风险。保护电路、限流、特殊耐压和主动驱动方向需单独核对。
- 防呆搜索最多选择两对脚，保留必接脚和每种有效网络连接的最后一对。逐案重新枚举并重放原姿态，优先减少剩余高风险，再减少剪针数，同等条件优先悬空脚。重复网络减少并联脚可能降低载流能力。工程标记用于指导装配。
- HTML 的线框按焊盘范围绘制，仅作为脚位对照示意。

## 让 AI 调用

[SKILL.md](SKILL.md) 说明如何确定接插件、补充装配条件、核对电气角色和生成报告。可以将整个项目目录放入支持 Skill 的工具，例如 `~/.claude/skills/misplug`。
