# 从原始 XML 逐段核对导入误差

2026-12-29，使用 KiCad 10.0.7 的 pcbnew 在内存读取两款 SparkFun 公开 PCB。只做几何检查，不植入故障，不运行上游程序，不保存或分发原板。先选定源版本，再按统一的 45° 方向容差 1° 和短段阈值 0.5 mm 运行。两项均为本次筛查条件，不代表原厂规范。

| 固定输入 | 元件 / 过孔 | 原 XML 直线逐段匹配 | 小于 0.5 mm | 方向偏差超过 1° | 导入精度不足，方向待核 |
|---|---:|---:|---:|---:|---:|
| [AS7265x 光谱阵列](https://github.com/sparkfun/Qwiic_Spectral_Sensor_AS7265x/tree/947b94fb5407f9b6affda4a59a732ce9a1e6d140/Hardware) | 95 / 58 | 398 / 398 | 86 | 66 | 16 |
| [MLX90640 红外阵列](https://github.com/sparkfun/Qwiic_IR_Array_MLX90640/tree/035dccca8460e6320ef446646534df33f39546f3/Hardware) | 39 / 9 | 57 / 57 | 11 | 0 | 1 |

**第一次检查引出了一个误报。** 光谱板导入后初判有 69 段方向超限，直接读 XML 确认其中 3 段原本在 45° 网格上。它们很短，整数纳米坐标改变了角度。修订后用端点误差计算方向不确定度，跨越判定阈值时标待核。逐一按层、两端点匹配原始线段，最终 66 段超限的身份与原始 XML 一致。短段和方向可以重叠。该样本参与过调试。

第二块板在上述修订后选定，冻结走线脚本再读取。独立 XML 计算确认没有方向超限的直线，工具仍对 1 段保留精度提示。两块板都是参赛团队在本机运行。这里的独立核对指两条不同的数据读取路径。尚未取得外部团队独立运行反馈。未确认原板有功能缺陷，未执行原生 DRC、DFM、样机测试。转角统计只来自工具，未用独立算法核实。

## 复现

使用固定提交下载公开 PCB 到本地临时目录。在仓库根目录设置 `KICAD_PY` 为可导入 pcbnew 的 Python。脚本校验输入 SHA-256，校对全部直线和短段、超限方向的图元集合，输出仅为统计。[原始统计](summary.json)

```sh
W=$(mktemp -d)
curl -fL 'https://raw.githubusercontent.com/sparkfun/Qwiic_Spectral_Sensor_AS7265x/947b94fb5407f9b6affda4a59a732ce9a1e6d140/Hardware/Qwiic_Spectral_Sensor-AS7265x.brd' -o "$W/spectral.brd"
curl -fL 'https://raw.githubusercontent.com/sparkfun/Qwiic_IR_Array_MLX90640/035dccca8460e6320ef446646534df33f39546f3/Hardware/sparkfun-mlx90640-qwiic-breakout.brd' -o "$W/ir.brd"
"$KICAD_PY" evidence/external/routing-check/verify_geometry.py "$W/spectral.brd" "$W/ir.brd"
```
