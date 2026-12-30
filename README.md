# 模块化测控板 AI 设计与接口校核助手

本工具把两次容易返工的检查接入嘉立创 EDA 专业版。布局前，读取工程的默认设计规则和网络分配，对照下单工艺找出偏低的设置。改板后，把原理图、PCB 和制造文件逐项对照工程师确认的针序、进线方向、用途丝印和空贴清单。参赛题目来自日化小试工作站与专用环境监测设备。

[观看自动整改实战视频](https://github.com/songbinglin999-ux/eda-board-review/releases/tag/v0.3.0) · [上一版四案例与模数电路演示](https://github.com/songbinglin999-ux/eda-board-review/releases/tag/v0.2.0) · [离线评测看板](evidence/scorecard/README.md) · [Skill 使用入口](skills/eda-board-review/SKILL.md)

## 一次修三条，也要能拒收越修越糟的版本

选中 SDA 后，助手在独立副本计算 45° 绕行。三条原生间距告警全部消失，另开会话仍为零。加入另一侧障碍后，同样的绕行又产生三条新违规，程序丢弃本批候选，原工程保持不变。[三组实测、拒收记录与交互演示](evidence/auto-repair/README.md)

| 想检查的对象 | 从这里开始 |
|---|---|
| 改版后旧料、线束和生产资料还能用吗 | [改版继承核验](skills/eda-board-review/references/revision.md)锁定上次装配选料，逐针比较两版 PCB，对照库存、交期、换面、贴片坐标与空贴钢网。可在本机运行合成回归测试。 |
| 哪一条线、哪个针脚报错 | [离线定位报告](skills/eda-board-review/references/board-report.md)支持搜索、切层、缩放、点击定位，可读嘉立创快照、KiCad 和 EAGLE XML 板级几何。 |
| 怎么改才不会引入新问题 | [限定场景自动绕行和拉直](skills/eda-board-review/references/route-repair.md)只交付通过重开的副本。布局与丝印给出避开禁布区的候选点。 |
| 电容、回流与线长 | [拓扑检查](skills/eda-board-review/references/topology.md)核对 RC、去耦次序、回流孔、参考面和匹配线。 |
| 两块板分别通过，接起来呢 | [线束和组合检查](skills/eda-board-review/references/harness.md)逐针核对信号、观察面、I²C 地址和并联上拉。 |

[两块额外开源传感器板的原图交叉验证](evidence/external/routing-check/README.md)记录了 455 段直线的比对结果，以及坐标取整如何造成 3 处误报。欢迎硬件团队在本机用自己的工程试跑，保留原板，只在[反馈表](https://github.com/songbinglin999-ux/eda-board-review/issues/new?template=feedback.yml)填写版本号、脱敏计数和独立核验结论。请勿上传工程、报告、截图或生产资料。

同一块日化工作站公开样板 `examples/pins/correct` 可以复现两项检查。

- **故意画细一段线。** 把 SDA 线宽从 0.30 mm 收窄到 0.0762 mm，再恢复。官方 CLI 每次重开工程，原生 PCB DRC 依次报 **0 → 1 → 0**，唯一错误定位到被改的线段。[原生 DRC 记录](evidence/drc-preflight/native-drc.json)
- **换用双面 2 oz 工艺。** 原板 PCB DRC 为 0，工程允许的最小线宽为 0.127 mm、线距约为 0.102 mm，两项都低于新工艺的 0.16 mm。用工具收紧这两项默认设置，重开副本后均读回 **0.16000222 mm**。[调整前报告](evidence/drc-preflight/order-2oz.json) · [副本复检报告](evidence/drc-preflight/prepared-2oz.json) · [嘉立创工艺能力表](https://www.jlc.com/portal/vtechnology.html)

![同一公开样板的原生 DRC 错误数和切换 2 oz 目标前后的设计规则](evidence/drc-preflight/trace-and-rules.png)

## 案例与验收目标

| 案例 | 工程改动 | 必须观察到的结果 |
|---|---|---|
| 日化小试工作站采集接口 | 同时交换原理图和 PCB 的两根信号 | 报出两个针号、预期信号及实际信号。正确版和修正版均通过。 |
| 专用环境监测排线座 | 保持针序，旋转连接器 90° | 根据已确认的进线方向指出位置与角度。缺少进线约束时请求确认。 |
| 接口用途丝印 | 仅移除指定接口旁的用途标识 | 定位漏标的接口，相邻接口保持通过，补回后告警消失。 |
| 多通道生物电采集板导联与空贴钢网 | 在独立教学板交换第三、第四路导联，同时给 13 个空贴电阻保留钢网开口 | 指出两个错误接口，另四口通过。逐一报出 13 个顶层空贴位号、共 26 个开口；顶、底各一枚应装电阻保持正确，修正版全部通过。 |

前三例为立项目标，第四例为追加的真实场景脱敏验证。四例均对照嘉立创原生 DRC，并记录正确对象误报和修正后残留告警。

**通孔排针装反也可能通过原生 DRC。** 用嘉立创 EDA 专业版 4.1.126 在第二例的副本中，将 J2 从[顶面 90°](evidence/orientation/mounting/top.json)改为[底面 270°](evidence/orientation/mounting/back.json)。六个孔的坐标与针网全部相同，两版原理图 DRC、PCB DRC 和飞线均为 0。按[教学板顶面装配要求](evidence/orientation/mounting/constraints.json)，新版 Skill 仅对翻面版报出 `mounting/J2`。两份快照只保留 J2 及全板计数。用 `python3 -m unittest discover -s tests -p test_mounting.py` 可离线复验。[插件、双排针和排线座检查方法](skills/eda-board-review/references/connector-mounting.md)

**实测。** 十二份公开工程的原理图 DRC、PCB DRC 和飞线均为 0。四个案例共检出 19/19 项预设问题，误报、漏报及修正后残留均为 0。计数按检查项：两针互换计两个针脚，空贴钢网按位号计数，每个电阻的两个开口合计一项。另验证了缺少进线要求时提示确认，以及 Codex 从自然语言定位漏印的接口。[实测记录](evidence/README.md)

<img src="evidence/silk-faulty-top.png" alt="嘉立创原生顶层装配图，J1 上方缺少 SENSOR，右侧 J2 上方仍保留 SENSOR" width="440">

上图为嘉立创实际导出的故障板顶层装配图。两只连接器均保留位号，漏掉的是左侧 J1 的用途说明。

## 第三方真实工程验证

我们锁定 SparkFun 已公开销售的 SEN-15440 环境传感器板，原样检查，未植入故障。参赛工具按独立的 Qwiic 板端定义核对两个接口，8 个针脚全部吻合。另用 KiCad 从原始 PCB 沿铜线追到传感器，核实商品页所述 5 V 主机兼容性的接线条件。人工对照还确认上游 README 列出的生产拼板目录缺失。本次检查范围内未确认板级缺陷，原生原理图和 PCB DRC 两项仍为待核。[完整证据与复现命令](evidence/external/sparkfun-sen15440/README.md)

## 同一版本的多模型验证

将四个案例的工程师装配要求分别交给 OpenAI Codex 和本地运行的阿里千问，保留原始答复，再在同一批 12 份嘉立创原生快照和制造文件上验收。固定模型逐案测试中，OpenAI 的 `gpt-6.1-sol` 通过 4/4 个案例，15/15 份报告和退出码符合基线。阿里 Qwen3.5-9B 通过 3/4 个案例，12/15 份报告和退出码符合基线。它正确处理了倒序针表、排线方向、导联和 13 个空贴位号，但漏写了丝印的 1 mm 容差，丝印三版均为待核。[双厂商逐例实测](evidence/model-parity/README.md)

## 模拟量程与数字电平

换传感器或改供电时，针脚仍可能接在正确的网络上。工具沿原理图和 PCB 核对两端针脚，再用独立提供的器件规格计算裕量。下面使用同一块公开直通板，分别改变 **板外** ADC 和数字接收器的供电条件。板上没有安装这两颗芯片，数值来自器件手册和教学接口要求。

| 接口 | 原工况 | 改供电后 |
|---|---|---|
| SENSE，J1.6 → J2.6 | 传感器最高输出 3.25 V，ADS1115 供电 3.3 V，单端输入上侧余 0.05 V | ADC 供电降至 3.0 V，输入超出推荐工作上限 0.25 V |
| DATA，J1.4 → J2.4 | 推挽接收端供电 3.3 V，高、低电平均余 0.40 V | 接收端改用 5 V，高电平要求 3.5 V，发送端仅保证 2.4 V，高电平裕量为 −1.10 V，低电平仍余 1.10 V |

在仓库根目录使用原生 CLI 快照复现。将 `nominal.json` 换成 `out-of-spec.json` 或 `missing.json`，可分别观察越限和资料不足。原生快照也可通过 `extract.py` 从 `examples/orientation/correct/Orientation.eprj3` 重新提取。

```sh
mkdir -p results
python3 skills/eda-board-review/scripts/electrical.py evidence/orientation/correct/snapshot.json examples/electrical/nominal.json --output results/electrical.json
```

三组输入各含一条模拟和一条数字检查。[正常报告](evidence/electrical/nominal.json) · [越限报告](evidence/electrical/out-of-spec.json) · [资料不足报告](evidence/electrical/missing.json) · [判断依据与复核范围](skills/eda-board-review/references/electrical-interfaces.md)

### 模拟前端的七类常见问题

以同一块公开 Bioports 教学板作为板外工装测试点，检查运放共模与带载输出摆幅、高阻输入漏电误差，以及指定偏置支路的直流连通。工装给出的运放和漏电参数均为教学设计边界。原生快照用于核对引脚与网络，同一装配变体的 BOM、CPL 和钢网报告用于核对元件是否应装。

| 公开案例 | 可复现的结果 |
|---|---|
| 运放增益为 2，负载从 10 kΩ 改为 1 kΩ | 所需输出上限 3.00 V，带载输出上侧裕量从 +0.15 V 变为 −0.20 V。报告同时给出其余三侧裕量。[数值报告](evidence/analog/out-of-spec.json) |
| 1 MΩ 输入节点，25 °C 与 85 °C 两组漏电上界 | 同一 5 mV 预算下，输入误差上界从 3 mV 增至 10 mV。热端只给典型值时，结果为待核。[正常报告](evidence/analog/nominal.json) · [资料不足](evidence/analog/missing.json) |
| 工装指定连接器 1 脚为输入、2 脚为偏置参考 | J6 的 R14、R15 两枚应装，同版资料支持这条串联支路。J5 的 R12、R13 按该装配变体空贴，指定支路在这两处断开。缺装配证据时为待核。[J6 支路](evidence/analog/bias-fitted.json) · [J5 支路](evidence/analog/bias-open.json) · [缺装配证据](evidence/analog/bias-missing.json) |

在仓库根目录可用以下命令复现。换道首笔偏差、滤波与混叠、长线振铃、泵阀切换导致多通道跳变四项，在 Skill 中按症状列出测点、复测条件和验收依据。[七类问题的审查方法](skills/eda-board-review/references/analog-front-end.md)

```sh
mkdir -p results
CHECK=skills/eda-board-review/scripts/electrical.py
SNAPSHOT=evidence/bioports/correct/snapshot.json
python3 "$CHECK" "$SNAPSHOT" examples/analog/nominal.json --output results/analog.json
python3 "$CHECK" "$SNAPSHOT" examples/analog/bias-fitted.json \
  --assembly-report evidence/bioports/correct/stencil-report.json --output results/bias.json
```

## 使用方式

**跨会话复核。** 使用 [Skill 入口](skills/eda-board-review/SKILL.md) 前，先按[版本核对说明](skills/eda-board-review/references/version-check.md)检查项目脚本实际调用的目录。新版可以分开比较 [PCB 与 SMT 告警](skills/eda-board-review/references/dfm-closure.md)，量出[扩铜后实际露铜和有效锡膏面积](skills/eda-board-review/references/land-coverage.md)，追踪[散热盘内外的孔位变化](skills/eda-board-review/references/thermal-review.md)。仅有原生 DRC 零计数不足以判断可以贴装。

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

**复现布局前的工艺检查。** 在仓库根目录运行以下命令。工艺示例假定双面 FR-4、两面成品铜厚均为 2 oz、普通机械通孔及铣边。将 `EDA_CLI` 设为本机嘉立创专业版 CLI 路径。最后一条命令预期返回 1，报告里能看到需要收紧的线宽、线距两项。

```sh
mkdir -p results
SCRIPTS=skills/eda-board-review/scripts
python3 verify_native_drc.py --cli "$EDA_CLI" --output results/native-drc.json
python3 "$SCRIPTS/preflight.py" --process fr4-2l-2oz --edge routed --output results/plan.json
PROJECT=examples/pins/correct/Pins.eprj3
python3 "$SCRIPTS/extract.py" "$PROJECT" --cli "$EDA_CLI" --output results/before.json
python3 "$SCRIPTS/preflight.py" --process fr4-2l-2oz --edge routed --snapshot results/before.json --output results/before-process.json
```

在同一终端复检修改结果。`NEW_DIR` 须为尚不存在的目录。工具在副本中提高共享默认的最小线宽及线到线间距。专业版 4.1.126 保存新设置时，还会在当前用户的预设列表登记一个自定义名称。保留原工程快照作基线，验证重开后配置的来源、规则数值及网络分配。

```sh
NEW_DIR=results/Pins-2oz
python3 "$SCRIPTS/prepare_drc.py" "$PROJECT" --process fr4-2l-2oz --output-project "$NEW_DIR" --cli "$EDA_CLI"
python3 "$SCRIPTS/extract.py" "$NEW_DIR" --cli "$EDA_CLI" --output results/after.json
python3 "$SCRIPTS/preflight.py" --process fr4-2l-2oz --edge routed --baseline results/before.json --snapshot results/after.json --output results/after-process.json
```

预检支持双面、四层普通 FR-4 与 1 oz、2 oz 对应组合。订单的实际叠层和各层成品铜厚要单独确认，专用网络、混合铜厚及板内 V 割线另行复核。[布局与布线时如何使用这些规则](skills/eda-board-review/SKILL.md) · [工艺范围与官方出处](skills/eda-board-review/references/jlc-process.md)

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

**复现 45° 走线检查。** 下面的命令复制公开板，移动 CLK 底层的一个拐点。在 `routing_angles` 中可看到横线和竖线的方向各自合规，而两段相接时转了 90°。把 `right-angle` 换成 `nominal` 或 `oblique`，在新的输出目录运行，可对照原始 45° 转角和非标准斜线。`inventory.py` 成功生成报告时退出码为 0，判定以报告中的状态为准。[三版 CLK 对照记录](evidence/routing-angle/clk.json)

```sh
mkdir -p results
python3 examples/routing-angle/make_case.py right-angle results/angle-board
python3 skills/eda-board-review/scripts/extract.py results/angle-board --output results/angle-snapshot.json
python3 skills/eda-board-review/scripts/inventory.py results/angle-snapshot.json --angle-net CLK --output results/angle-report.json
```

**复核波形线。** 下图来自公开工作站教学板的两个 SDA 副本。上图每个折角都符合 45°，三次绕折使走线从 20.000 mm 增至 22.485 mm。下图中相邻的 SCL 已占用直通位置，SDA 直走会触发三条原生间距告警，绕行一次后清零。对有调长要求的网络，报告保留实长，供工程师与指定端点的长度目标核对。[波形线与绕障的原生实测记录](evidence/routing-wave/sda.json)

![公开板的 SDA 三次折返，以及为避开 SCL 保留的单次绕行](evidence/routing-wave/traces.png)

运行 `python3 examples/routing-wave/make_case.py repeated results/wave-board` 可生成三次折返的副本。用上例的 `extract.py` 提取此目录，然后对同一快照运行 `inventory.py`，分别传入 `--wave-net SDA` 或 `--length-tuned-net SDA`。生成器还提供 `straight`、`blocked-straight` 和 `single-bypass` 三组对照。

**怎样读绕折数量？** `routing_waves.summary` 将重复支路分为已达八方向最短、仍需核对绕障、有非严格八方向线段和已声明调长四类。例如从 (0,0) 经 (1,0)、(2,1) 到 (3,1) mm，三段线总长 3.414214 mm。它会跨过端点连线，但保持横竖和 45° 走线时已经无法缩短。报告保留这条记录，单列为 `at_45_minimum`。其余支路的理论长度差也需结合实际间距和回流判断。

## 与现有工具的分工

**原生 DRC 清零后，贴装还有告警怎么办？** 出图前用 `inventory.py` 定位贴片焊盘和钻孔的投影重叠。复检时用 `dfm_closure.py` 分别核对嘉立创 PCB、SMT 的网页和综合报告统计，检查制造文件版本与位号覆盖，比较各轮未下降的项目。红项或黄项仍在时保留未清零结论。[取证格式、修复顺序和验收命令](skills/eda-board-review/references/dfm-closure.md)

**整板 DRC 修复。** 先保存修前快照，按违规类型、规则、层和共享图元定位同一处设计改动能处理的告警。每批修后对照旧项和新增项，保存最终工程后另开会话复查。公开 Pins 板的三条间距告警指向同一段 SDA，一次绕行后 PCB DRC 从 3 降到 0，另开会话后仍为 0，原理图和飞线全程为 0。[整板修复流程与命令](skills/eda-board-review/references/drc-closure.md) · [三轮原生报告](evidence/drc-closure/README.md)

修后通过 `--reopened` 校验两次提取是否独立、保存版本是否一致。缺少修前运行记录、修后针脚网络变化或复用同一份快照，都会要求复核。钢网检查也会提示顶底两面 Gerber X2 已声明的工程版本或坐标标识冲突。文件是否属于同一批次仍需对照导出记录。

| 工程师的问题 | 使用的依据与判断 |
|---|---|
| 线宽、间距或原生网表检查是否报错？ | 实际运行原理图和 PCB DRC，分别记录违规条数和详情。 |
| 指定信号是否按 45° 布线？ | 检查直线方向及同层接点的转向角，分别定位非 45° 倍数的斜线、直角或急折。在 `inventory.py` 上加 `--angle-net CLK` 选择 CLK 网，查看报告的 `routing_angles`。[走线规则与命令](skills/eda-board-review/SKILL.md) |
| 每个拐角都合规，普通信号线是否仍来回绕折？ | 用 `--wave-net SDA` 检查同层连续线段的横向往返、位置和长度。需要调长的网络用 `--length-tuned-net` 明确用途，再按目标长度、对照网和公差复核。[波形线与等长蛇形线](skills/eda-board-review/SKILL.md) |
| 图和板的针序一致，线束是否仍然会接错？ | 将外部接口表与原理图网络、PCB 焊盘逐针比对。报告展示三者的值。 |
| 方圆焊盘对调，电气检查能看出来吗？ | 教学板 J2 的 1 脚是方形 GND，2 脚是圆形 VDD。[原版](evidence/orientation/pad-polarity/top.json)与[仅换铜面版](evidence/orientation/pad-polarity/swap.json)的原理图 DRC、PCB DRC、飞线均为 0。按[本例约定](evidence/orientation/pad-polarity/constraints.json)复验，仅后者报形状不符，两版针网均正确。[极性验收说明](skills/eda-board-review/references/pad-polarity.md) |
| 焊盘针序正常，排线还能从外壳开口插入吗？ | 用工程师确认的封装插口方向、实际装配面及旋转角计算入口，再和线束来向对照。缺少方向要求时给出待确认项。 |
| 两个接口旁应印同样的用途文字，是否各有一处？ | 读取指定面的实际丝印文字并比较局部锚点。一个文字只归给一个最近接口，等距时要求复核。 |
| 芯片 1 脚三角、二极管阴极挡边画对了吗？ | 对照装配图和实际针号核对标记所在面、最近焊盘和距离。封装图形可识别时自动定位，阴极针号需独立确认。断线或取证不全列为待核。[标记约束、识别范围和交付复核](skills/eda-board-review/references/pin-marks.md) |
| BOM 和贴片坐标都排除了某电阻，制造文件还会给它上膏吗？ | 按位号交叉核对 BOM、CPL 和两面 X2 正片闪绘，与同面应装对照一起验收。[第四例与独立运行命令](examples/bioports/README.md) |
| 布局、布线、铺铜、丝印、极性方向和装配空间还需看什么？ | 从快照提取器件位置、实际短线段、过孔、铺铜子区、文字锚点与装配面，附所缺的结构或工艺信息。差分耦合、铜岛连通、丝印遮挡和插拔空间等保留人工复核。 |

本仓库中新写的工具代码采用 [MIT 许可证](LICENSE)。示例板使用的第三方资产按其原许可署名，清单见 [示例说明](examples/README.md)。

#嘉立创EDA AI生态热身赛
