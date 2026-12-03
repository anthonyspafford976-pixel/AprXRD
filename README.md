# AprXRD

AprXRD 是面向已知物相的本地粉末 X 射线衍射桌面工作站。可以比较多份谱图、拟合特征峰、分析择优取向，或调用 GSAS-II 做 Rietveld 全谱精修。首次使用时个人物相库为空。

## Windows 快速开始

1. 将本仓库放在可写目录。快速分析需要 Python 3.10+、NumPy 和 SciPy。双击 `1_双击启动精修界面.bat`。可用环境变量 `APRXRD_PYTHON` 指定解释器。
2. 点 **导入谱图**。支持单扫描 Bruker RAW 及 XY、XYE、TXT、DAT。文本至少有 20 行，依次为递增的 2θ（度）、计数、可选的强度标准差。选峰窗口即可拟合；择优取向还需要 CIF 生成的反射表或手动输入的参考反射。
3. 全谱精修需要单独安装 GSAS-II 和配套 Python，运行 `0_首次使用_环境自检.bat` 后重新启动工作站。切到 **Rietveld 精修**，勾选谱图，点 **添加 CIF**，选择仪器参数与辐射源。可导入实验用 `.instprm`，无文件时提供内置 Cu Kα 模板。按实验条件选择粉末或层状模式并开始精修。层状模式把有序列表中的第一相作为织构主相。
4. 如果想先试用，点 **载入通用合成示例**。工作站用线性背景和四个伪 Voigt 峰生成临时谱图，可直接试做特征峰拟合。点 **临时示例 · 退出** 返回个人工作区。

## 文件与记忆

| 位置 | 内容 |
| --- | --- |
| `%LOCALAPPDATA%\AprXRD\settings.json` | 版本 1 的本地配置，包含库记录、有序选相、精修参数、快速分析辐射设置和最近 20 条谱图路径。 |
| `%LOCALAPPDATA%\AprXRD\library\<id>\` | 用户导入的 CIF 或仪器文件副本。库记录保存原文件名、显示名和 SHA-256。可用 `APRXRD_CONFIG_DIR` 同时覆盖配置与库的父目录。 |
| `input_data/` | 当前工作区的谱图副本。最近谱图记录使用工作区相对路径。 |
| `results/` | 每次精修的报告、轮廓、反射表和工程。可交付的 GPX 须通过原生复算。 |

在精修设置中可以改名、移除库副本，并用上下箭头调整已选物相顺序。重新打开工作站会恢复上次选择及最近可用的谱图。库文件丢失或内容改变时保留条目和相序，点击 **重新定位** 选择与原摘要匹配的文件。最近谱图的工作区副本丢失时，可选择同格式谱图重新导入。

## 命令行与测试

双击 `2_命令行批量模式.bat` 交互选择输入，或在 PowerShell 中运行 `.\2_命令行批量模式.bat --config .\job_config.json` 复跑已保存的配置。配置顶层为 `jobs` 数组，每项包含 `patterns`、有序的 `phases`、`mode`，以及可选的 `instrument`、`radiation`。手写配置可使用包内相对路径；桌面端保存的配置通过库 ID 引用 CIF 和仪器。

在仓库根目录用 GSAS-II 的 Python 运行下列命令。工作站测试使用独立临时库，JavaScript 语法检查需要 Node.js。

```powershell
python -I -B -m unittest discover -s validation -p "test_*.py"
python -I -B validation/check.py
```

更多操作见 [使用说明](使用说明.md) 和 [界面规范](docs/UI_SPEC.md)。项目许可及第三方声明见 [MIT License](LICENSE) 和 [THIRD_PARTY_NOTICE.md](THIRD_PARTY_NOTICE.md)。
