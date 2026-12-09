# 原生工程验收记录

2026 年 12 月 9 日，在 macOS Apple Silicon 上使用嘉立创 EDA 专业版 4.1.126，逐一复制和重开十二份公开工程。每次都从该版本的原理图与 PCB 重新读取原生对象并运行 DRC。前三例对应立项时的场景，第四例追加导联和钢网复核。所有工程均为赛期内新建的最小示例。

| 案例 | 正确版 | 故障版实测 | 修正版 |
|---|---|---|---|
| 工作站采集接口 | 8 个接口针脚通过 | J1.2 期望 SDA，图和板都是 SCL；J1.3 期望 SCL，图和板都是 SDA。J2 四脚通过。 | 8 个接口针脚通过 |
| 专用环境监测排线座 | 顶面入口朝下 270° | 六个信号针序保持不变。J1 的实际入口朝右 0°，相对预期偏转 90°，超过允许的 5°。 | 实测回到 270° |
| 顶面用途丝印 | 两个接口均找到 SENSOR | J1 的文字窗口以 (10, −12) mm 为中心，半径 1 mm，窗口内无匹配文字。J2 仍在 (28, −12) mm 找到 SENSOR。两个器件的位号都在。 | 两处均找到 SENSOR |
| 多通道生物电采集板 | 6 个接口、13 个空贴和 2 个应装对照通过 | J3 与 J4 的 1 脚同时在图和板上交换。R1–R13 没有列入装配 BOM 和 CPL，却各有 2 个顶层锡膏开口。2 个应装对照保持通过。 | 2 个接口恢复，13 个空贴位号的 26 个多余开口全部清除 |

十二份工程的原理图 DRC、PCB DRC 和飞线数均为 0。十九项已知故障全部命中，已检查对象误报 0 项、漏报 0 项，修正后残留 0 项。数字按确定性检查编号计算，空贴开口按所属位号计数。另用排线座故障快照移除期望进线方向，程序只将 J1 方向列为待确认。上述数字描述这组公开案例。[汇总数据](summary.json) · [输入文件 SHA-256](input-sha256.json)

| 可复核数据 | 针序 | 方向 | 丝印 |
|---|---|---|---|
| 三版读回结果 | [针序对照](pins/benchmark.json) | [方向对照](orientation/benchmark.json) | [丝印对照](silk/benchmark.json) |
| 每项的预期和实际 | [针序详情](pins/faulty/report.json) | [方向详情](orientation/faulty/report.json) | [丝印详情](silk/faulty/report.json) |
| 从 EDA 提取的原始量 | [针脚快照](pins/faulty/snapshot.json) | [装配面与旋转](orientation/faulty/snapshot.json) | [实测文字锚点](silk/faulty/snapshot.json) |

[缺少进线方向的报告](orientation/missing-direction-report.json)

第四例可分别复查 [三版对照](bioports/benchmark.json)、[原生导联读回](bioports/faulty/report.json)、[BOM/CPL 与两面钢网逐项报告](bioports/faulty/stencil-report.json)、[两个接口的修复差异](bioports/delta.json)、[十三个空贴位号的修复差异](bioports/stencil-delta.json) 和 [嘉立创与 KiCad 双导出器的开口几何核对](bioports/stencil-export-equivalence.json)。

## 宿主独立验证

在 Codex（OpenAI）中另开独立任务，先只提供自然语言装配要求和本 Skill，要求自行整理约束。生成约束后才提供待审工程，工程路径没有标注故障位置。该任务重新启动官方 CLI，读出原生工程并运行核查。J1 的用途文字缺失，J2 通过，原理图和 PCB 各 0 条 DRC。独立生成的约束与用例约束的 JSON 值一致，实际报告逐项一致。Anthropic 宿主仍待实测。

[自然语言输入](codex/装配依据.txt) · [模型生成的约束](codex/constraints.json) · [独立快照](codex/snapshot.json) · [独立报告](codex/report.json)

实测宿主为 Codex，配置的 OpenAI 模型标识为 `gpt-6.2-astra`，测试日期为 2026-12-09。复现时，在新的 Codex 聊天中加载本项目的 `eda-board-review` 技能，提供上述自然语言输入，请模型生成 `constraints.json`。再将 `examples/silk/faulty` 整个文件夹复制到不带结果提示的路径交给它。底层调用可按下列命令复核。

```sh
mkdir -p results
python3 skills/eda-board-review/scripts/extract.py examples/silk/faulty/Silk.eprj3 --output results/host-snapshot.json
python3 skills/eda-board-review/scripts/review.py results/host-snapshot.json evidence/codex/constraints.json --output results/host-report.json
```

预期第二条 Python 命令返回 1，报告共 3 项通过、1 项确定不符。用 `compare.py` 对比三个案例的故障与修正版，可分别复核 [两个针脚恢复](pins/delta.json)、[排线入口恢复](orientation/delta.json) 和 [丝印恢复](silk/delta.json)。
