# 用脚本在嘉立创 EDA 里生成 v3 工程

[cases/misplug-v3](../../cases/misplug-v3) 是用本目录的脚本，从 [cases/misplug-demo](../../cases/misplug-demo) 生成的。脚本由 AI 编写，通过 `lceda-pro` 命令行调用嘉立创 EDA 专业版的接口，把主控接口从 2×6 加宽到 2×7。新增的一列放在原 1、2 脚外侧，两边都不接线，原第 n 脚变成新第 n+2 脚。

```text
python -B -X utf8 tools/v3/build_v3.py 新目录          # 无界面，约 3 分钟
python -B -X utf8 tools/v3/build_v3.py 新目录 --show   # 打开 EDA 窗口，每步改前停 2 秒、改后停 4 秒，便于录屏
```

运行需要嘉立创 EDA 专业版桌面客户端，已在 Windows 上用 4.1.128 测试。输出目录必须是新目录。每一步单开一个会话：先用 misplug 的只读预检确认工程已载入，再执行这一步，最后关闭会话。

| 步骤 | 脚本 | 做什么 |
|---|---|---|
| 1 | [v3_rename.js](v3_rename.js) | 两块板改名为 mcu_v3、base_v3，删除用不到的 mcu_v1 |
| 2、5 | [v3_sch.js](v3_sch.js) | 原理图换成 14 针器件，原第 n 脚的带网名短线挪到第 n+2 脚，并核对原空脚与 v2 一致 |
| 3、6 | [v3_pcb.js](v3_pcb.js) | PCB 导入变更，新 3～14 脚对准原 1～12 脚。坐标和网络都核对一致后才保存 |
| 4 | [v3_route.js](v3_route.js) | 主控板的 12V 走线绕到新空列外侧，然后重铺铜 |
| 7 | [v3_base_route.js](v3_base_route.js) | 库里 14 针母座的焊盘比原 12 针的大（70.9 mil 对 66.9 mil），换上后有 47 处间距违规。只拆违规的网络并自动布线，地线只拆违规的几段，DRC 为 0 才保存 |
| 8 | [v3_nc.js](v3_nc.js) | 给两边都不接线的排针脚打非连接标识 |
| 9 | [v3_orphans.js](v3_orphans.js) | 删除 mcu_v1 留下的原理图和 PCB |
| 10 | [v3_schname.js](v3_schname.js) | 原理图改名为 `板名_sch` |
| 11 | [v3_silk.js](v3_silk.js) | 主控 PCB 丝印上的板名从 mcu v2 改为 mcu v3 |

自动布线每次的走法可能不同，所以重新生成的工程不会与仓库里的逐字节相同。仓库里的版本做过以下核对：

- 两块板原理图 0 错误、0 警告，PCB 0 违规。
- 网表逐脚对比：除排针按 n → n+2 重新编号、新增两个空脚外，每个器件每个焊盘的网络都与 v2 相同。
- misplug 的结论见主 README 的「v3 · 接口加宽一列空针」。

`verify_demo.py --eda` 每次都会重新检查仓库版本的 DRC 和写回。

## 途中发现的接口问题

客户端 4.1.128，pro-api 0.3.101。

| 现象 | 绕开办法 |
|---|---|
| 同一会话先 `copyBoard` 再 `modifyBoardName`，会改到别的板子。看起来是按名字排序后的位置，去改按创建顺序排列的列表 | 不复制板子，整个工程另存后原地改名 |
| 工程刚打开时，`modifyBoardName` 有时返回 false | 重试调用本身，并回读核对 |
| `modifySchematicName` 改成与板子同名时返回 false，不报原因 | 命名为 `板名_sch` |
| `pcb_PrimitivePad.modify` 改焊盘尺寸，当场能读到新值，保存后重开就恢复原样 | 不改焊盘，改为重新布线 |
| `lib_Device.searchByProperties` 不按传入的封装名过滤 | 未解决 |
| 无界面会话里工程库不可用，无法给器件换封装 | 未解决 |
| `pcb_Net.getNetlist` 返回的内容不能按 JSON 解析 | 逐个器件读取焊盘网络 |
| 客户端闲置后，第一次调用可能卡住不返回 | 每步先只读预检，超时后在同一会话再查一次 |
| `open --path` 给相对路径时，客户端按自己的目录解析，找不到工程也不报错 | 一律传绝对路径 |
