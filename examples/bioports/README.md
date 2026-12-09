# 多通道生物电采集板的导联与空贴钢网

本例独立绘制一张单页教学板，用六个两针排针模拟四个采集通道、参考和驱动导联。R1–R13 模拟一个空贴变体，R14、R15 分别是顶面和底面的正常贴装对照。位号、板形、布局和几何均为此例新建。三版共用同一份接口表、空贴规则、BOM 和 CPL。

| 版本 | 六个接口 1 脚 | 空贴位号顶层 / 底层开口 | 应装对照 |
|---|---|---|---|
| correct | CH1、CH2、CH3、CH4、REF、DRL | 0 / 0 | R14 顶层 2 个，R15 底层 2 个 |
| faulty | CH1、CH2、CH4、CH3、REF、DRL，图与板同时交换 | 26 / 0，逐位号各 2 个 | 同上 |
| fixed | 六口恢复与接口表一致 | 0 / 0 | 同上 |

在仓库根目录运行 `python3 verify_examples.py --case bioports`。若要单独核对制造文件，可运行以下命令。当前故障版会返回 1；将两个输入文件的目录改为 fixed 后返回 0。

```sh
mkdir -p results
case_dir=examples/bioports
python3 skills/eda-board-review/scripts/stencil.py --rules "$case_dir/stencil.json" \
  --bom "$case_dir/manufacturing/bom.csv" --cpl "$case_dir/manufacturing/cpl.csv" \
  --top "$case_dir/manufacturing/faulty/top.gtp" --bottom "$case_dir/manufacturing/faulty/bottom.gbp" \
  --output results/bioports-stencil.json
```

程序要求顶底面各有应装对照，按位号读取 X2 暗色 D03 闪绘。缺少位号、反相、使用区域或线绘时会报告证据不足。第四例的 X2 文件由对应的 KiCad 教学板导出；每版另外在嘉立创专业版从自身 .eprj3 导出双面锡膏，核对每个矩形的中心、宽、高和重数。[双导出器几何对照](../../evidence/bioports/stencil-export-equivalence.json)

六个接口使用 KiCad 的 Connector_Generic:Conn_01x02 符号和 PinHeader_1x02_P2.54mm_Vertical 封装。电阻使用 Device:R 及基于 R_0603_1608Metric 改绘的矩形焊盘，按各版本设置锡膏。A4 图框和 KiCad 库的来源及许可见[共享说明](../README.md)。
