# 第三方软件与数据声明

AprXRD 自有代码采用根目录 [MIT License](LICENSE)。随附的第三方代码、数据和字体适用各自的许可。再分发时请随包保留下列声明和许可全文。

| 组件 | 在 AprXRD 中的用途与来源 | 随附文件 |
| --- | --- | --- |
| 上游 MIT 代码 | 工作站沿用上游实现，版权声明为 Copyright (c) 2026 Li KangYing。 | [上游 MIT 许可](bin/LICENSE-upstream.txt) |
| GSAS-II | Rietveld 全谱精修、原生 GPX 和复算调用用户单独安装的 GSAS-II 及其二进制扩展。快速分析中的 Bruker RAW 读取沿用其 `G2pwd_BrukerRAW` 布局和计数读取方法。离线表 `crystal_tables.json.gz` 包含来自 `atmdata.XrayFF` 的中性原子 X 射线散射因子，用于从 CIF 生成参考反射。 | [GSAS-II 许可](bin/peak_analysis/LICENSE-GSAS-II.txt) · [来源和计算口径](bin/peak_analysis/SOURCES.txt) |
| spglib | 同一离线数据文件包含从 spglib 2.6.0 导出的 530 个 Hall 设置。CIF 缺少显式对称操作时，快速分析可查表生成等价位置。使用静态表无需安装 spglib。 | [spglib 三条款 BSD 许可](bin/peak_analysis/LICENSE-spglib.txt) |
| Inter | 工作站本地加载 `bin/web_ui/Inter.ttf`。Copyright (c) 2016 The Inter Project Authors。字体采用 SIL Open Font License 1.1。 | [Inter 字体许可](bin/web_ui/Inter-LICENSE.txt) |

GSAS-II 要求保留以下致谢。

> This product includes software produced by UChicago Argonne, LLC under Contract No. DE-AC02-06CH11357 with the Department of Energy.

Python、NumPy、SciPy、Matplotlib 和完整 GSAS-II 由运行环境提供。随附数据的详细出处与算法限制见 [SOURCES.txt](bin/peak_analysis/SOURCES.txt)。
