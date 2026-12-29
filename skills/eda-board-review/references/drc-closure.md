# 整板 DRC 批量修复

## 从完整基线开始

记录板卡、当前工程版本、EDA 版本、工艺和本次范围。保存可回退的工程，在可写的工作版本修板。确认原理图与 PCB 同步，核对当前设计规则、网络类、差分对与区域覆盖是否与工艺和接口要求一致。查看有效检查项、忽略记录和已有例外，保留修前设置供比较。若用户只指定了一个局部改动，同时记录整板原有问题和本次改动影响。

有铺铜且铜区或相关几何已变更时，先重建铺铜并等计算完成，保存工程。专业版可用 `Shift+B` 重建全部铺铜。执行完整原理图和 PCB DRC，并读取当前飞线数。按域保留原始明细、网络、层、图元和位置，分别记下错误、警告以及无法定位的条目。缺少明细、只看到计数、检查未跑完或飞线状态未知时，补跑相应检查。[重建铺铜](https://prodocs.lceda.cn/cn/pcb/place-copper-region/index.html) · [原理图设计规则](https://prodocs.lceda.cn/cn/schematic/design-design-rule/) · [PCB 检查 DRC](https://prodocs.lceda.cn/cn/pcb/design-check-drc/)

## 每次解决一个已核实的根因

先读 `delta.pcb.comparable`。可比时核对 `new`、`worsened` 与 `unverified_spacing`。间距缺口为要求值减实际值，保留原生单位。图元顺序调换仍算同一对，重复记录按缺口从大到小配对。缺项或阈值改变时转待核。原来三条变一条但最差缺口加大，仍拒收本批。双层无铺铜的限定场景可用[自动绕行](route-repair.md)在临时副本试算。

| 看到的结果 | 怎样批量处理 |
|---|---|
| 多处短接、断网或飞线集中在同一接口 | 从接口表和原理图核对针号、封装焊盘及网络同步，再沿实际铜线找断点。先恢复预期连接，再调整周围走线。 |
| 多条间距告警指向同一走线、焊盘或过孔 | 展开全部对象对和层，在编辑器定位共享对象。若同一段布线路径挤占相邻通道，一次重排该段并检查两侧邻网。具有相同规则名的独立位置可有不同根因。 |
| 同一封装、网络类或工艺切换反复报线宽、孔径、板边或间距 | 核对实际料号、焊盘几何、订单铜厚和生效规则。修正确认有误的源头后，复测该封装的其他实例和同类网络。保持独立已确认的工艺限值；有依据的规则变更单列来源、影响和新的验收基线。 |
| 一批修完后数量没变、反弹或从 A 移到了 B | 对照前后的具体规则、对象对、层和位置，分别列出消失、残留和新增。找出新旧问题共同涉及的布线通道、器件摆位、板框或规则覆盖，改用能消除根因的方案。对象重建后需核图，不能仅凭编号变化记为修复。 |

每批修后按影响重铺铜、保存、复跑**整板**检查及飞线，既看本组也看相邻网和其他层。能在现有约束内安全修复的组继续往下处理；若动作涉及改变接口定义、关键器件位置或放宽已确认的工艺限值，记录卡住的对象、冲突约束与待确认的取舍。单纯隐藏标记、降低错误级别、关闭检查、删除走线造成飞线或跳过未完成的检查，都不能作为已修证据。

例如，三条顶层间距违规都列出同一个 SDA 线段，在版图中确认它们与同一条 SCL 绕障通道冲突后，可一次调整 SDA 路径。复跑时应同时看到原有三个对象对已消失、没有新增违规、飞线仍为零。

## 保存、重开和交付

1. 固定最终工程版本与装配变体，在原先的规则和已确认的工艺下运行一次整板检查。留存修前、各批次和最终报告。每批用不同文件名。
2. 重开刚保存的同一工程，在新会话再次检查原理图、PCB 和飞线。确认完整检查完成，三项均为 0；核对适用规则、检查范围及忽略项。如有历史批准的例外，列出对象、理由、批准依据与适用版本，结论写“带例外”，保留原始数值。未批准的例外和缺少的证据保持待核。
3. 交付写明工程版本、基线与重开后三项计数、每个根因实际改动、残留与新增、规则变化和例外。若机器读数已清零但复验或忽略项核对尚缺，说明具体还缺哪一步。DRC 验收只覆盖已启用规则，针序、装配钢网、波形线等专项仍按对应入口验证。

使用 Skill 时，`PROJECT` 指向已保存的单页单板 .eprj3 工程，`SKILL_DIR` 指向 Skill 目录。每次 `extract.py` 会复制当前保存的工程，并在独立桌面 CLI 会话中重开提取。运行命令之间须先完成相应的修板、重铺铜和保存动作。

```sh
mkdir -p results/drc
python3 "$SKILL_DIR/scripts/extract.py" "$PROJECT" --output results/drc/before.json
python3 "$SKILL_DIR/scripts/drc_closure.py" results/drc/before.json --output results/drc/before-report.json

# 完成第一批修改并保存，复查整板。
python3 "$SKILL_DIR/scripts/extract.py" "$PROJECT" --output results/drc/batch-1.json
python3 "$SKILL_DIR/scripts/drc_closure.py" results/drc/batch-1.json --baseline results/drc/before.json --output results/drc/batch-1-report.json

# 全部批次结束后，连续两次提取同一个已保存的最终工程。若第一批就是最终版，可直接用 batch-1.json 代替 fixed.json。
python3 "$SKILL_DIR/scripts/extract.py" "$PROJECT" --output results/drc/fixed.json
python3 "$SKILL_DIR/scripts/extract.py" "$PROJECT" --output results/drc/reopened.json
python3 "$SKILL_DIR/scripts/drc_closure.py" results/drc/fixed.json --baseline results/drc/before.json \
  --reopened results/drc/reopened.json --output results/drc/final-report.json
```

查看总 `status`，同时列出修前、修后及 `reopened.counts`。退出码 0 表示所选机器检查通过，1 表示仍有原生告警或飞线，3 表示证据不足或有变化需确认，2 表示输入输出错误。修前或中间轮次返回 1 时读报告并继续排查。取证命令失败时停止使用该路径上的旧文件。

- `groups` 用于批量定位，`delta` 列出可可靠匹配的消失、保留和新增项。`native_zero` 仅描述该快照的原生计数和完成状态。缺少运行记录时不得声称已消除原有告警。
- `pin_changes` 列出原理图或 PCB 上增删、针脚网络有变化的位号，空数组表示未变，null 表示证据不足。如有变化，先对照独立接口表核查，再决定是否采用新的基线。该比较无法识别基线上已经存在且未变化的错针。
- `--reopened` 比较两次提取的独立编号和打开前副本中 `.eprj3`、`.esch2`、`.epcb2`、`.ecfg`、`.evar` 的相对路径与文件内容摘要。复制同一份 JSON、两次之间改版、用缺少取证字段的旧快照，均不能完成重开验收。重新提取同一保存版本即可复核。
- `rule_context` 覆盖快照实际读取的 PCB 配置、网络分配、层叠和覆盖规则。原理图规则等级以及未被接口完整列出的忽略和禁用项，交付时在编辑器比对设置与例外记录。[自定义 DRC 检查项](https://prodocs.lceda.cn/cn/pcb/design-check-drc-custom/index.html)
