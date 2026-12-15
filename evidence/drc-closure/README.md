# 一次绕行清除三处原生间距告警

公开 Pins 接口板的顶层 SCL 占用了 SDA 原来的直通位置。三条 Safe Spacing 记录涉及同一段 SDA 和三段相邻 SCL。保留 SCL 障碍，把这一段 SDA 改为一次绕行后，三条记录同时消失。正常放行目标是全板原理图 DRC、PCB DRC 和飞线均为零。

| 独立打开工程的次序 | 原理图 DRC | PCB DRC | 飞线 | 修复记录 |
|---|---:|---:|---:|---|
| 1 · 修前 blocked-straight | 0 | 3 | 0 | [同一规则、同一层的三条原生记录](before.json) |
| 2 · 改 SDA 后 single-bypass | 0 | 0 | 0 | [消失 3，保留 0，新增 0](after.json) |
| 3 · 新会话重开同一份 single-bypass | 0 | 0 | 0 | [三项仍为零](reopened.json) |

三轮均使用嘉立创 EDA 专业版 4.1.126。原理图严格检查三轮均通过，PCB 检查执行失败的项目数均为 0，PCB 原生结果依次为 failed、passed、passed。两版的 SCL 铜线、原理图、板卡标识及快照记录的 PCB 规则配置一致。此板没有铺铜区。两份公开工程由[已有案例生成器](../../examples/routing-wave/make_case.py)从同一基板生成。生成后可核对 PCB1.epcb2 的 SHA-256。

| 副本 | PCB1.epcb2 的 SHA-256 |
|---|---|
| blocked-straight | `e6b4d95b46b224dc82ff377c95a0a348cbf862514b343c1769bbaa30a8142106` |
| single-bypass（含重开轮次） | `f9fc56e660276d5bbd24b7d28b2537810274418f0c8d668b8c13858d49c8503a` |

## 复现

在仓库根目录执行。下面的目录须为新目录。将本机嘉立创专业版可执行文件路径放入环境变量 `EDA_CLI`。每次 `extract.py` 都在临时副本中开新会话，完成后关闭。

```sh
RUN=results/drc-closure
SCRIPTS=skills/eda-board-review/scripts
mkdir -p "$RUN"
python3 examples/routing-wave/make_case.py blocked-straight "$RUN/before-board"
python3 examples/routing-wave/make_case.py single-bypass "$RUN/after-board"
python3 "$SCRIPTS/extract.py" "$RUN/before-board" --output "$RUN/before-snapshot.json"
python3 "$SCRIPTS/extract.py" "$RUN/after-board" --output "$RUN/after-snapshot.json"
python3 "$SCRIPTS/extract.py" "$RUN/after-board" --output "$RUN/reopened-snapshot.json"
```

依次生成三个报告。修前检查预期退出码为 1，后两轮为 0。第二轮报告的 `delta.pcb.disappeared` 可定位三个对象对，第三轮以修后快照为基准。

```sh
python3 "$SCRIPTS/drc_closure.py" "$RUN/before-snapshot.json" --output "$RUN/before.json"
python3 "$SCRIPTS/drc_closure.py" "$RUN/after-snapshot.json" --baseline "$RUN/before-snapshot.json" --output "$RUN/after.json"
python3 "$SCRIPTS/drc_closure.py" "$RUN/reopened-snapshot.json" --baseline "$RUN/after-snapshot.json" --output "$RUN/reopened.json"
```

使用本版 `extract.py` 取得上述三份快照后，可以一次核对修前差异、修后读数和独立重开结果。预期总状态为 `pass`，消失三条、残留和新增均为零，`pin_changes` 两组均为空。将 `--reopened` 改成修后快照本身，应得 `needs_review` 和退出码 3。

```sh
python3 "$SCRIPTS/drc_closure.py" "$RUN/after-snapshot.json" --baseline "$RUN/before-snapshot.json" \
  --reopened "$RUN/reopened-snapshot.json" --output "$RUN/final.json"
```
