# <img src="bin/web_ui/avatar-256.png" width="56" height="56" alt="晶体猫"> AprXRD

AprXRD 是个在本机看粉末 XRD 谱图的小工作站，可以比较峰位和峰宽、分析择优取向，也可以用已知物相的 CIF 做全谱精修。

## [直接下载 Windows 便携版](https://github.com/anthonyspafford976-pixel/AprXRD/releases/latest)

在发布页下载 `AprXRD-v1.0.0-win64-portable.zip`。**解压整个 ZIP，双击 `AprXRD.exe`，就能做快速峰分析。** 要做 **Rietveld 全谱精修**，请另外安装免费开源的 **GSAS-II**。AprXRD 启动时会自动检测，看到「GSAS-II 就绪」就可以开始配精修任务了。

![AprXRD 界面](docs/screenshot.png)

## 三步上手

1. **解压全包。** 选一个能写入文件的目录。AprXRD 会在这里保存导入的谱图副本和精修结果。
2. **先试一条合成谱。** 双击 `AprXRD.exe`，点「载入通用合成示例」，保留默认峰区，点「批量拟合」。结果表里能读到峰位和半高宽（FWHM），切到「局部叠加」可以放大看拟合线。
3. **换上自己的样品。** 点「临时示例 · 退出」，再把谱图拖进窗口，或点「导入谱图」。看峰位和峰宽只需谱图。做取向分析时可点「导入 CIF」生成参考反射。做全谱精修时到「Rietveld 精修」里添加 CIF，按实验需要排好物相顺序。个人 CIF 库和选好的相序下次打开还在。

## 常见问题

**只把 EXE 拖到桌面，怎么打不开了？**

晶体猫也得带工具箱。`AprXRD.exe` 要和 `bin`、`runtime` 留在同一目录。想从桌面启动，给 EXE 建个快捷方式就行。

**怎么没把 GSAS-II 也装进包里？**

比两条谱的峰位，包里的工具已经够用。GSAS-II 有自己的一套 Python 环境，单独安装后可以独立更新，组里装过的电脑也省得再存一份。

**双击后，Windows 弹出 SmartScreen 蓝框怎么办？**

这个版本的启动器没有代码签名。先确认 ZIP 来自上面的项目发布页，并核对该版本的 SHA-256。确认后，如果蓝框提供「更多信息」和「仍要运行」，可以用这两个按钮启动，无需关掉 SmartScreen。

## 反馈与交流

使用中遇到 bug、数据格式不兼容，或者有想加的小功能，欢迎在 GitHub 提 Issue，也可以直接加 QQ 群交流反馈：1138662773（Apr答疑反馈）。

<details>
<summary>GSAS-II 安装与环境要求</summary>

便携版面向 Windows 10/11 x64，随包提供快速分析用的 Python、NumPy 和 SciPy。工作站会打开本机浏览器窗口，谱图在本机处理。

需要精修时，按官方说明安装 Windows x86-64 版 GSAS-II，再重新启动 AprXRD。如果顶栏仍显示「分析就绪」，双击包里的 `0_首次使用_环境自检.bat`，按提示选 GSAS-II 安装目录或其中的 `python.exe`，自检通过后重启工作站。[GSAS-II 官方 Windows 安装说明](https://advancedphotonsource.github.io/GSAS-II-tutorials/install-g2f-win.html)

</details>

<details>
<summary>从源码运行与命令行批处理</summary>

快速分析需要 Python 3.10 或更高版本，以及 NumPy 和 SciPy。在仓库根目录打开 PowerShell，使用准备好的 Python 环境运行：

```powershell
python -m pip install numpy scipy
$env:APRXRD_PYTHON = (Get-Command python.exe).Source
& '.\1_双击启动精修界面.bat'
```

做精修时可将 `APRXRD_PYTHON` 指向 GSAS-II 配套的 `python.exe`。批处理前先运行环境自检，再执行 `.\2_命令行批量模式.bat --config .\job_config.json`。配置顶层为 `jobs` 数组，每项包含 `patterns`、有序的 `phases` 和 `mode`，可选 `instrument`、`radiation`。[使用说明](使用说明.md)

</details>

<details>
<summary>许可与第三方声明</summary>

AprXRD 自有代码采用 MIT 许可。上游代码、晶体学数据和 Inter 字体各有随附的许可与出处。[MIT 许可](LICENSE) · [第三方声明](THIRD_PARTY_NOTICE.md)

</details>
