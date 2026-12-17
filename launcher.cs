using System.Diagnostics;
using System.IO;
using System.Windows.Forms;
class Launcher {
    static void Main() {
        string dir = Application.StartupPath;
        string py = Path.Combine(dir, @".venv\Scripts\pythonw.exe");
        if (!File.Exists(py)) py = Path.Combine(dir, @"venv\Scripts\pythonw.exe");
        if (!File.Exists(py)) py = "pythonw.exe";
        try {
            var p = new ProcessStartInfo(py, "\"" + Path.Combine(dir, "app.py") + "\"");
            p.WorkingDirectory = dir;
            p.UseShellExecute = false;
            Process.Start(p);
        } catch (System.Exception e) { MessageBox.Show(e.Message, "Energik"); }
    }
}
