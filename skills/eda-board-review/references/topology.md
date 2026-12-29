# 模拟支路、去耦与数字走线拓扑

用同一版快照分别执行 `electrical.py`、`inventory.py` 和 `topology.py`。前两者负责工作点、电平、常规走线和焊盘筛查。拓扑脚本只核对工程师明确指定的路径、角色和容差。不得从待审走线反推限值。复验要重提快照，保留原阈值和独立依据。

## 从公开工程复现

在仓库根目录执行。安装版可将 `S` 换成已核实的 Skill 脚本目录。报告含原始约束、位号和位置，只保存在本机。

```sh
mkdir -p results
S=skills/eda-board-review/scripts
python3 "$S/extract.py" examples/pins/correct --cli "$EDA_CLI" --output results/pins-topology.json
python3 "$S/topology.py" results/pins-topology.json examples/topology/pins.json --output results/lengths.json
python3 -m unittest discover -s tests -p test_topology.py
```

公开 Pins 教学板的 SCL 和 SDA 各为 20 mm，线长差 0。这里只演示几何比较，两者没有差分匹配要求。缺少焊盘明细或圆弧记录的历史快照会返回待核。测试另外覆盖电容顺序颠倒、折线超长、跨缝、异版铜皮、回流孔过远、断线、同层交叉和输入保护。

报告逐条提供 `id`、`kind`、`status`、`expected` 和 `message`，有位置依据时带 `position_mm`。退出码 0 表示所选检查通过，1 有不符，2 输入或输出错误，3 无已知不符但仍有待核。独立查看 DRC、飞线、元件实装、制造和实物验证。

## 如何填写规则

顶层使用 `{"schema":1,"checks":[...]}`。每项 `id` 唯一，`source` 写清设计约束、工况或图纸版次。下面的数值和器件只用于讲解格式。所有针号写字符串。缺依据可以填 null，未列的检查不计入结果。

### 一阶 RC 输入

```json
{"id":"input","kind":"rc_filter","source":"教学 ADC 输入支路预算 A",
 "driver":["U2","1"],"resistor":["R1","1","2"],"capacitor":["C2","1","2"],"receiver":["U1","5"],
 "input_net":"OUT","net":"ADC","ground_net":"AG",
 "resistance_ohm":[990,1010],"capacitance_f":[9e-9,11e-9],"allowed_hz":[14000,18000]}
```

按驱动端、串联电阻输入与输出、并联电容信号与地、接收端逐脚核对。图板一致地接到其他网时判不符，图板互相矛盾时待核。按 `1/(2πRC)` 核算无负载、理想驱动模型的极点上下限。阻容区间须由同版实装清单及公差、偏压和温度条件确认。脚本不推断器件类型或是否装配。额外并联支路、信号源阻抗及 ADC 采样建立需另核。

### 电源入口、去耦与回流

```json
{"id":"vdd","kind":"decoupling","source":"教学板要求电源先经过电容焊盘",
 "net":"V","ground_net":"G","feed":["J1","1"],"ic":["U1","1","2"],
 "capacitor":["C1","1","2"],"max_supply_mm":1,"max_return_mm":1}
```

电源从 `feed` 进入。`ic` 和 `capacitor` 的针号按供电、地排列。只在明确要求先经过电容的串接布线中使用。脚本沿中心线检查供电顺序，并量取电容到芯片的供电和地回线长度。已有供电失败时，地铜路径待核仍保留在 `unverified`。

### 差分对或显式匹配的两条线

```json
{"id":"data","kind":"matched_pair","source":"教学线长预算","positive":"P","negative":"N","max_skew_mm":0.1}
```

每个网络都需要图板确认的两个端子。逐根累计实际直线长度，比较绝对差。它和去耦检查都要求每个被测网络是同层无分支的连续直线段链。焊盘中心仅在 0.003 mm 内有唯一对应节点时才对齐，线端之间不做容差拼接。过孔、圆弧、铺铜、断段、自交、复杂分支或重复焊盘待核。结果不包括封装延迟、差分阻抗或耦合间距。

### 参考地跨缝

```json
{"id":"plane","kind":"reference_plane","source":"教学叠层，顶层直线不得压参考层空区",
 "net":"P","ground_net":"G","signal_layer":1,"plane_layer":15,
 "plane":{"source":"教学同版实铺铜窗口","design_sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
 "layer_id":15,"net":"G","bounds_mm":[-1,0,6,6],"voids_mm":[[2,3.5,3,4]]}}
```

从独立核对的实铺铜或光绘资料取得矩形窗口和其中**全部**矩形开槽。统一到快照顶视图坐标，单位 mm，按左下、右上排列。没有开槽且已确认窗口全覆盖时写空数组。使用快照 `capture.design_sha256` 绑定实际核对的版本，并核实资料确实来自这版工程。仅有铺铜边框、未知内层极性、复杂形状或旧资料时，将 `plane` 留空为 null。不能凭摘要替代资料核验。

按原生铜层顺序确认两层相邻，检测指定信号层的每条直线中心线和已知空区是否相交，接触边界也会提示。线段超出已核窗口时不能判通过。只覆盖选定层的直线，另查线宽、圆弧、换层、反焊盘和实铺铜连通性。

### 换层附近的地孔

```json
{"id":"return","kind":"return_vias","net":"CLK","ground_net":"GND","max_distance_mm":1,"source":"教学二维距离筛查"}
```

按每个目标信号过孔到最近指定地网过孔的平面中心距筛查，列出超限坐标和最远距离。先核实该地网确实是参考地。孔的跨层范围、平面连通、接地焊盘和其他实际回流路径需要另查。仅有二维超限不足以认定板级故障，切勿据此自动打孔。
