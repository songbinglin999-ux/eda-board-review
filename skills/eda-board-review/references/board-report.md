# 离线定位和跨工具取证

本地 HTML 内嵌坐标、位号、网络和问题明细，JSON 含同一轮检查证据。两个文件都按原板的保密级别保存。无需启动服务器，不上传工程。以下命令均在仓库根目录运行，安装后可令 `S="$SKILL_DIR/scripts"`。每次使用全新的输出目录。

## 从嘉立创快照定位

```sh
S=skills/eda-board-review/scripts
python3 "$S/board_report.py" evidence/pins/faulty/snapshot.json --constraints examples/pins/constraints.json --output-dir results/pins-view
```

故障教学板应退出 1。打开 `results/pins-view/index.html`，搜索 J1，点击第 2、3 针看期望和实测。旧快照可能缺原生完成状态或焊盘中心，保留待核并回退到器件锚点。重新执行 `extract.py` 获取当前证据。走线绘制限具名直线，圆点是焊盘或过孔中心。底层为顶视坐标。切换铜层仅过滤走线。点选无位置项或另一块板的结果时不在本板猜坐标。

完成[自动绕行](route-repair.md)后，可将三轮快照一起交给同一入口。

```sh
python3 "$S/board_report.py" "$WORK/rerouted/after.json" --baseline "$WORK/rerouted/before.json" --reopened "$WORK/rerouted/reopened.json" --net SDA --net SCL --short-mm 0.5 --output-dir "$WORK/routed-view"
```

- `--net` 可重复。只有项目确认全部具名网络均按普通 45° 风格检查时才用 `--all-nets`。角度超限属于选定风格差异。极短段计算考虑坐标误差，证据不足的方向待判。波形候选仍需核对调长目标和避障。短段按指定长度列为待复核，不能据此直接拉直。
- [拓扑](topology.md)用 `--topology 规则.json`。同一快照解析电路约束，独立核对实铺铜来源和摘要。缺失的参考面证据不可由板图底色代替。
- [多板](harness.md)用 `--harness 接线.json --board-id A --other B 另一块快照.json`。更多板重复 `--other`。切换观察板时调换当前快照、板号和其他板号。所有工程分别复核原生状态。
- 退出 0 表示本轮已选检查通过，1 表示存在不符，2 表示输入或生成错误，3 表示待核。每个未执行域单列。新旧原生计数与变化看 `report.json` 的 `drc`，制造数据按 [DFM 联合验收](dfm-closure.md)另跑。

## 读取 KiCad 10 和 EAGLE XML

使用能导入 `pcbnew` 的 KiCad 10 Python 解释器设置 `KICAD_PY`。用同版本的 `kicad-cli`，在独立副本导出原理图。验证过的版本为 10.0.7。先核对板号、文件版本和装配变体，再使用同一份同版网表。输出目录在工程外，适配器拒绝覆盖文件。

```sh
mkdir -p "$WORK"
kicad-cli sch export netlist --format kicadxml -o "$WORK/nets.xml" "$SCH"
kicad-cli pcb drc --refill-zones --schematic-parity --severity-all --format json -o "$WORK/drc.json" "$PCB"
"$KICAD_PY" "$S/kicad_snapshot.py" "$PCB" --netlist "$WORK/nets.xml" --output "$WORK/board.json"
python3 "$S/board_report.py" "$WORK/board.json" --net SDA --output-dir "$WORK/view"
```

EAGLE XML 的 `.brd` 仅用最后两条命令，去掉 `--netlist`。不保存原工程。使用顶视毫米坐标，KiCad Y 轴取反，保留 KiCad 铜层编号和网络名。不同编辑器可能以不同方式表示反相网络。EAGLE 导入按每轴 1 nm 误差保守估计，临界方向和转角回查 XML。孔与焊盘投影在初筛后调用 KiCad 的实铜外形与过孔钻孔二维碰撞检测，仍需另核间隙、钻孔跨层、钢网与阻焊。

适配器未将 KiCad 检查结果转换成嘉立创完成标志。报告中的原生栏保留待核。单独查看同版本的 `drc.json`，分别记录 violations、unconnected_items、schematic_parity、ignored_checks 和 included_severities。EAGLE 导入、几何复核和原生 DRC 分开陈述。
