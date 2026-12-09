# 四块接口审查练习板

每块板都提供 `correct`、`faulty` 和 `fixed` 三个独立可编辑的嘉立创专业版工程。打开目录内的 `.eprj3`，旁边的 `sch/`、`pcb/` 需一同保留。所有教学板均专为公开复现绘制，针序、板框、走线及丝印可从工程读取，第四例另附装配表和双面锡膏文件。

| 案例 | 正常约束 | 故障版实际改变 | 修复检查 |
| --- | --- | --- | --- |
| [pins](pins/) · 采集接口针序 | 2.54 mm 四针排针 J1 与 J2 的 1–4 脚分别为 GND、SDA、SCL、VDD | 交换 J1 的 2、3 脚信号，原理图与 PCB 都作相应更改，J2 保持原针序。两根信号线重新布线，其中一根经过底层 | 原理图和 PCB 分别读回 J1.2=SDA、J1.3=SCL，并核对 J2 四脚 |
| [orientation](orientation/) · 监测探头排线 | 顶面 J1 使用 Hirose FH12-6S-0.5SH(55) 六针、0.5 mm 间距、下接点 ZIF 座。封装 0° 时开口朝板图下方，即 −Y | J1 绕原点 +90°，保留各脚网络并重布相关铜线。开口随之朝 +X，与约定线束来向不合 | 顶面重读 0°，开口朝 −Y，各脚仍导通 |
| [silk](silk/) · 两个服务接口 | 顶面 J1、J2 各有一处 SENSOR，中心位于各自接口原点的正上方 4 mm，容差半径 1 mm | 删除 J1 的 SENSOR。相邻 J2 的同名文字保留 | 两个局部区域各自找到一个 SENSOR |
| [bioports](bioports/README.md) · 六路导联和空贴变体 | 六个插座指定通道、参考及驱动信号，顶层 R1–R13 空贴 | J3/J4 交换；空贴位号各多两个钢网开口 | 六个接口、13 个空贴及顶底面两个应装对照全部通过 |

顶视坐标以 mm 计，+X 向右，+Y 向上。针序板 J1 的原点为 (10, −18)。方向板 J1 原点为 (20, −20)，正常时焊盘 1 相对原点为 (−1.25, +1.85)，焊盘 6 为 (+1.25, +1.85)，排线从焊接脚排对面进入。丝印板 J1、J2 原点为 (10, −16)、(28, −16)，标识中心为 (10, −12)、(28, −12)。坐标及观察面用于复核告警定位。排线座的型号和接点形式可对照厂商图纸。[Hirose 产品页与二维图](https://www.hirose.com/product/p/CL0586-0582-5-55)

## 复现

在仓库根目录运行 `python3 verify_examples.py`。机器已安装嘉立创专业版并支持本地 CLI 时，程序会逐版打开真实工程，将审查结果与同一份 `constraints.json` 对照。可用 `--case pins` 单独复现某个场景。针序故障版仍满足原生电气及几何规则，外部针序约定能识别这次互换。

## 构建与来源

每个电路先在 KiCad 10.0.7 的公开符号与封装上建立独立工程，再转换为嘉立创专业版目录工程。针序板和丝印板使用直通测试线，方向板将 FFC 各触点引至排针；铜线按每个摆放及针序版本实际布设。在故障副本上恢复针序和对应走线、摆放和对应走线，或单独补回丝印，得到各自的修复版。每个发行工程均已用嘉立创专业版 4.1.126 执行原理图向 PCB 的原生同步并保存。

- 符号来自 KiCad 官方 `Connector_Generic`、`Connector_Generic_MountingPin`。2.54 mm 排针封装来自 `Connector_PinHeader_2.54mm`，排线座封装为 `Connector_FFC-FPC:Hirose_FH12-6S-0.5SH_1x06-1MP_P0.50mm_Horizontal`。工程嵌入所用符号和焊盘几何，转换为嘉立创格式。库由 KiCad 社区贡献，采用 CC BY-SA 4.0 并附电子设计与生成文件的许可例外；此处以板级设计形式分发。[KiCad 符号](https://gitlab.com/kicad/libraries/kicad-symbols) · [KiCad 封装](https://gitlab.com/kicad/libraries/kicad-footprints) · [库许可与电子设计例外](https://www.kicad.org/libraries/license/)
- A4 图框取自 EasyEDA 官方转换器 1.0.9 所带的 `scripts/lib/frame-a4.json`。工程保留原生 A4 图框，启用其边框，移除了转换生成的重复外框与坐标刻度。模板按上游仓库的 Apache-2.0 许可保留；本仓库新增工程资料的许可见根目录。附录保留上游许可全文。[转换器原仓库](https://github.com/easyeda/kicad-to-easyeda-eprj3) · [图框模板](https://github.com/easyeda/kicad-to-easyeda-eprj3/blob/main/scripts/lib/frame-a4.json) · [Apache-2.0 全文](licenses/Apache-2.0.txt)
