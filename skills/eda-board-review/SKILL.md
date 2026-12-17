---
name: eda-board-review
description: 嘉立创 EDA 专业版 .eprj3 工程的布局前工艺预检、PCB 改板与投板复核。用于整板 DRC 告警分组和重开验收，45° 走线与波形线筛查，方形与圆形焊盘正负极、通孔插件与连接器正反装、镜像针序、插口方向、用途丝印、芯片 1 脚标记、二极管阴极方向和空贴钢网核对，以及 ADC 量程、逻辑电平和模拟前端检查。
---

# 测控板接口复核

先从工作区和用户要求确认工程、版本及检查范围。原生提取支持单板、单原理图页、单 PCB 的文件夹式工程。对多个版本独立提取，使用同一份已确认约束。缺资料时先完成不依赖它的检查，只追问影响结论的缺项。用户要求检查时只读取证。要求改板时先保留基线，在副本上修改并复验，区分实际改动和建议。

**用户说“清零”时先拆开结果。** 分列原理图 DRC、PCB DRC、飞线，另列接口和工艺不符、走线风格、待核项。原生零计数不能证明接线正确。绕折候选和六项人工清单不设统一清零目标。已有两版时，说明哪一项改善、哪一项反弹、还有哪些资料不足。

## 摆件前准备嘉立创 DRC

确认层数、各层成品铜厚、通孔类型及分板方式。预检支持普通刚性 FR-4、机械通孔、双面或四层、所核铜层均为 1 oz 或均为 2 oz。铣边选 `routed`，V 割选 `vcut`，混合边选 `mixed`。用混合铜厚、特殊工艺或缺少订单参数时，保留待确认项。布局前核对板边和连接器禁布区，布线前核对普通网络和已有专用网络。[工艺值与编辑器设置](references/jlc-process.md)

先用 `preflight.py` 生成工艺目标。已有工程再提取快照，比对当前默认规则与网络分配。下例假定订单选择双面 2 oz 和铣边，`PROJECT` 为工程索引或目录，`SKILL_DIR` 为本 Skill 所在目录，`EDA_CLI` 为本机桌面 CLI 的可执行文件。

```sh
mkdir -p results
python3 "$SKILL_DIR/scripts/preflight.py" --process fr4-2l-2oz --edge routed --output results/plan.json
python3 "$SKILL_DIR/scripts/extract.py" "$PROJECT" --cli "$EDA_CLI" --output results/before.json
python3 "$SKILL_DIR/scripts/preflight.py" --process fr4-2l-2oz --edge routed --snapshot results/before.json --output results/before-process.json
```

只有目标时，报告状态为 `plan`。带快照时，`fail` 会列出偏低的工程规则或现有 PCB 错误，`needs_review` 会指出需要确认的范围，例如网络、区域的专用规则和板内 V 割线。线距或线宽阈值偏低表示该设置允许以后画出过密或过细的线，是否已有违规几何要用对应规则再做原生 DRC。

在原工程之外指定尚不存在的 `NEW_DIR`。工具在副本里提高偏低的两项共享默认设置，即最小线宽、线到线最小间距，用 CLI 重开并核对规则和分配。实测专业版 4.1.126 在保存新设置时还会把新名称登记到当前用户共享的规则预设列表。只读预检可单独运行。保留原工程快照供 `--baseline` 验证配置来源。订单的实际叠层、各层成品铜厚要另行确认。带网络类、差分对、区域或分层专用配置的工程转编辑器复核。过孔、板边、丝印和电气约束根据实际设计单独设置。

```sh
python3 "$SKILL_DIR/scripts/prepare_drc.py" "$PROJECT" --process fr4-2l-2oz --output-project "$NEW_DIR" --cli "$EDA_CLI"
python3 "$SKILL_DIR/scripts/extract.py" "$NEW_DIR" --cli "$EDA_CLI" --output results/after.json
python3 "$SKILL_DIR/scripts/preflight.py" --process fr4-2l-2oz --edge routed --baseline results/before.json --snapshot results/after.json --output results/after-process.json
```

打开副本，在 **设计 → 设计规则** 核对生效的默认值、网络类和区域覆盖。打开 **设计 → 实时 DRC**，布线时选择阻挡或环绕模式。实时标记的覆盖范围有限，重铺铜后执行 **设计 → 检查 DRC**。发布前还要检查最终板框、丝印和钢网输出。[专业版设计规则](https://prodocs.lceda.cn/cn/pcb/design-design-rule/) · [原生 DRC 说明](https://prodocs.lceda.cn/cn/pcb/design-check-drc/)

## 整板 DRC 批量修复与验收

用户要求“修干净”“清 DRC”或准备投板时，先保存整板基线。按规则、网络、层和共享图元找出可能有共同根因的一组，核对连接与几何后成批处理。每批检查全板，比较消失、残留、新增和不能可靠匹配的项。保存最终工程，用 `drc_closure.py 修后快照 --baseline 修前快照 --reopened 独立重开快照 --output 最终报告` 核对三轮结果。检查 `pin_changes`、设计规则及编辑器内的忽略项。若反复出现相同冲突，保留安全版本，列出阻塞对象、尝试过的改法和剩余取舍。[修复顺序、命令与交付口径](references/drc-closure.md)

## 把装配要求转为约束

- 记录每条要求的来源。区分工程师明确要求的值、从图纸读出的值和仍待确认的值。不可用待审 PCB 自身的实测值填充期望值。
- 每个连接器用位号标识，针号用字符串，网络名保留大小写。对照脚位必须来自接线定义。报告分别列出原理图网表和 PCB 焊盘的实际网络。
- 方圆焊盘按位号严格核对。初摆、换封装、翻面和投板前，从 `inventory.py` 的 `pad_polarity_candidates` 和 BOM 找出有极性的端子。用 `pins` 给出独立预期网络，用 `pad_polarity` 绑定正负极或 A/K 的针号与铜面形状。方圆互换、两端同形、接线错误分开报告。未确认哪一极用方形时保留待核，禁止从孔型、1 脚或网络名猜正负。[方圆焊盘与极性验收](references/pad-polarity.md)
- 方向采用板顶视图，右为 0°、上为 90°，逆时针为正。进线方向从器件中心指向排线插入口。分别确认封装零旋转时的插入口方向、装配面、安装要求的方向和允许误差。缺其中一项时用 null 并向用户指出具体缺项。底面方向需要额外核对实物和封装镜像。
- 插件和连接器先按 BOM 补齐 `inventory.py` 的 `connector_candidates`。逐件用 `mounting` 核对本体所在面，直插座也要查。用 `pin_layout` 按图纸观察面核对各排相对针位，另用 `pins` 核对接线，用 `orientation` 核对侧插方向。通孔贯穿两面，孔位和电气检查都通过仍可能装反。缺依据的项目保留待核，报告未覆盖位号。[正反装、针序与线端核验](references/connector-mounting.md)
- 将用途标识绑定到位号、装配面和独立可见的文字。offset_mm 是从器件原点到预期文字锚点的板面坐标偏移，radius_mm 是允许的位置偏差。两者由装配标注或工程师给出。相邻接口允许使用同文，文字只归给最近的有效锚点。轮廓字、图片、封装内部图形和遮挡情况需在可视图上复核。
- 复核丝印时，先从 `inventory.py` 的 `pin_mark_candidates` 列出芯片与二极管，再按 BOM 补齐特殊位号。用器件资料和装配图确认 1 脚符号、阴极 K 的实际针号及标注范围，逐个写入 `pin_mark`。未覆盖的位号、图形和待核项分开报数。[标记约束及出图验收](references/pin-marks.md)
- 只写本次有依据的检查项；明确要检查但缺少参数时保留缺项。出现“入口朝外”等不能落到板顶视图的措辞时，追问外壳哪条边。报告中说明暂缺依据会影响哪项结论。

例如工程师指定 J1 的 2 脚是 SDA，安装在顶面，封装零度时插口朝下，装配也要求朝下且允许 5° 误差。对应文件如下。

```json
{
  "schema": 1,
  "components": {
    "J1": {
      "pins": {"2": "SDA"},
      "orientation": {
        "footprint_entry_deg": 270, "expected_entry_deg": 270,
        "expected_side": "top", "tolerance_deg": 5
      }
    }
  }
}
```

有用途标识要求的位号可增加 `"silkscreen": [{"text":"SENSOR","side":"top","offset_mm":[0,4],"radius_mm":1}]`。示例数字只用于说明格式。

## 从工程取证

使用 Python 3.9 或更高版本。下例中 SKILL_DIR 指向本技能目录。将 EDA_CLI 设置为本机桌面 CLI 可执行文件路径，或将 lceda-pro / easyeda-pro 加入 PATH。输出目录必须位于工程目录之外。

```sh
mkdir -p results
python3 "$SKILL_DIR/scripts/extract.py" "$PROJECT" --output results/snapshot.json
python3 "$SKILL_DIR/scripts/review.py" results/snapshot.json constraints.json --output results/report.json
```

提取器复制工程，在新会话中打开副本，读取原生网表、焊盘、装配面、旋转角、可见文字及 DRC。提取报错时停止此次判断，不复用旧文件。`review.py` 返回 0 表示所列检查通过，1 表示存在确定不符，3 表示需要人工复核，2 表示输入或输出出错。它只读取两个 DRC 计数，整板验收另跑 `drc_closure.py`。`inventory.py` 的退出码 0 只表示报告生成成功。

## 根据改动选检查

| 用户改了什么或发现什么 | 从哪里取证，怎样验收 |
|---|---|
| 换模块或移动插座，邻近接口长得相同 | 从已确认的插线表列出相邻接口及各自针号。取原理图网络和 PCB 焊盘网络逐一对照；复测未修改的邻口，避免两处一起改错。 |
| 器件散、朝向别扭、插口被外壳挡住 | 先确认板顶视图、板边、装配面和入口，再量关键器件间距。将板与壳对位，按装配顺序查看螺丝刀、插头和线束运动空间。缺少壳体或线束尺寸时，保留实测 PCB 坐标并标出待确认尺寸。 |
| 普通信号走线要统一为 45°，或改线后多了直角、碎段 | 按下面的 45° 走线规则核对线段方向和接点。再看 inventory 的 by_net 中的最短段及 width_changes 的线宽变化坐标。改线后重铺铜、重跑原生 DRC 和飞线，再核对目标焊盘连通。 |
| 每个弯都是 45°，整段却呈波浪形 | 沿同一条支路检查连续多次偏离主走向又折回的位置，按下方波形线规则核对避障和等长用途。 |
| 位号遗漏、看似属于邻件、文字挤在一起 | 将用途标记与器件位号分别检查。先核对文字内容、板面和归属，再查看同面最近的两个文字锚点，在实际丝印输出上核对字框、焊盘、元件遮挡及板厂裁切。锚点距离只能用于定位。 |
| 初摆、翻面、旋转、更换封装或投板前 | 重提插件与连接器的本体面、实际针位和入口。分清板顶视、板底视、插合面与接线面，核对 1 脚、锁扣、线缆接触面与壳体开口。单针件另查定位孔和轮廓。 |
| 芯片 1 脚或二极管方向不清 | 在 `review.py` 中按装配面和实测焊盘中心核对标记。检查断线、邻件共用、贴后遮挡及注释层误用。交付前对照顶底丝印 Gerber 和阻焊开窗复验。缺失证据不全时保留待核。 |
| 装配变体有空贴件，或更改了料号 | 以同一版本的 BOM、贴片坐标和顶底锡膏文件为一组。空贴位号逐项检查，顶底面各选一个应装器件作对照。料号改动另核对阻容值、封装、面别与一脚方向，注明对应清单的版本。 |

只展开当前改动涉及的项目。对比前后报告时同时追踪未改的相邻通道、接口或正常贴装对照；在报告里区分工程文件、制造输出和实物量测三种依据。

要交付打样或贴装资料时，核对工程版本、装配变体和整板/分板，并确认 BOM、CPL、Gerber 与装配图属于该版本。先给可复查的位号或坐标，再给复测结论。

### 普通信号的 45° 走线

本项目的普通信号默认用水平、垂直和 45° 斜线布线。先确定适用网络，在嘉立创专业版的 **布线 → 布线拐角** 选择线条 45°。审已画好的板时，从工程重提快照检查实际铜线。圆弧、阻抗或等长结构，以及封装厂商规定的特殊引出，按相应设计要求单独复核。[嘉立创专业版布线角度说明](https://prodocs.lceda.cn/cn/pcb/route-routing-corner/)

- **看线段。** 水平、垂直和两种 45° 对角线都符合本规则。方向以板坐标为准，容差取 ±1°。
- **看转角。** 同网同层普通直线段在接点可以直行或改变行进方向 45°。后者对应 135° 内角。横线直接接竖线时，两段的方向各自合规，接点仍形成 90° 直角；可在满足线宽、间距等要求的前提下加一段 45° 斜线过渡。

对各适用网重复传入 `--angle-net`。在输出的 `routing_angles` 中查看网络、层、坐标和实算角度。报告按直线中心线的共享端点计算转向，分支、换层、焊盘或过孔中心、圆弧端点单独处理。偏心入焊盘和特殊扇出需查看铜形。旧快照缺少端点资料时，可核对其中的直线方向，普通转角要重提快照确认。此项使用项目约定的角度和容差，原生 DRC 结果另见工程快照。

```sh
python3 "$SKILL_DIR/scripts/inventory.py" results/snapshot.json --angle-net CLK --output results/angles.json
```

### 波形线与等长蛇形线

普通信号在没有避障、引出或长度约束的可用通道内，沿主走向布线，避免连续来回折弯。审查时保留实际障碍两侧必需的过渡，先核对板框、禁布区、邻网间距、参考层和焊盘位置，再决定哪一段可以拉直。用同一对端点比较绕折前后的实际路径，并复跑原生 DRC 和飞线。

对普通信号用 `--wave-net`，对按设计要求调长的信号用 `--length-tuned-net`，均可重复选网。在 `routing_waves` 中查看同网同层连续直线链的起止坐标、横向往返次数、走线长度和端点直线距离。两者之差是几何参考，可缩短多少要在满足间距、回流等条件的具体路线中实算。对调长网另核起止点、对照网、目标长度和容差。等长设计可在嘉立创专业版的 **布线 → 等长调节** 中查看或调整。[嘉立创等长调节说明](https://prodocs.lceda.cn/cn/pcb/route-equal-length-tuning/)

以同一支路端点之间的直线为基准，横向至少两次往返记入 `routing_waves.summary.repeated_chains`。0.02 mm 是本项目筛查细小摆动的阈值。每条重复支路按 `assessment` 分流。

| 分类 | 处理 |
|---|---|
| `at_45_minimum` | 已达固定端点的八方向最短长度。可检查折角是否过多，避免为了降低计数换层或加过孔。 |
| `review_detour` | 有理论长度差。优先检查敏感网和差值大的支路，先核对同层两种直达方案（先斜后直、先直后斜）与实物铜形的间距，记录阻挡对象。两种都被挡时还不能断言没有其他路径。 |
| `review_direction` | 有非严格八方向段，即使在 ±1° 容差内也不套用严格最短值，另看角度报告。 |
| `declared_length_tuning` | 保留实际路径，核对调长目的、目标及容差。 |

严格八方向的无障碍最短长度为 `max(|Δx|, |Δy|) + (√2 − 1) × min(|Δx|, |Δy|)`。报告中的 `excess_45_mm` 是实长与此值的差，按快照精度保留六位小数。`unverified_nets` 按网络统计，和支路数分开报告。换层、分支或特殊接点处分开取证。旧快照缺少接点资料时重提快照。对圆弧和弯曲长走廊，打开 PCB 查看实际走线。

```sh
python3 "$SKILL_DIR/scripts/inventory.py" results/snapshot.json --wave-net CLK --output results/waves.json
```

## 核对模拟和数字接口

换传感器、ADC 量程、逻辑器件或供电时，在原理图阶段核对两端的电气规格。已有 PCB 时，用同一份原生快照确认图和板上发送端、接收端都接在指定网络。约束来自与当前料号和工况相符的手册或确认过的接口规格。单端 ADC 填最坏信号包络和允许工作范围，单向推挽信号填高、低两态的保证值。板外模块用连接器的具体针脚定位，写清模块型号与接法。

```sh
python3 "$SKILL_DIR/scripts/electrical.py" results/snapshot.json electrical-rules.json --output results/electrical.json
```

量程和电平报告给出两端实际网络及上下两侧的裕量，单位为 V。缺参数时指出需要补什么。遇到未能定位的引脚、仅有典型值或未确认的工况时，保留待核。[接口规则、裕量算法和数字接口复核](references/electrical-interfaces.md)

当读数提前封顶、零点慢漂、温升后偏移，按通道核对运放工作范围、输入偏置回路和漏电误差。换通道首笔偏差、低频假信号、长线振铃或负载开关时多通道一起跳时，记录采集配置、测点与触发条件。[模拟前端的七类症状、规则输入和验收方法](references/analog-front-end.md)

## 核对空贴钢网

使用同批制造资料：CSV 的 Designator、Layer 列分别提供位号和面别（top/bottom），BOM 同行的多个位号可用逗号分隔。将明确空贴位号写入钢网规则的 dnp 字段，将两面的应装对照及预期开口数写入 fitted。工程中可以按已确认的工艺要求设定数量。

```json
{"schema":1,"dnp":{"R1":"top"},"fitted":{"R2":{"layer":"top","openings":2},"R3":{"layer":"bottom","openings":2}}}
```

```sh
python3 "$SKILL_DIR/scripts/stencil.py" --rules stencil.json \
  --bom bom.csv --cpl cpl.csv --top top.gtp --bottom bottom.gbp --output results/stencil-report.json
```

读取带位号归属的 Gerber X2 正片 D03 闪绘，逐位号列出实际装配清单与两面的闪绘数。检查 `layer_issues`。两面均声明的工程标识、版本或坐标标识冲突时，`pair` 给出原因。未声明或一致仍需核实文件来源。缺少有效应装对照时复核空贴结论。若问题曾在重导时复发，对最终源板默认重导和交付包各跑一次；单独修过交付钢网时明确说明重导风险。实物是否有锡、相邻图形是否物理连成一孔仍需钢网图或实物依据。

## 给出可复核结果

先给工程师会影响接线或装配的问题。每条列出位号、针号或坐标、约束来源、期望、实测和证据。把原理图和 PCB 的 DRC 条数各自列出。不要用 DRC 通过推断线束装配方向正确。

用户提供修正版时重新提取，按报告中的 id 对齐两个版本，指出已消失、残留和新增的问题。布局距离、走线绕行和碎段、差分耦合、铜岛、手焊测试空间等，需要相应的几何、工艺或机械尺寸。只列可观察对象与待确认的依据，避免把计数解释为合格。

运行 `python3 "$SKILL_DIR/scripts/compare.py" before-report.json after-report.json --output results/delta.json`。约束不变且同一项从 fail 变为 pass 才算修复；删除约束、改动目标值或新增检查会记录为约束变化。

需要覆盖六类改板问题时，执行 `python3 "$SKILL_DIR/scripts/inventory.py" results/snapshot.json --output results/inventory.json`。每项列出工程对象、要检查的具体问题、尚需的设计或工艺依据。它们作为人工复核清单单独展示，避免把六项提示加入已确认的故障计数。
