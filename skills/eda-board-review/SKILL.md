---
name: eda-board-review
description: 在模块化测控板换模块、改排线座或检查接口用途丝印时，将工程师给出的接口与装配要求转为约束，通过嘉立创 EDA 专业版 CLI 读取 .eprj3 工程，逐项核对针序、进线方向和标识位置。用于审查与修正后复核。
---

# 测控板接口复核

向用户索取工程目录，以及能确定设计意图的输入，例如接口表、装配图或用户确认的文字要求。支持单板、单原理图页、单 PCB 的文件夹式工程。用户给出多个版本时，对每个版本独立提取，并使用同一份已确认约束。

## 把装配要求转为约束

- 记录每条要求的来源。区分工程师明确要求的值、从图纸读出的值和仍待确认的值。不可用待审 PCB 自身的实测值填充期望值。
- 每个连接器用位号标识，针号用字符串，网络名保留大小写。对照脚位必须来自接线定义。报告分别列出原理图网表和 PCB 焊盘的实际网络。
- 方向采用板顶视图，右为 0°、上为 90°，逆时针为正。进线方向从器件中心指向排线插入口。分别确认封装零旋转时的插入口方向、装配面、安装要求的方向和允许误差。缺其中一项时用 null 并向用户指出具体缺项。底面方向需要额外核对实物和封装镜像。
- 将用途标识绑定到位号、装配面和独立可见的文字。offset_mm 是从器件原点到预期文字锚点的板面坐标偏移，radius_mm 是允许的位置偏差。两者由装配标注或工程师给出。相邻接口允许使用同文，文字只归给最近的有效锚点。轮廓字、图片、封装内部图形和遮挡情况需在可视图上复核。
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

提取器复制工程，在新会话中打开副本，读取原生网表、焊盘、装配面、旋转角、可见文字及 DRC。提取报错时停止此次判断，保留错误给用户。核查程序返回 0 表示全部通过，1 表示存在确定不符，3 表示需要人工复核，2 表示输入或输出出错。优先阅读本次运行生成的报告。

## 给出可复核结果

先给工程师会影响接线或装配的问题。每条列出位号、针号或坐标、约束来源、期望、实测和证据。把原理图和 PCB 的 DRC 条数各自列出。不要用 DRC 通过推断线束装配方向正确。

用户提供修正版时重新提取，按报告中的 id 对齐两个版本，指出已消失、残留和新增的问题。布局距离、走线绕行和碎段、差分耦合、铜岛、手焊测试空间等，需要相应的几何、工艺或机械尺寸。只列可观察对象与待确认的依据，避免把计数解释为合格。

运行 `python3 "$SKILL_DIR/scripts/compare.py" before-report.json after-report.json --output results/delta.json`。约束不变且同一项从 fail 变为 pass 才算修复；删除约束、改动目标值或新增检查会记录为约束变化。

需要覆盖六类改板问题时，执行 `python3 "$SKILL_DIR/scripts/inventory.py" results/snapshot.json --output results/inventory.json`。每项列出工程对象、要检查的具体问题、尚需的设计或工艺依据。它们作为人工复核清单单独展示，避免把六项提示加入已确认的故障计数。
