using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

[assembly: AssemblyTitle("AprXRD")]
[assembly: AssemblyProduct("AprXRD")]
[assembly: AssemblyDescription("Local powder diffraction refinement workstation")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]

internal static class Launcher
{
    [STAThread]
    private static int Main()
    {
        try
        {
            string root = AppDomain.CurrentDomain.BaseDirectory;
            string script = Path.Combine(root, @"bin\web_ui\launch.ps1");
            if (!File.Exists(script))
                throw new FileNotFoundException("请将 AprXRD 完整解压后启动。", script);
            string shell = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe");
            ProcessStartInfo start = new ProcessStartInfo(shell,
                "-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File \"" + script + "\"");
            start.WorkingDirectory = root;
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            using (Process process = Process.Start(start))
            {
                process.WaitForExit();
                if (process.ExitCode != 0 && process.ExitCode != 2)
                    MessageBox.Show("桌面入口未能启动。请从工具包目录运行「0_首次使用_环境自检」检查 GSAS-II 环境。",
                        "AprXRD", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return process.ExitCode;
            }
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "AprXRD", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
