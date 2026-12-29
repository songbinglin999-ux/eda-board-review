# 审板复验看板

## 离线已跑 · 四组受控案例

逐项重算 [12 份快照](../README.md)，核对检查编号、预期值和实测值。钢网另读 BOM、CPL 和两面锡膏文件。
故障数按检查项统计。空贴的 13 个位号属于同一类问题，共 26 个多余开口。

| 案例 | 正确版告警 | 注入项 | 命中项 | 修正版残留 |
|---|---:|---:|---:|---:|
| [工作站针序](../pins/benchmark.json) | 0 | 2 | 2 | 0 |
| [排线入口](../orientation/benchmark.json) | 0 | 1 | 1 | 0 |
| [用途丝印](../silk/benchmark.json) | 0 | 1 | 1 | 0 |
| [导联与空贴钢网](../bioports/benchmark.json) | 0 | 15 | 15 | 0 |
| 合计 | 0 | 19 | 19 | 0 |

## 离线已跑 · 两个教学模块

[同型号模块装配组合](../../examples/harness/pair.json)使用公开快照，线号及总线预算为演算输入。两版的六根线信号均对应，翻面版需先纠正本体面再验总线。

| 装配 | 实际判定 | 不符编号 | 暂缓项 |
|---|---|---|---|
| A 顶装、B 顶装 | pass | 无 | 无 |
| A 顶装、B 翻面 | fail | board/B/mounting/J2 | i2c |

## 其他证据与未跑项

| 范围 | 本看板状态 | 能说明什么 |
|---|---|---|
| [SparkFun SEN-15440](../external/sparkfun-sen15440/README.md) | 已归档 | 参赛团队核对第三方公开板，8 针相符，2 项原生 DRC 待核。未植入故障，不计入上表。 |
| [嘉立创桌面 CLI](../../verify_examples.py) | 本轮离线未跑 | 只读取既有快照，原生重开需在安装了 EDA 的主机另验。 |
| 外部团队独立盲测、在线 PCB 与 SMT DFM、样机测量 | 本轮离线未跑 | 不从教学案例推算实际工程准确率。 |

## 本地复验

在仓库根目录用 Python 3.9 以上版本运行。仅需标准库，单元测试还会调用 Git。

```sh
python3 -B -m unittest discover -s tests
python3 -B verify_dashboard.py --check
```

看板由 [verify_dashboard.py](../../verify_dashboard.py) 生成。修改公开基准后，核实结果再用 `python3 -B verify_dashboard.py --write` 更新本页。提交前检查差异。

[提交脱敏反馈](https://github.com/songbinglin999-ux/eda-board-review/issues/new?template=feedback.yml)时请只写公开样例或匿名文字。严禁上传原板或私有数据。
