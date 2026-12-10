# 模拟前端复核

先记录哪一路、什么输入、哪种负载或动作会复现问题。沿传感器、前端、ADC 输入和参考电压逐级定位。板外器件以连接器针号定位，另附接线定义。每次结论都写清适用的料号、温度、供电、负载与装配变体。

## 可从规格和工程文件复核的三类问题

| 症状 | 工程师要确认什么 | 怎样判读 |
|---|---|---|
| 信号到不了满量程，波形顶部或底部变平 | 在同一工况计算两个输入的共模电压 `(V+ + V−)/2` 和所需输出包络。按供电、增益、偏置、温度和负载取保证的输入共模范围与输出摆幅。 | 分别报共模低端、高端及输出低端、高端四个裕量。某一侧为负即可定位到先越界的条件。仪表放大器常有共模与输出相互制约的工作区，需按对应增益查工作区图。输入差模和每脚工作电压也须符合器件规格。[ADI 仪表放大器共模与输出工作区](https://www.analog.com/en/resources/app-notes/an-1401.html) |
| 开机时正常，零点随后慢慢漂向电源轨 | 从每个输入脚分别追到设计规定的偏置参考点，记录装配变体、连接器状态和路径上的元件。交流耦合电容在稳态直流下视为开路。 | 核对同一版原理图、PCB、装配表和所声明支路。指出断点位号和两侧网络。板外回路、芯片内部偏置及未声明并联支路要按接线图或器件手册另查。复测可用信号源模拟接入与断开，观察输入共模和输出随时间的变化。[ADI 放大器偏置回路说明](https://www.analog.com/en/resources/app-notes/an-937.html) |
| 常温准确，温升后高阻输入偏移 | 取同一输入节点的最大直流等效源阻抗，列出工作温度与反向电压下的保护器件漏电、输入偏置和已知板上泄漏等上界。 | 电流绝对值之和乘以等效源阻抗，得到输入端误差的保守上界。例如 10 nA × 1 MΩ = 10 mV。将它与分给此项的输入端误差预算比较。超预算表示现有保证值覆盖不了指标，实物误差需量测。未界定的重要电流源应注明待核。[ADI 精密 ADC 输入保护](https://www.analog.com/en/resources/technical-articles/protecting-adc-inputs.html) |

### 填写规则和运行

在规则文件中用 `{"schema":1,"checks":[…]}` 包住所需项目。每条给唯一的 `id`、下表中的 `kind` 和文字工况 `conditions`。针脚按 `{"ref":"J1","pin":"1","net":"CH1"}` 填写。每组数值注明 `source` 和 `basis`，手册保证值用 `guaranteed`，工程师确认的设计边界用 `design_limit`，典型值或单次量测分别用 `typical`、`measured`。缺参数可省略对应数值。

| 规则 | 必填的设计依据 |
|---|---|
| `opamp_headroom` | 工作域可独立比较时取 `topology="linear_opamp_independent_limits"`。`pins.plus/minus/out` 指出两只输入脚和输出脚。`demand` 和 `limits` 各填 `cm_min_v, cm_max_v, out_min_v, out_max_v`（V）、来源和依据类型。所需共模包络来自同时刻的两个输入电压。遇到互相耦合的工作区时标明实际拓扑并转人工。 |
| `leakage_error` | 单节点直流模型取 `topology="single_node_dc"`，用 `pins.input` 定位节点。`currents` 每项给 `label, max_abs_na, source, basis`。`resistance.max_ohm` 和 `budget.max_mv` 各附来源和依据类型。只有已覆盖适用工况全部相关漏电与偏置来源才填 `sources_complete=true`。输出 `error_bound_mv` 为误差上界，`margin_mv` 为预算减上界。 |
| `bias_return` | 按独立接线资料给 `source, input, reference`，`path` 依次列出每个串联元件，如 `{"ref":"R14","pins":["1","2"],"kind":"resistor","source":"装配图与 BOM 版本"}`。针序沿输入到参考方向排列。已知电阻和电容分别用 `resistor`、`capacitor`。用 `--assembly-report` 提供同版 `stencil.py` 报告，核对板卡、装配版本与相关 BOM/CPL 后，将独立确认的报告摘要填入 `assembly_sha256`。快照与装配材料的板卡版本由工程记录核实，摘要用于识别已确认的装配报告。首次核对可从输出的 `actual.assembly_sha256` 读取按 JSON 内容计算的摘要。缺报告或摘要不符时为待核。 |

```sh
python3 "$SKILL_DIR/scripts/electrical.py" results/snapshot.json analog-rules.json \
  --assembly-report results/stencil-report.json --output results/analog-report.json
```

只跑运放或漏电时可省略装配报告。对偏置支路，BOM 和 CPL 与应装、空贴规格一起确定设计装配状态，报告另列钢网检查状态与开口数。按 `checks[].actual` 复核定位、裕量或支路元件，按 `unverified` 和数值项的 `missing_values` 补资料。越限或声明支路断开返回 1，全部通过返回 0，有待核且无确定异常时返回 3，输入输出出错返回 2。

## 需要波形的四类问题

| 症状 | 测点与复测条件 | 验收依据 |
|---|---|---|
| 多路 SAR ADC 换道后第一笔偏向上一路 | 两路给稳定的高、低输入，按实际顺序交替切换。记录源阻抗、前端 RC、采集窗口和采样率。对比切换后第一笔、稳定值及延长窗口后的第一笔。 | 按系统允许的输入端误差或 LSB 数判断第一笔能否使用。若为 ΔΣ ADC，另查该型号数字滤波器的换道建立时间。[TI SAR ADC 建立时间](https://www.ti.com/document-viewer/lit/html/SBAA531/GUID-C628EB31-82F2-49EE-9BCE-BC451204DC7F) · [TI ΔΣ ADC 换道时延](https://www.ti.com/lit/an/sbaa535a/sbaa535a.pdf#page=23) |
| 慢信号上出现假波纹，或真实快速变化被压小 | 记录目标带宽和 ADC 的实际采样、抽取配置。分别注入带内目标信号和已知带外干扰，在 ADC 前、后比较幅度与频率。改变采样配置，观察疑似混叠峰的位置。 | 通带衰减、阶跃响应和折回测量带内的干扰分别与项目指标对照。折叠频率取决于 ADC 架构与采样配置。[ADI 抗混叠滤波说明](https://www.analog.com/en/resources/technical-articles/2022/07/16/07/32/guide-to-antialiasing-filter-basics.html) |
| 同一前端短线正常，接实际长线出现振铃 | 按实际线长、电容负载与反馈配置施加小阶跃，分别测运放输出和线缆末端，记录探头负载、过冲、振铃及建立时间。 | 用同一幅值和负载对比改动前后波形，按允许过冲和规定时间内的残余误差判定。若末端与发送侧差异显著，还要看线缆反射。[TI 运放驱动容性负载](https://www.ti.com/document-viewer/lit/html/SSZT999/GUID-7ACEA978-4202-4BB8-8E9A-DE4DEC6654C4) |
| 泵、阀或继电器一动，多个通道一起跳 | 用稳定输入替代传感器，以开关沿触发，同时观察 ADC 输入、ADC 参考电压和传感器地相对 ADC 地的电压。对照 PCB 上负载供电及回流走线，记录开关前后的原始码。 | 对齐动作时刻、码值偏移和恢复时间，与测量误差和允许恢复时间对照。在相同负载下复测，定位扰动首先出现在哪个测点。[ADI 混合信号接地与回流](https://www.analog.com/en/resources/analog-dialogue/articles/staying-well-grounded.html) |

缺波形时，报告中留下要测的针脚、触发动作及缺少的通过标准。不要把这四种症状凭网名或走线外观计为板级故障。
