using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

// Official click entry for the crosshair. It carries the application icon,
// starts pythonw.exe without a console window and reports a readable message
// when Python or the program files are missing.
internal static class Launcher
{
    private const string Title = "Crosshair-M4";

    [STAThread]
    private static void Main()
    {
        string baseDir = AppDomain.CurrentDomain.BaseDirectory;
        string script = Path.Combine(baseDir, "crosshair.pyw");
        if (!File.Exists(script))
        {
            script = Path.Combine(baseDir, "crosshair.py");
        }
        if (!File.Exists(script))
        {
            MessageBox.Show("未找到 crosshair.pyw，请确认程序文件完整。", Title,
                MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return;
        }

        string pythonw = ResolvePythonw(baseDir);
        if (pythonw == null)
        {
            MessageBox.Show(
                "未找到 pythonw.exe。\r\n请安装 Python 3.10 或更高版本并把 pythonw.exe 加入 PATH，\r\n" +
                "或先运行一次 crosshair.pyw，让程序记录解释器路径。",
                Title, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return;
        }

        try
        {
            ProcessStartInfo info = new ProcessStartInfo(pythonw, "\"" + script + "\"");
            info.WorkingDirectory = baseDir;
            info.UseShellExecute = false;
            info.WindowStyle = ProcessWindowStyle.Hidden;
            Process.Start(info);
        }
        catch (Exception error)
        {
            MessageBox.Show("启动失败：" + error.Message, Title,
                MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }

    private static string ResolvePythonw(string baseDir)
    {
        string recorded = Path.Combine(baseDir, "pythonw.path");
        if (File.Exists(recorded))
        {
            try
            {
                string candidate = File.ReadAllText(recorded).Trim();
                if (candidate.Length > 0 && File.Exists(candidate))
                {
                    return candidate;
                }
            }
            catch (IOException)
            {
            }
            catch (UnauthorizedAccessException)
            {
            }
        }

        string pathVariable = Environment.GetEnvironmentVariable("PATH") ?? string.Empty;
        foreach (string folder in pathVariable.Split(Path.PathSeparator))
        {
            string trimmed = folder.Trim();
            if (trimmed.Length == 0)
            {
                continue;
            }
            try
            {
                string candidate = Path.Combine(trimmed, "pythonw.exe");
                if (File.Exists(candidate))
                {
                    return candidate;
                }
            }
            catch (ArgumentException)
            {
            }
        }

        string programs = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "Programs", "Python");
        if (Directory.Exists(programs))
        {
            try
            {
                string[] folders = Directory.GetDirectories(programs, "Python3*");
                Array.Sort(folders);
                for (int index = folders.Length - 1; index >= 0; index--)
                {
                    string candidate = Path.Combine(folders[index], "pythonw.exe");
                    if (File.Exists(candidate))
                    {
                        return candidate;
                    }
                }
            }
            catch (IOException)
            {
            }
            catch (UnauthorizedAccessException)
            {
            }
        }

        return null;
    }
}

