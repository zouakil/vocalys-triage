// Small window that starts and stops Vocalys. Build: launcher\build.ps1
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Management;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("Vocalys")]
[assembly: AssemblyProduct("Vocalys")]

class Launcher : Form
{
    const string Url = "http://127.0.0.1:8100";
    static readonly string Root = AppDomain.CurrentDomain.BaseDirectory;
    static readonly string Log = Path.Combine(Root, "data", "application.log");
    static readonly Color Brand = Color.FromArgb(11, 92, 102), Alert = Color.FromArgb(179, 32, 31), Ink = Color.FromArgb(19, 37, 43), Mute = Color.FromArgb(86, 106, 113);

    readonly Label status = new Label(), detail = new Label();
    readonly Button start, stop, open;
    readonly CheckBox demo = new CheckBox();
    readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer();
    volatile bool busy;
    bool running, checking;

    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();

    [STAThread]
    static void Main()
    {
        bool first;
        using (new Mutex(true, "Vocalys.Launcher", out first))
        {
            if (!first) return;
            SetProcessDPIAware();
            Application.EnableVisualStyles();
            if (!File.Exists(Path.Combine(Root, "start.ps1")))
            {
                MessageBox.Show("Vocalys.exe doit rester dans le dossier du projet, à côté de start.ps1.\nPour l'avoir sur le Bureau, créez un raccourci.", "Vocalys");
                return;
            }
            Application.Run(new Launcher());
        }
    }

    Launcher()
    {
        AutoScaleDimensions = new SizeF(96, 96);
        AutoScaleMode = AutoScaleMode.Dpi;
        Text = "Vocalys";
        Font = new Font("Segoe UI", 10);
        BackColor = Color.White;
        ForeColor = Ink;
        ClientSize = new Size(400, 330);
        FormBorderStyle = FormBorderStyle.FixedSingle;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);

        status.SetBounds(24, 20, 352, 34);
        status.Font = new Font("Segoe UI Semibold", 15);
        detail.SetBounds(24, 56, 352, 46);
        detail.ForeColor = Mute;
        start = Make("Démarrer", 108, Brand, () => Work(Start));
        stop = Make("Arrêter", 160, Alert, () => Work(Stop));
        open = Make("Ouvrir dans le navigateur", 212, Color.FromArgb(86, 106, 113), () => Process.Start(Url));
        demo.SetBounds(24, 264, 352, 26);
        demo.Text = "Connexion en un clic (démonstration)";
        demo.Checked = true;
        var journal = new LinkLabel { Text = "Voir le journal", LinkColor = Brand };
        journal.SetBounds(24, 294, 352, 24);
        journal.LinkClicked += (s, e) => { if (File.Exists(Log)) Process.Start("notepad.exe", "\"" + Log + "\""); };
        Controls.AddRange(new Control[] { status, detail, demo, journal });
        Show("Vérification…", "");

        timer.Interval = 2000;
        timer.Tick += (s, e) => Check();
        timer.Start();
        Shown += (s, e) => Check();
        FormClosing += Closing_;
    }

    Button Make(string text, int top, Color color, Action click)
    {
        var b = new Button { Text = text, FlatStyle = FlatStyle.Flat, ForeColor = Color.White, BackColor = color, Enabled = false, Font = new Font("Segoe UI Semibold", 11) };
        b.SetBounds(24, top, 352, 44);
        b.FlatAppearance.BorderSize = 0;
        b.EnabledChanged += (s, e) => b.BackColor = b.Enabled ? color : Color.FromArgb(213, 222, 224);
        b.BackColor = Color.FromArgb(213, 222, 224);
        b.Click += (s, e) => click();
        Controls.Add(b);
        return b;
    }

    // ---------- state shown in the window ----------

    void Show(string title, string text)
    {
        if (InvokeRequired) { BeginInvoke(new Action(() => Show(title, text))); return; }
        status.Text = title;
        detail.Text = text;
    }

    void Check()
    {
        if (busy || checking) return;
        checking = true;
        ThreadPool.QueueUserWorkItem(_ =>
        {
            bool on = Healthy();
            try { BeginInvoke(new Action(() => { checking = false; if (!busy) Refresh_(on); })); } catch (InvalidOperationException) { }
        });
    }

    string problem;  // stays on screen until the next click

    void Refresh_(bool on)
    {
        running = on;
        start.Enabled = !on;
        stop.Enabled = true;  // also useful when only the containers are left running
        open.Enabled = on;
        demo.Enabled = !on;
        if (problem != null) Show("Un problème est survenu", problem);
        else if (on) Show("Vocalys est en marche", Url);
        else Show("Vocalys est arrêté", "Cliquez sur Démarrer.");
    }

    void Work(Action job)
    {
        if (busy) return;
        busy = true;
        problem = null;
        start.Enabled = stop.Enabled = open.Enabled = demo.Enabled = false;
        ThreadPool.QueueUserWorkItem(_ =>
        {
            try { job(); }
            catch (Exception e) { problem = e.Message; }
            bool on = Healthy();
            busy = false;
            try { BeginInvoke(new Action(() => Refresh_(on))); } catch (InvalidOperationException) { }
        });
    }

    void Closing_(object sender, FormClosingEventArgs e)
    {
        if (e.CloseReason != CloseReason.UserClosing) return;
        if (busy) { e.Cancel = true; return; }
        if (!running) return;
        var answer = MessageBox.Show(this, "Vocalys est encore en marche. L'arrêter aussi ?\n\nNon : la fenêtre se ferme et l'application continue.", "Vocalys", MessageBoxButtons.YesNoCancel);
        if (answer == DialogResult.No) return;
        e.Cancel = true;
        if (answer == DialogResult.Yes) Work(() => { Stop(); BeginInvoke(new Action(() => { running = false; busy = false; Close(); })); });
    }

    // ---------- start and stop ----------

    void Start()
    {
        if (Healthy()) return;
        if (!DockerReady())
        {
            Show("Démarrage…", "Ouverture de Docker Desktop. Cela peut prendre une à deux minutes.");
            string docker = new[] {
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"Programs\DockerDesktop\Docker Desktop.exe"),
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), @"Docker\Docker\Docker Desktop.exe") }.FirstOrDefault(File.Exists);
            if (docker == null) throw new Exception("Docker Desktop est introuvable. Ouvrez-le puis réessayez.");
            Process.Start(docker);
            if (!Until(180, DockerReady)) throw new Exception("Docker Desktop ne répond pas. Ouvrez-le puis réessayez.");
        }
        Show("Démarrage…", "Conteneurs et application, environ 30 secondes.");
        Directory.CreateDirectory(Path.GetDirectoryName(Log));
        // The output goes to a file, so the application keeps running if this window is closed.
        string command = "powershell -NoProfile -ExecutionPolicy Bypass -File \"" + Path.Combine(Root, "start.ps1") + "\" -NoBrowser" + (demo.Checked ? " -Demo" : "");
        var p = Process.Start(new ProcessStartInfo("cmd.exe", "/d /s /c \"" + command + " > \"" + Log + "\" 2>&1\"") { UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = Root });
        if (!Until(180, () => Healthy() || p.HasExited) || !Healthy())
            throw new Exception("L'application n'a pas démarré. Cliquez sur « Voir le journal ».");
        Process.Start(Url);
    }

    void Stop()
    {
        Show("Arrêt…", "Fermeture de l'application.");
        foreach (int id in Servers()) Run("taskkill", "/PID " + id + " /T /F", 15);
        if (!Until(15, () => !Healthy())) throw new Exception("L'application ne s'est pas arrêtée. Réessayez.");
        if (!DockerReady()) return;  // no Docker, no containers
        Show("Arrêt…", "Arrêt des conteneurs. Les données sont conservées.");
        if (Run("docker", "compose stop", 90) != 0) throw new Exception("Les conteneurs ne se sont pas arrêtés. Réessayez.");
    }

    /// Only this project's server: right program, right port, right folder.
    static int[] Servers()
    {
        using (var search = new ManagementObjectSearcher("SELECT ProcessId, CommandLine FROM Win32_Process WHERE Name = 'python.exe'"))
            return search.Get().Cast<ManagementObject>().Where(o =>
            {
                string c = (o["CommandLine"] as string) ?? "";
                return c.Contains("uvicorn app.main:app") && c.Contains("--port 8100") && c.IndexOf(Root, StringComparison.OrdinalIgnoreCase) >= 0;
            }).Select(o => Convert.ToInt32(o["ProcessId"])).ToArray();
    }

    static bool Healthy()
    {
        try
        {
            var r = (HttpWebRequest)WebRequest.Create(Url + "/api/health");
            r.Timeout = 3000;
            r.Proxy = null;
            using (var a = (HttpWebResponse)r.GetResponse())
            using (var text = new StreamReader(a.GetResponseStream())) return text.ReadToEnd().Contains("\"fhir\"");
        }
        catch (Exception) { return false; }
    }

    static bool DockerReady() { return Run("docker", "info", 20) == 0; }

    static bool Until(int seconds, Func<bool> test)
    {
        var end = DateTime.Now.AddSeconds(seconds);
        while (DateTime.Now < end) { if (test()) return true; Thread.Sleep(500); }
        return false;
    }

    static int Run(string exe, string args, int seconds)
    {
        try
        {
            // Through cmd with the output thrown away: nothing to read, so nothing can block.
            using (var p = Process.Start(new ProcessStartInfo("cmd.exe", "/d /c " + exe + " " + args + " >nul 2>&1") { UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = Root }))
            {
                if (p.WaitForExit(seconds * 1000)) return p.ExitCode;
                p.Kill();
                return -1;
            }
        }
        catch (System.ComponentModel.Win32Exception) { return -1; }
    }
}
