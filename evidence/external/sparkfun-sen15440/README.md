# SparkFun SEN-15440 原始工程复核

本次由参赛团队检查 SparkFun Electronics 已销售的 BME280 环境传感器板。先按“有实物商品、公开原理图及 PCB、有明确许可”选板并锁定上游提交，再检查原件，全程未植入故障。原理图和 PCB 均为 EAGLE 格式。参赛工具按外部针序检查的 8 项全部通过，已核范围内未确认板级缺陷。复核另确认一处交付文档与仓库内容不一致，以及影响主机接线的电压和模式选择条件。[实物与商品资料](https://www.sparkfun.com/sparkfun-atmospheric-sensor-breakout-bme280-qwiic.html) · [原始工程与提交](https://github.com/sparkfun/Qwiic_Atmospheric_Sensor_Breakout_BME280/tree/14709d3629313938035690e38a8976b03e06c1bb)

## 查到了什么

**交付文档列出的拼板文件缺失。** 该提交的 README 第 13 行列出 `/Production` 和生产拼板文件。用 GitHub 提交树和本地 `git ls-tree` 分别检查，只找到 `Hardware` 下的单板原理图与 PCB，另有 README、许可证及忽略文件。按这份 README 取生产拼板会找不到文件。此项由人工核对，结论限于这个版本。[README 对应行](https://github.com/sparkfun/Qwiic_Atmospheric_Sensor_Breakout_BME280/blob/14709d3629313938035690e38a8976b03e06c1bb/README.md#L10-L13) · [固定版本文件树](https://api.github.com/repos/sparkfun/Qwiic_Atmospheric_Sensor_Breakout_BME280/git/trees/14709d3629313938035690e38a8976b03e06c1bb?recursive=1)

**5 V 主机接入时，要看 SDA、SCL 的实际高电平。** 商品页使用“5V tolerant”，同句注明上拉至 3.3 V。KiCad 沿铜线和过孔追踪，两路信号从 J1、J2 的 3、4 脚分别直达 U1 的 3、4 脚，中间没有电平转换器。U1 的 VDDIO（6 脚）接 3.3 V，板上两条信号默认各经 4.7 kΩ 上拉至 3.3 V。Bosch 数据手册表 5 给出的接口脚绝对最大值为 VDDIO + 0.3 V，在这块板上为 3.6 V。若主机自带到 5 V 的上拉或主动输出 5 V，总线可能超限。使用 5 V 供电的主机时，应确认其引脚为开漏、总线上拉电压为 3.3 V，且主机能识别该高电平。这是从设计资料核实的接线条件，此次未做带电实测。[商品说明](https://www.sparkfun.com/sparkfun-atmospheric-sensor-breakout-bme280-qwiic.html) · [SparkFun 接线指南](https://learn.sparkfun.com/tutorials/qwiic-atmospheric-sensor-bme280-hookup-guide/hardware-overview) · [Bosch 数据手册第 13 页](https://www.bosch-sensortec.com/media/boschsensortec/downloads/datasheets/bst-bme280-ds002.pdf#page=13) · [实际铜线与芯片端点](kicad-check.json)

**共用 I²C 和 SPI 时，片选脚的上电状态决定模式。** 原板将 U1.2（CSB）引到 J4.1，默认经 R1（4.7 kΩ）和 JP2 的铜桥上拉至 3.3 V。Bosch 的 I²C 专用参考图将 CSB 直接接至 VDDIO，手册也说明了接外部可编程引脚的条件。如果主机接了 J4.1，上电时须保持高电平。一旦 CSB 被拉低，芯片会进入 SPI 模式，直到下次上电复位才重新支持 I²C。此处核实了双模式板的接法及使用条件，该条件尚未做实物上电验证。[原板跳线及 R1](source-check.json) · [U1 和 J4 引脚网络](kicad-check.json) · [Bosch 接口选择 §6.1](https://www.bosch-sensortec.com/media/boschsensortec/downloads/datasheets/bst-bme280-ds002.pdf#page=32) · [I²C 参考图 17](https://www.bosch-sensortec.com/media/boschsensortec/downloads/datasheets/bst-bme280-ds002.pdf#page=39)

## 哪些检查可以复现

| 检查与依据 | 结果 |
|---|---|
| 原版参赛工具 `review.py`。用本例只读脚本从原理图的器件引脚映射和 PCB 的焊盘网络分别取数，对照另一份 Qwiic 接口定义。 | J1、J2 的板端焊盘 1–4 依次为 GND、3.3 V、SDA、SCL，8 项全部吻合。原生原理图和 PCB DRC 均未运行，报告为 8 项通过、0 项确定不符、2 项待核。[约束](constraints.json) · [输入快照](snapshot.json) · [工具输出](report.json) |
| 按原理图器件库展开物理焊盘，逐个与 PCB 网络比对。 | 17 个器件、48 个已分配网络的物理焊盘，图和板的网络差异为 0。[源文件复核](source-check.json) |
| 对照原板规则 `SparkFun-2-layer-TIGHT`，读取走线线宽与过孔钻径，并计算同层异网直线段的铜边间距。 | 120 段线宽均为 0.3048 mm，高于 0.1778 mm 下限。24 个过孔钻径均为 0.381 mm，等于下限。2,984 对线段最小净距 0.3142 mm，高于 0.1778 mm 下限。KiCad 10.0.7 独立重算了这 2,984 对线段，得到相同的最小净距。间距统计仅覆盖走线与走线。[几何统计](source-check.json) · [KiCad 最近点坐标与图层](kicad-check.json) |
| 读取跳线封装的实际铜桥、焊盘网络及上拉阻值，对照厂商给出的默认配置。 | JP3 默认桥接 2–3，SDO 经 R2 拉高，对应 I²C 地址 0x77。JP4 的两道铜桥分别接通 SDA、SCL 的 4.7 kΩ 上拉。[铜桥与电阻](source-check.json) · [厂商硬件指南](https://learn.sparkfun.com/tutorials/qwiic-atmospheric-sensor-bme280-hookup-guide/hardware-overview) |

针序基准来自 SparkFun 通用连接器库和另一款 Qwiic MultiPort 板的原理图。采用板端 CAD 编号，`SDI/SDA` 与 `SCK/SCL` 分别是该芯片两根接口线的复用名称。J3 为排针，J1、J2 的 NC1、NC2 为固定焊盘。两项原生 DRC 在快照中保留 `null`。本次未取得同版本钢网与装配文件，未评估空贴开口。[通用库的接口定义](https://github.com/sparkfun/SparkFun-Eagle-Libraries/blob/2354daeed58cd6bcfcb97f2669765dce8ef2aaf0/SparkFun-Connectors.lbr#L43152-L43159) · [独立产品 MultiPort 原理图](https://cdn.sparkfun.com/assets/7/d/6/c/3/SparkFun_Qwiic_MultiPort_Schematic.pdf)

## 在本地重跑

从参赛仓库根目录运行，需 Git 和 Python 3.9 或以上。原件 SHA-256 由读取脚本核对。输出写入临时目录。

```sh
CASE=evidence/external/sparkfun-sen15440
RUN=$(mktemp -d)
SRC="$RUN/upstream"
REV=14709d3629313938035690e38a8976b03e06c1bb
git clone --quiet https://github.com/sparkfun/Qwiic_Atmospheric_Sensor_Breakout_BME280.git "$SRC"
git -C "$SRC" checkout --quiet --detach "$REV"
git -C "$SRC" show "${REV}:README.md" | sed -n '10,13p'
git -C "$SRC" ls-tree -r --name-only "$REV"
python3 "$CASE/read_qwiic.py" "$SRC/Hardware" "$RUN/snapshot.json"
review_rc=0
python3 skills/eda-board-review/scripts/review.py "$RUN/snapshot.json" "$CASE/constraints.json" --output "$RUN/report.json" || review_rc=$?
test "$review_rc" -eq 3  # 两项原生 DRC 待核
python3 "$CASE/check_source.py" "$SRC/Hardware" > "$RUN/source-check.json"
diff "$CASE/snapshot.json" "$RUN/snapshot.json"
diff "$CASE/report.json" "$RUN/report.json"
diff "$CASE/source-check.json" "$RUN/source-check.json"
git -C "$SRC" status --porcelain
```

要用第二种读取器复核，在能 `import pcbnew` 的 KiCad 10.0.7 Python 环境里运行下列命令。脚本直接读同一份 EAGLE PCB，在内存中追踪铜线，并使用 KiCad 的线段测距。上面三个 `diff`、下面的 `diff` 及上游 Git 状态在本次重跑时均无输出。

```sh
python3 "$CASE/check_kicad.py" "$SRC/Hardware/Qwiic_Atmospheric_Sensor.brd" > "$RUN/kicad-check.json"
diff "$CASE/kicad-check.json" "$RUN/kicad-check.json"
```

SparkFun Electronics 为原硬件作者。此目录的 JSON 数据来自对指定设计的字段提取、格式转换及测量，按 CC BY-SA 4.0 共享。复核脚本为本参赛项目编写，采用仓库 MIT 许可。[上游许可](https://github.com/sparkfun/Qwiic_Atmospheric_Sensor_Breakout_BME280/blob/14709d3629313938035690e38a8976b03e06c1bb/LICENSE.md) · [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) · [脚本许可](../../../LICENSE)
