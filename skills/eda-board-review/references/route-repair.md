# 在副本绕障、拉直走线和规划布局

## 使用范围

仅在明确允许改板时执行走线命令。先确认所选网络不涉及等长、差分、阻抗、禁布或特殊回流要求，确认当前检查范围和忽略项。先在原理图、PCB 和装配约束中核实可移动对象。原板始终只读。

仅支持原生提取器可读的单板、单页、单 PCB 文件夹式工程，双层、无铺铜、共享默认规则。目标网络须只有两个焊盘、无分支、无过孔、无弧线、同层同宽。目标直线必须可写、未分组、无历史重写，PCB 文档位于文件末尾。原理图检查和飞线须为零，图板针网相同。无法确认条件时转人工布线。

## 自动绕行

在仓库根目录执行以下公开示范。安装版可直接对目标工程运行第二条命令。先设置 `EDA_CLI`，并将 `WORK` 设为工程外的新工作目录。

```sh
python3 examples/routing-wave/make_case.py blocked-straight "$WORK/blocked"
python3 skills/eda-board-review/scripts/route_repair.py "$WORK/blocked" --net SDA --output-dir "$WORK/rerouted" --cli "$EDA_CLI"
```

首轮要求全部 PCB 告警都指向这一根水平或垂直直线及同层异网直线，类型为 Safe Spacing。程序取所有冲突线段的外包范围，按两边半线宽、实际共享线距和 0.05 mm 搜索余量计算两侧偏移。选较短的 45° 路径，候选每段至少 0.5 mm。这两项是局部搜索参数。候选只有一条，若遇到其他障碍则拒收，无法保证找到所有可行路径。

## 合并碎线或消除不必要的波形

先确认所选绕折无需长度匹配、延迟控制、结构避让或特定走向。仅在基线原生 DRC 和飞线全为零，端点可水平、垂直或 45° 直连时使用。

```sh
python3 examples/routing-wave/make_case.py repeated "$WORK/repeated"
python3 skills/eda-board-review/scripts/route_repair.py "$WORK/repeated" --net SDA --straighten --output-dir "$WORK/straightened" --cli "$EDA_CLI"
```

## 检验新增违规必须拒收

在同一条原有 SDA 走线的另一侧放一段 GND。原线与 GND 间距足够，自动绕行避开 SCL 后会靠近 GND。在 4.1.126 实测，三条旧违规全部消失，另有三条新违规，重新打开后仍有三条。因此本例预期命令返回 1，报告的 `repair.accepted` 为假且没有任何 `project/` 交付副本。输入保持原样。

```sh
python3 examples/routing-wave/make_case.py opposing-track "$WORK/opposing"
python3 skills/eda-board-review/scripts/route_repair.py "$WORK/opposing" --net SDA --output-dir "$WORK/rejected" --cli "$EDA_CLI"
```

## 验收与拒收

两种模式都要求输出目录尚不存在且位于源工程外。只复制唯一的 `.eprj3`、`.esch2`、`.epcb2` 和可选的同页 `.ecfg`、`.evar`，不携带同目录其他文件。在临时副本的 PCB 文件末尾追加授权网络的 LINE 记录。官方 CLI 对照修改前后格式诊断。对既有 CANVAS、PART、PREFERENCE、PRIMITIVE 的缺字段或类型不匹配，保留相同诊断并记录 `unchanged_legacy_format_errors` 数量。任何走线格式错误或其他未确认错误阻止交付。旧版公开样板在专业版 4.1.126 上有 14 个既有诊断。原生 DRC 通过时仍须保留此说明。

保存后从两次新会话提取快照。核对授权线段、其余走线、线宽、图层、元件、针网、丝印、设计规则、飞线、完整 DRC 与工程摘要。仅在判定通过时保留 `project/`。有残留、恶化、新告警、缺证据或读回不符时丢弃整份临时候选，原板不变。运行失败请用新目录重试。已完成检查时有 `before.json`、`after.json`、`reopened.json` 和 `report.json`，均含工程明细，仅供本机复核。异常中止可能没有报告。

检查 `report.json` 的 `repair.accepted`、`delta.pcb` 和 `reopened`。退出码 0 只说明限定的原生复验通过。还需检查实际回流、线长、工艺、装配和 PCB、SMT DFM，私有工程的输出不得直接提交至公开仓库。

## 元件或丝印自动选位

使用 `layout_plan.py` 在已确认的矩形安全窗口中搜索单个对象锚点。按到目标点的直线距离排序，相同距离优先少移动。保持原朝向、装配面与其他对象不动。所有对象保守投影到同一顶视平面。若原位置满足条件，也保留为选项。没有可行位置时返回 `proposal_mm: null`。仅出候选，固定返回 `needs_review` 和退出码 3。输入或输出错误返回 1。

```sh
python3 skills/eda-board-review/scripts/layout_plan.py "$WORK/rerouted/before.json" "$WORK/layout.json" --output "$WORK/plan.json"
```

以下是公开 Pins 练习用的假设窗口与包络，保存为 `layout.json`。实际使用须核对器件庭院、丝印墨迹、锁定状态、禁布区、开窗和装配图。坐标单位为毫米，所有矩形按左、下、右、上排列。对象编号采用 `part/位号` 或 `silk/快照从零开始的序号/文字`。清单需覆盖快照全部器件和文字。所有焊盘中心须落在所属器件外包框内。额外障碍包括机械孔、装配干涉区和未提取的油墨，均由工程师在 `keepouts_mm` 中补全。目标点取自指定的布局意图，例如去耦电容靠近芯片供电脚。移动器件后还要规划相关标签、重新布线并独立重跑各项检查。

```json
{
  "move": "silk/0/J1",
  "unlocked": true,
  "envelopes_mm": {
    "part/J1": [8.5, -27.2, 11.5, -16.5],
    "part/J2": [28.5, -27.2, 31.5, -16.5],
    "silk/0/J1": [6.8, -17.9, 8.6, -16.3],
    "silk/1/J2": [26.8, -17.9, 28.6, -16.3]
  },
  "window_mm": [5, -21, 15, -10],
  "target_mm": [9, -16],
  "keepouts_mm": [[5, -20, 6, -17]],
  "step_mm": 0.25,
  "clearance_mm": 0.2
}
```
