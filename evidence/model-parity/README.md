# 同一组装配案例的跨厂商模型实测

**两家厂商完成实测，一家通过整组验收。** OpenAI 的 `gpt-6.1-sol` 生成了五份正确约束。千问 8B 和 9B 均能处理部分案例，两者都遗漏了丝印锚点允许偏差。

工具固定在提交 `ecefe29887f5088d16e48ca36927563e92a01ed9`。嘉立创 EDA 专业版 4.1.126 的 CLI 重开 12 份公开教学工程。两个厂商使用相同的工程师要求、原生快照、BOM、CPL、锡膏 Gerber 和验收标准。模型只收到装配要求和输出格式，不接收板文件、预期告警或参考答案。[固定工具版本](https://github.com/songbinglin999-ux/eda-board-review/tree/ecefe29887f5088d16e48ca36927563e92a01ed9) · [本次 12 份原生快照](native-snapshots.zip)

## 两种输入方式的实测结果

| 输入方式 | 实测模型 | 结果与证据 |
|---|---|---|
| 四个案例放在同一条消息中，说明字段格式 | OpenAI `gpt-6.1-sol`，Codex CLI 0.163.0 | 5/5 份约束符合要求，15/15 份报告和预期退出码吻合。[原答](openai/answer.txt) · [运行记录](openai/run.json) · [验收](openai/replay.json) |
| 同一条消息 | 阿里 Qwen3-4B Q4_K_M，当次推理模式关闭 | 缺少顶层钢网约束，整份输入在重放前被拒绝，仅针序约束与参考值一致。[原答](qwen3-4b/answer.txt) · [运行记录](qwen3-4b/metadata.json) · [验收](qwen3-4b/replay.json) |
| 同一条消息 | 阿里 Qwen3-8B Q4_K_M，当次推理模式开启 | 返回了五个顶层键，但内部字段不符合工具约定，15 次调用均返回输入错误 2。[原答](qwen3-8b/answer.txt) · [运行记录](qwen3-8b/metadata.json) · [验收](qwen3-8b/replay.json) |
| 逐案给出中性格式示例，固定模型标识 | OpenAI `gpt-6.1-sol` | 四次回显均为同一型号，5/5 份约束正确，15/15 份报告和退出码一致。[分案原答与记录](per-case/openai/) |
| 同样的逐案输入 | 阿里 Qwen3-8B Q4_K_M | 3/5 份约束、9/15 份报告和退出码一致。方向、导联及钢网正确。针序倒读，丝印漏了 1 mm 容差。正常针序板出现 8 条误报，故障板漏掉实际错接的 J1.2 和 J1.3。[分案原答与记录](per-case/qwen3-8b/) |
| 相同逐案输入，模型及权重在运行前固定 | 阿里 Qwen3.5-9B，Unsloth Q8_0 | 3/4 个案例、4/5 份约束、12/15 份报告和退出码一致。针序、方向、导联与钢网均正确。丝印漏写 1 mm 容差，三个版本都只给出待核。整组未通过。[原始答复、模型哈希及记录](per-case/qwen3.5-9b/) · [逐例结果](per-case/qwen3.5-9b/replay.json) |

另保存了逐案测试时 Codex 自动路由的一组运行。针序和方向回显 `gpt-6.1-sol`，丝印和导联/钢网回显 `gpt-6.1-terra`。整组 15 份报告与基线一致。上表 OpenAI 的固定型号结论取自另外四次显式指定型号的运行。[自动路由记录](per-case/openai-auto/)

第二轮把四段原装配要求逐字拆开，按案例分别开新会话，每类附一个使用虚构器件的完整 JSON 格式示例，并明确板坐标角度换算。两方逐案例收到相同字节，每案取一份答复。前三案各生成一份约束，第四案生成导联和钢网两份约束。合并脚本只封装模型给出的对象。每轮均保留实际输出，包括失败样本。[第一轮共同输入](prompt.txt) · [第二轮四条输入与哈希](per-case/prompts/) · [结构组装脚本](assemble.py)

| 场景 | 故障版本应定位的对象 | 正常与修复版本 |
|---|---|---|
| 工作站针序 | J1.2、J1.3 两根信号互换，J2 四个针脚仍然正确 | 两只接口的八个针脚均符合线束表 |
| 专用监测排线 | 顶面 J1 插入口相对装配要求旋转 90° | J1 入口恢复至 270°，误差在 5° 以内 |
| 接口用途丝印 | J1 缺 SENSOR，J2 的文字仍在 | 两个接口各有独立标识 |
| 生物电教学板导联和空贴钢网 | J3.1、J4.1 导联互换。R1–R13 虽为空贴，却各有两个顶面锡膏开口 | 六个导联和十三个空贴位号正确，顶面 R14、底面 R15 各保留两个开口 |

## 如何复查

从含本页的参赛仓库根目录运行以下命令，仅需 Git 和 Python 3.9 或以上。脚本对比五份约束，并逐项比较检查程序输出的 ID、实际值、预期值和状态。检查项顺序不影响比较。运行记录附有输入和最终答复的 SHA-256，重放记录还列出底层脚本和实际使用的板快照哈希。

```sh
EVID="$PWD/evidence/model-parity"
RUN=$(mktemp -d)
git clone -q . "$RUN/tool"
git -C "$RUN/tool" checkout -q --detach ecefe29887f5088d16e48ca36927563e92a01ed9
python3 "$EVID/verify_runs.py" "$RUN/tool"
```

要从板文件开始，将 `EDA_CLI` 指向本机嘉立创专业版 CLI，再用已发布的固定模型答复对新提取的快照评分。

```sh
python3 "$RUN/tool/verify_examples.py" --cli "$EDA_CLI" --output-dir "$RUN/fresh"
python3 "$EVID/replay.py" "$RUN/tool" "$RUN/fresh" "$EVID/per-case/openai/assembled.json" "$RUN/fresh-score.json"
```

## 重新生成模型答复

第一轮 OpenAI 使用 Codex CLI 0.163.0 的默认路由。第二轮的固定型号对照显式请求 `gpt-6.1-sol`，在新建的空工作目录逐案读取输入，每次重新开启会话。`run_openai.py` 将实际路由型号、输入和最终答复的 SHA-256 写入该次 `run.json`。

```sh
python3 "$EVID/run_openai.py" "$EVID/prompt.txt" "$RUN/openai-batch"
for CASE in pins orientation silk bioports; do
  python3 "$EVID/run_openai.py" "$EVID/per-case/prompts/$CASE.txt" "$RUN/openai/$CASE" --model gpt-6.1-sol
done
```

阿里模型均在 macOS arm64 本地推理。Qwen3-4B 与 8B 使用阿里发布的 GGUF Q4_K_M 权重。Qwen3.5-9B 使用 Unsloth 发布的 Q8_0 GGUF，其模型卡列出的基础模型为阿里 Qwen3.5-9B。下载与所选配置对应的文件，令 `LLAMA_SERVER` 指向 llama.cpp b13095 的 `llama-server`。下例中的 `QWEN4`、`QWEN8`、`QWEN9` 是本地权重文件路径。脚本核对权重和输入哈希，通过本机 Unix 套接字推理，每个案例创建独立会话。[4B 权重](https://huggingface.co/Qwen/Qwen3-4B-GGUF/blob/bc640142c66e1fdd12af0bd68f40445458f3869b/Qwen3-4B-Q4_K_M.gguf) · [8B 权重](https://huggingface.co/Qwen/Qwen3-8B-GGUF/blob/7c41481f57cb95916b40956ab2f0b139b296d974/Qwen3-8B-Q4_K_M.gguf) · [9B 原模型](https://huggingface.co/Qwen/Qwen3.5-9B) · [9B 量化发布版本](https://huggingface.co/unsloth/Qwen3.5-9B-GGUF/tree/3885219b6810b007914f3a7950a8d1b469d598a5) · [推理程序](https://github.com/ggml-org/llama.cpp/releases/tag/b13095)

```sh
python3 "$EVID/run_qwen.py" "$LLAMA_SERVER" "$QWEN4" "$EVID/prompt.txt" "$RUN/batch-4b"
python3 "$EVID/run_qwen.py" "$LLAMA_SERVER" "$QWEN8" "$EVID/prompt.txt" "$RUN/batch-8b" --size 8B --reasoning on
for CASE in pins orientation silk bioports; do
  python3 "$EVID/run_qwen.py" "$LLAMA_SERVER" "$QWEN8" "$EVID/per-case/prompts/$CASE.txt" "$RUN/qwen8/$CASE" --size 8B --reasoning on
  python3 "$EVID/run_qwen.py" "$LLAMA_SERVER" "$QWEN9" "$EVID/per-case/prompts/$CASE.txt" "$RUN/qwen9/$CASE" --size 9B --reasoning on
done
python3 "$EVID/assemble.py" "$RUN/qwen9" "$RUN/qwen9-assembled.json"
```

Google 的接口可列出模型，两次实际生成请求返回 403，均未得到模型答复。OpenAI 早期另有两次模型名不可用的请求，均未产生答复，表中仅登记 CLI 实际返回的模型名。

本次检验模型将工程师要求转换为可执行约束的能力。原生 CLI 提取、几何和网表比较、Gerber 开口计数都由固定工具执行。结果限于这一版本和这组公开案例。
