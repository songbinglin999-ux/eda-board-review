# 改版继承与投板核对

先找上次发给板厂和贴片厂的包、实际选料表、采购与领用记录。工艺目标取自已确认的改版要求。中间版有单独承诺时，再用它和首次偏离的版本做一次专项对照。上版已改针的线束、替代料和调过吸取点的坐标分别核实。

## 本地执行

在工程与公开仓库之外，用 [嘉立创提取器](../SKILL.md#从工程取证)或 [KiCad 快照](board-report.md)生成两份 schema 1 快照。用同一坐标系和单位，绝不拿不同拼板的位号直接比较。重编号先查原理图和网络，保留独立位号映射再归一。脚本按同一位号对照，无法确认的对应关系保留增删。只读运行，输出文件须为新路径。

```sh
python3 -B "$SKILL_DIR/scripts/revision.py" built.json candidate.json plan.json --output revision.json
```

退出 0 表示输入范围内无待核与不符，1 表示有不符，2 表示输入输出错误，3 表示仅有待核。检查 `issues` 和 `hold`。遇到非零先给出各项影响和可继续的工作，不自动投板、下单或改工程。投板前可单列尚未发生的首件验证，整体验收仍待核。另报原生 DRC、图板一致性、PCB 与 SMT DFM 的范围和结果。

## 整理 plan.json

以下为合成单件示例。先从本地资料提取数据，缺乏来源的字段留空或省略。示例中的说明文字和空摘要需用实际记录替换。

```json
{
  "schema": 1,
  "before": {
    "id": "build-a", "source": "上批实装表", "design_sha256": null,
    "parts": {"P6":{"mpn":"ALT-X","design_mpn":"X","mount":"smd","footprint":"FLEX"}},
    "dnp": [], "non_bom": []
  },
  "after": {
    "id": "build-b", "source": "本批计划", "design_sha256": null,
    "parts": {"P6":{"mpn":"X","design_mpn":"X","mount":"smd","footprint":"FLEX"}},
    "dnp": [], "non_bom": []
  },
  "smd_sides": ["top"],
  "interfaces": {
    "P6":{"source":"线端定义和器件图","pins":{"1":"SIG","2":"RET"},
          "old_contact":"lower","new_contact":"upper","expected_contact":"upper",
          "entry_zero_deg":0,"expected_entry_deg":90}
  },
  "supply": {
    "boards":4, "max_lead_days":7, "currency":"CNY",
    "items":{
      "ALT-X":{"stock":3,"source":"旧件盘点"},
      "X":{"stock":0,"source":"库存及询价记录","available":20,"moq":5,
           "lead_days":3,"unit_price":"0.35","alternate":"已核无合格替代","planned":5}
    },
    "checked_list":{"X":5}
  },
  "files":{"bom":"fitted.csv","cpl":"placement.csv","assembly":"drawing.csv",
           "top":"front.gtp","bottom":"rear.gbp"}
}
```

- **锁定基准**。首次从已归档的上批包取证，核对快照 `capture.design_sha256` 和生产记录。将这份设计摘要分别填入对应版本。首次缺少 `last_build` 会提示待核。独立查证旧包后，将报告的 `baseline` 三项连同 `source` 来源存入受控档案。后续在 plan 顶层加入这份 `last_build`，禁止随待比较的版本重算。它核对版号、板文件摘要、旧选料和实装范围。历史采购或指定装配仅能证明记录内容，无法据此确认手中实物。
- **按位号记录**。`parts` 包含设计上的实装和空贴位。把非采购对象如固定孔、测试点列入 `non_bom`，明确无空贴也要写 `dnp: []`。`mpn` 为选定厂商型号，`design_mpn` 为当时设计原型号，未知用 null。混合件按主要装配工序填 `smd` 或 `tht`，后焊外壳脚另查孔槽。`smd_sides` 列允许回流面，插件本体面和焊接面另核。
- **独立接线要求**。`interfaces` 中的接口必须实装。仅列有依据的字段。沿用旧线时用旧线端定义另跑，使用新线时以新要求重跑。针号保留字符串，网络名大小写敏感。排线接触面 upper/lower 指连接器触点，来自器件图和排线配合记录。禁止只凭上接触或下接触推断金手指的空间方向。顶视进线角等于零位入口角加旋转角，底面镜像另用[正反装核对](connector-mounting.md)。用[线束核对](harness.md)检查两端插合面、锁扣、逐针通断和实际极性。旧改针线分开标记，断电实测合格前不得直接复用。
- **成本与采购**。`stock` 只填可用于该批的同型号库存。历史购量扣已用量的估算须填 `estimated: true` 并注明假设，实物盘点前保留待核。按厂商型号合并净缺，依次核对可供量、最小起订量、同一口径的交期天数、单价、来源、已核备选和本次计划采购数。替代品不自动抵扣。可选 `checked_list` 用独立配单或结算数量核对，省略的正数计划行待核，明确数量为零才填 0。分批、不同币种、不同供货渠道分别算。缺报价、库存或起订量时不补造成本。
- **生产资料**。相对路径从 plan 文件所在目录解析。使用同版实际出包资料。BOM 和独立装配图导出的实装清单含插件，CPL 只含贴片。UTF-8 CSV 均需 Designator、Layer，面别为 top/bottom，本体面按插入侧。BOM 另需 MPN，选填 Quantity 必须和该行位号数相符。分组位号用逗号分隔并按 CSV 规则加引号。CPL 每行一件，Mid X、Mid Y、Rotation 归一为与 PCB 一致的封装原点毫米和顶视角度。保留原表和换算依据，平台模型、吸取点补偿表与原生坐标分开，避免重复补偿。比较容差为百万分之一毫米或度，差异须核实导出精度与机台零位。
- **钢网**。核对双面正片 X2，按归属位号检查 D03 闪绘有无和面别。仅在整面无应贴件、双面工程标识一致、另一面有对照时接受有效空白层。简单闭合直线区域单列待核，保留可证明的闪绘冲突。其他不支持的图形转人工。此处不计算总开口面积和每脚窗数。需精确数量时再用[空贴专项](../SKILL.md#核对空贴钢网)与实际钢网图核对。改空贴时同时重出 BOM、CPL、钢网和装配图，验证固件缺件路径。

## 读报告并验收

1. 先查 `wrong_baseline`、`wrong_snapshot`、覆盖范围和 `changes.pins`。旧线实物与新要求分列，确认断电极性、实测线序及插入方向。相同型号仍可能接线改变。移位、翻面或旋转可能改变焊盘和孔的坐标。KiCad 保留定位孔和金属槽，嘉立创快照只比较可见的编号焊盘钻孔，另核钻孔文件。对照壳体图、固定孔、安装净空、线长、工具空间并试装。
2. 看 `changes.restored` 是否撤销上批替代。`changed` 为其余可分类的选料变化，`unclassified` 缺旧设计依据。它们均不直接判为设计错误。对照 `supply.rows` 的旧件剩余、短缺和计划金额。常规补货以同位同料用量扣库存后按起订量算，改版增量为全部最小采购额减常规补货。两者相加不重复计起订量。另列计划超买、损耗、运费及装配工费。
3. 查 `process`、`variant` 与 `files` 摘要。逐位记录换料原因、旧库存可用性、交期与工艺取舍。对照双面钢网和独立装配图，检查新增背面焊点、装配顺序与首件。约束缺失时先补证据重跑。
4. 人工结论只填可追溯的已核实记录。plan 的 `signoff.scope` 用本轮报告的 `scope`。`signoff.records` 只填报告 `gates` 列出的键。`material`、`pins`、`contact`、`harness` 分别填按位号索引的证据说明对象，其余填对应检验记录编号及结论。首件未实测就不填 `bench`。工具核对记录完整性和适用范围，无法验证文字真伪。变更快照、资料或条件会使原记录失效，已有不符无法靠签核消除。

仅在本地保留板图、采购信息、核对表和报告。公开复现只用仓库合成数据，在仓库根目录运行 `python3 -B -m unittest discover -s tests -p 'test_revision*.py'`。
