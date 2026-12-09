# 模块化测控板 AI 设计与接口校核助手

本项目面向改板后的验收。工程师提供接口定义、线束来向和必需的板面标识，Codex 将其整理为待确认的约束。检查程序从嘉立创 EDA 专业版读取实际工程，逐项报告预期值、实际值、器件和位置。参赛题目来自日化小试工作站与专用环境监测设备。

## 案例与验收目标

| 案例 | 工程改动 | 必须观察到的结果 |
|---|---|---|
| 日化小试工作站采集接口 | 同时交换原理图和 PCB 的两根信号 | 报出两个针号、预期信号及实际信号。正确版和修正版均通过。 |
| 专用环境监测排线座 | 保持针序，旋转连接器 90° | 根据已确认的进线方向指出位置与角度。缺少进线约束时请求确认。 |
| 接口用途丝印 | 仅移除指定接口旁的用途标识 | 定位漏标的接口，相邻接口保持通过，补回后告警消失。 |
| 多通道生物电采集板导联与空贴钢网 | 在独立教学板交换第三、第四路导联，同时给 13 个空贴电阻保留钢网开口 | 指出两个错误接口，另四口通过。逐一报出 13 个顶层空贴位号、共 26 个开口；顶、底各一枚应装电阻保持正确，修正版全部通过。 |

前三例为立项目标，第四例为追加的真实场景脱敏验证。四例均对照嘉立创原生 DRC，并记录正确对象误报和修正后残留告警。

**实测。** 十二份公开工程的原理图 DRC、PCB DRC 和飞线均为 0。四个案例共检出 19/19 项预设问题，误报、漏报及修正后残留均为 0。计数按检查项：两针互换计两个针脚，空贴钢网按位号计数，每个电阻的两个开口合计一项。另验证了缺少进线要求时提示确认，以及 Codex 从自然语言定位漏印的接口。[实测记录](evidence/README.md) · [前三例的视频](https://github.com/songbinglin999-ux/eda-board-review/releases/tag/v0.1.0)

<img src="evidence/silk-faulty-top.png" alt="嘉立创原生顶层装配图，J1 上方缺少 SENSOR，右侧 J2 上方仍保留 SENSOR" width="440">

上图为嘉立创实际导出的故障板顶层装配图。两只连接器均保留位号，漏掉的是左侧 J1 的用途说明。

## 使用方式

安装支持命令行的嘉立创 EDA 专业版和 Python 3.9 以上。示例以 macOS 的终端命令展示。已在 Apple Silicon 的嘉立创 EDA 专业版 4.1.126 上运行。可根据本机安装情况设置 `EDA_CLI`，指向桌面客户端的可执行文件。若 `lceda-pro` 或 `easyeda-pro` 已在 PATH 中，可跳过该设置。[官方 CLI 接入说明](https://github.com/easyeda/easyeda-cli-skill)

```sh
git clone https://github.com/songbinglin999-ux/eda-board-review.git
cd eda-board-review
python3 -m unittest discover -s tests -v
python3 verify_examples.py --case pins
python3 verify_examples.py --case bioports
python3 verify_examples.py
```

最后一个命令依次重开十二份 .eprj3 工程，对一个实测方向快照额外移除进线要求。第四例还会读取装配清单和该版本实际导出的双面锡膏 Gerber。程序检查原生 DRC、飞线、命中对象以及对应的预期值和实际值。每个版本的原始快照和完整报告保存在 `results/<案例>/<版本>/`。故障版应产生预定告警，整个验收命令在所有对照满足预期时返回 0。

**通过 Codex 审自己的板。** 将 `skills/eda-board-review` 整个目录放入工程的 `.agents/skills/`，在该工程开启新的 Codex 聊天，提供 .eprj3 原生工程和工程师确认的接口或装配记录。例如可以说“用 eda-board-review 核对这块板。J1、J2 顶面各需一处 SENSOR，位置为各器件原点向上 4 mm，允许误差 1 mm。列出位号、预期、实测和位置。”宿主模型提取要求，工具从只读副本取证，报告保留足够信息供人工复核。

**直接检查自己的工程。** 按 `examples/<案例>/constraints.json` 的格式写入实际要求，再运行以下命令。工程边界是单板、一页原理图和一个 PCB，支持带空格和中文的路径。

```sh
mkdir -p results
python3 skills/eda-board-review/scripts/extract.py "/path/to/Board.eprj3" --output results/snapshot.json
python3 skills/eda-board-review/scripts/review.py results/snapshot.json constraints.json --output results/report.json
python3 skills/eda-board-review/scripts/inventory.py results/snapshot.json --output results/inventory.json
```

报告每条检查都有稳定的 id、位号、期望值、实际值和依据，适合按 id 比较修改前后结果。`review.py` 的退出码为 0（通过）、1（有确定不符）、3（需人工确认）或 2（输入输出错误）。

用随附的实测报告复现修改前后对照。下列命令会找出已恢复的 J1.2 和 J1.3，其余八项持续通过。换掉或删除约束将单列为约束变化。

```sh
mkdir -p results
python3 skills/eda-board-review/scripts/compare.py evidence/pins/faulty/report.json evidence/pins/fixed/report.json --output results/delta.json
```

## 与现有工具的分工

| 工程师的问题 | 使用的依据与判断 |
|---|---|
| 线宽、间距或原生网表检查是否报错？ | 实际运行原理图和 PCB DRC，分别记录违规条数和详情。 |
| 图和板的针序一致，线束是否仍然会接错？ | 将外部接口表与原理图网络、PCB 焊盘逐针比对。报告展示三者的值。 |
| 焊盘针序正常，排线还能从外壳开口插入吗？ | 用工程师确认的封装插口方向、实际装配面及旋转角计算入口，再和线束来向对照。缺少方向要求时给出待确认项。 |
| 两个接口旁应印同样的用途文字，是否各有一处？ | 读取指定面的实际丝印文字并比较局部锚点。一个文字只归给一个最近接口，等距时要求复核。 |
| BOM 和贴片坐标都排除了某电阻，制造文件还会给它上膏吗？ | 按位号交叉核对 BOM、CPL 和两面 X2 正片闪绘，与同面应装对照一起验收。[第四例与独立运行命令](examples/bioports/README.md) |
| 布局、布线、铺铜、丝印、极性方向和装配空间还需看什么？ | 从快照提取器件位置、实际短线段、过孔、铺铜子区、文字锚点与装配面，附所缺的结构或工艺信息。差分耦合、铜岛连通、丝印遮挡和插拔空间等保留人工复核。 |

本仓库中新写的工具代码采用 [MIT 许可证](LICENSE)。示例板使用的第三方资产按其原许可署名，清单见 [示例说明](examples/README.md)。

#嘉立创EDA AI生态热身赛
