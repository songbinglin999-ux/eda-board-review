# 自动绕行、合并走线与拒收复测

2026-12-29，嘉立创 EDA 专业版 4.1.126。全部来自仓库自建 Pins 教学板。每组实跑三次原生提取，修改后两次读取使用独立会话。每次均核对规则、图板针网和目标网络以外的走线。原始工程摘要保持不变。

| 输入场景 | SDA 段数 | PCB DRC 修前 → 修后 → 重开 | 结果 |
|---|---:|---:|---|
| [三处间距共用同一段线](bypass.json) | 1 → 5 | 3 → 0 → 0 | 偏移 0.50 mm，交付副本 |
| [已确认不需调长的重复绕折](straighten.json) | 13 → 1 | 0 → 0 → 0 | 合并为直线，交付副本 |
| [另一侧还有障碍](reject.json) | 1 → 5 | 3 → 3 → 3 | 原三条消失，新增三条，丢弃候选，不交付副本 |

原理图 DRC 和飞线三组全程为 0。旧版教学板原有 14 条格式诊断保持不变，详见每份记录的 `repair.unchanged_legacy_format_errors`。本次原生结果不覆盖在线制造检查。每轮生成的新图元编号不同，复测时核对违规关系、坐标及版本内一致性。

[下载离线定位示例](https://raw.githubusercontent.com/songbinglin999-ux/eda-board-review/main/evidence/auto-repair/demo.html) 后在浏览器打开，点击三条 Safe Spacing 检查位置与共享的 SDA。示例只有公开板的绘图数据和审查明细。

[命令、适用边界和布局规划](../../skills/eda-board-review/references/route-repair.md) · [交互报告](../../skills/eda-board-review/references/board-report.md)

同轮运行 `python3 verify_examples.py --cli "$EDA_CLI" --output-dir "$WORK/native"`，重新打开[四组共 12 个教学工程](../README.md)。原理图、PCB 和飞线计数全为零，19 项预设问题全部命中，修正版残留为零。钢网由配套制造文件复核，13 个位号上的 26 个多余开口全部检出，修正版为 0。发布日期和旧归档的时间分开保留。

另有[模拟反例](../../tests/test_drc_closure.py)，告警 3 → 1，保留对象的间距缺口 0.10 → 0.30（原生字段单位）。这是比较逻辑测试。上表第三行才是原生拒收实验。
