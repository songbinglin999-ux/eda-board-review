# 多板接插件与线束验收

先为每块板独立运行 `extract.py`，记录板号、工程版本和快照来源。再用独立的接口表、压接表或实测导通表填写线束约束。不要从正在检查的 PCB 抄出期望值。每块板的原生 DRC、飞线、重开结果和制造检查仍按 [整板验收](drc-closure.md) 单列。

## 编制线束表

- 顶层使用 `schema: 1`，`source` 记录线号、接线和角色的依据。板号区分实物位置，两块相同模块也要用不同板号。
- `boards` 按板号列出 `components` 和 `roles`。每个接口用 `pins` 声明针号与本板网络。用 [装配面和针位](connector-mounting.md) 的 `mounting`、`pin_layout` 核对本体、观察面及所有接线针位。侧插座可另写 `orientation`。缺针位、缺装配要求及未列用途的 PCB 针脚均待核。
- `roles` 把本板网络对应到唯一的跨板信号标识。例如主板的 `CLK` 与子板的 `SCK/SCL` 均可按接线表标为 `SCL`。电源要区分电压域，串口要区分发送方向，不能统一写成“电源”或“串口”。未知角色填 null。工具检查角色相等，无法判断驱动能力、电压兼容性或方向定义本身是否正确。
- `wires` 以线号为键，每根线给出两个端点，例如 `"W2": [["H","J1","2"], ["Q","J1","3"]]`。端点顺序为板号、位号、板端针号，均为字符串。先依据插合面和锁扣将压接位置换成针号，不能直接把两张图的相同列连起来。未知端点填 null。每针只允许连接一根线，分线压接、备用脚和屏蔽线单独核对。重复占针、端点无定义、对应角色冲突均会定位到针或线。缺线序记录返回待核。

## 可选的 I²C 组合核算

仅支持同电压域、无多路选择器的一条直连总线。板级 `i2c` 填 `addresses`、`SDA` 和 `SCL` 三个数组，分别是装配后应答的 7 位地址整数，以及两条线上实际启用的标称上拉阻值（Ω）。空数组表示确认没有，未知数据用 null。地址和阻值来自独立的配置及装配资料，工具不会自动从板上推导。

顶层 `i2c` 填预算依据 `source`、允许的并联阻值下限 `min_ohm`、上限 `max_ohm` 和按名称分组的 `assemblies`，例如 `{"AB":["A","B"],"AC":["A","C"],"ABC":["A","B","C"]}`。每组只保留参装板之间的连线，分别验证 SDA、SCL 和 GND 是否能追通，每板每个角色限一个本地网络。不能借用已移除板的连通关系。按组检查重复应答地址及两路并联阻值。没有上拉的已知组合判失败。装配或线序未通过时暂停总线核算。另验公差、上升时间、灌电流、实测波形和所有工作模式。

## 复现

在仓库根目录运行。安装后的 Skill 可改用本机脚本目录，并把示例替换成自己的线束表和各板快照。

```sh
mkdir -p results
SCRIPT=skills/eda-board-review/scripts/harness.py
FIX=evidence/orientation/mounting
python3 "$SCRIPT" examples/harness/pair.json --board A "$FIX/top.json" --board B "$FIX/top.json" --output results/pair.json
python3 "$SCRIPT" examples/harness/pair.json --board A "$FIX/top.json" --board B "$FIX/back.json" --output results/flipped.json
python3 "$SCRIPT" examples/harness/qwiic.json --board H evidence/pins/correct/snapshot.json --board Q evidence/external/sparkfun-sen15440/snapshot.json --output results/qwiic.json
python3 -m unittest discover -s tests -p test_harness.py
```

1. 两块同型号教学模块共用顶装快照。B 的图纸从底面看，本体仍在顶面。25 项通过。两颗 4700 Ω 并联为 2350 Ω，这组上拉、地址及外接器件都是教学假设。
2. B 换成翻面快照，六针网络和坐标均不变。仅 `board/B/mounting/J2` 失败，总线核算待核。
3. 使用公开 SparkFun SEN-15440 接口快照和教学主板假设一条转接线。两板 8 个针网及三根地线、信号线通过，主板 VDD 的电压域和两端装配图等资料不足。应返回待核，不代表实物已经连接。
4. 测试还包含两根线对调、重复接线、同一信号异名和三块板同时接入时的地址冲突及上拉超限。

退出码 0 仅表示所列线束及可选预算检查通过，1 表示发现不符，2 表示输入或输出错误，3 表示缺少依据。按 `board` 区分各板坐标系，`wire/` 项的 `ends` 列出两端网络和角色。针位缺少唯一焊盘坐标时，定位点取自器件原点。
