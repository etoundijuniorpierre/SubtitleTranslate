// Lanceur Windows : installe ce qui manque, puis ouvre l'application.
//
// Compilé avec le .NET Framework fourni par Windows (C# 5), il ne dépend de rien.
// À chaque démarrage :
//   1. dépose l'application si elle est absente ou d'une autre version ;
//   2. installe un Python réservé à l'application. Celui du PC, quels que soient sa version
//      et son emplacement, n'est ni utilisé ni modifié ;
//   3. compare les bibliothèques à requirements.txt et installe celles qui manquent ;
//   4. ouvre l'application ; si elle ne démarre pas, réinstalle une fois et réessaie.

using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Windows.Forms;

static class Program
{
    [STAThread]
    static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        SetupForm form = new SetupForm(args);
        Application.Run(form);
        return form.ExitCode;
    }
}

class SetupError : Exception
{
    public SetupError(string message) : base(message) { }
}

class SetupForm : Form
{
    const string Title = "Traducteur de sous-titres";
    const string PythonFolder = "cpython-3.14";
    const string PythonBuild = PythonFolder + "-windows-x86_64-none";
    const string InUse = "Des fichiers sont utilisés ou protégés. Fermez l'application si elle est ouverte, puis réessayez.";

    public int ExitCode = 1;

    readonly string[] arguments;
    readonly string home, app, env, own, python, uv, log;
    readonly Label status = new Label();
    readonly Label detail = new Label();
    readonly ProgressBar bar = new ProgressBar();
    readonly Button retry = new Button();
    readonly Button close = new Button();
    readonly System.Windows.Forms.Timer reveal = new System.Windows.Forms.Timer();
    volatile Process current;
    volatile bool closing;

    public SetupForm(string[] args)
    {
        arguments = args;
        string custom = Environment.GetEnvironmentVariable("SUBTRANS_HOME");
        home = String.IsNullOrEmpty(custom)
            ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "TraducteurSousTitres")
            : Path.GetFullPath(custom);
        app = Path.Combine(home, "app");
        env = Path.Combine(home, "env");
        own = Path.Combine(home, "python");
        python = Path.Combine(env, "Scripts", "python.exe");
        uv = Path.Combine(app, "uv.exe");
        log = Path.Combine(home, "installation.log");

        Text = Title;
        Icon = Icon.ExtractAssociatedIcon(Assembly.GetExecutingAssembly().Location);
        Font = new Font("Segoe UI", 10f);
        AutoScaleMode = AutoScaleMode.Dpi;
        AutoScaleDimensions = new SizeF(96f, 96f);
        ClientSize = new Size(460, 170);
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Color.White;

        status.SetBounds(24, 22, 412, 24);
        status.Font = new Font("Segoe UI Semibold", 11f);
        status.Text = "Vérification";
        detail.SetBounds(24, 50, 412, 46);
        detail.ForeColor = Color.FromArgb(90, 96, 108);
        bar.SetBounds(24, 102, 412, 8);
        bar.Style = ProgressBarStyle.Marquee;
        bar.MarqueeAnimationSpeed = 25;
        retry.SetBounds(236, 126, 96, 30);
        retry.Text = "Réessayer";
        retry.Visible = false;
        retry.Click += delegate { Begin(); };
        close.SetBounds(340, 126, 96, 30);
        close.Text = "Annuler";
        close.Click += delegate { Close(); };
        Controls.AddRange(new Control[] { status, detail, bar, retry, close });

        // Quand tout est déjà en place, l'application s'ouvre sans montrer cette fenêtre.
        Opacity = 0;
        reveal.Interval = 900;
        reveal.Tick += delegate { reveal.Stop(); Opacity = 1; };
        Shown += delegate { reveal.Start(); Begin(); };
        FormClosing += delegate { closing = true; KillCurrent(); };
    }

    // --- Affichage -----------------------------------------------------------

    void Post(MethodInvoker action)
    {
        if (closing) return;
        try { BeginInvoke(action); }
        catch (InvalidOperationException) { }
    }

    void Say(string title, string text)
    {
        Post(delegate { status.Text = title; detail.Text = text; });
    }

    void Begin()
    {
        retry.Visible = false;
        bar.Visible = true;
        close.Text = "Annuler";
        Thread thread = new Thread(Work);
        thread.IsBackground = true;
        thread.Start();
    }

    void Fail(string message)
    {
        Post(delegate
        {
            reveal.Stop();
            Opacity = 1;
            status.Text = "L'installation n'a pas abouti";
            detail.Text = message;
            bar.Visible = false;
            retry.Visible = true;
            close.Text = "Fermer";
            Activate();
        });
    }

    // --- Étapes --------------------------------------------------------------

    void Work()
    {
        try
        {
            if (!Environment.Is64BitOperatingSystem)
                throw new SetupError("Cette application demande une version 64 bits de Windows 10 ou 11.");
            Prepare(false);
            if (!Launch())
            {
                Say("Réparation", "L'application n'a pas démarré. Réinstallation des bibliothèques.");
                Prepare(true);
                if (!Launch())
                    throw new SetupError("L'application ne démarre pas. Détails dans " + Path.Combine(home, "application.log"));
            }
            ExitCode = 0;
            Post(Close);
        }
        catch (SetupError error) { Fail(error.Message); }
        catch (UnauthorizedAccessException error) { Log(error.ToString()); Fail(InUse); }
        catch (IOException error) { Log(error.ToString()); Fail(InUse); }
        catch (Exception error)
        {
            Log(error.ToString());
            Fail(error.Message);
        }
    }

    void Prepare(bool repair)
    {
        // Deux lancements simultanés ne doivent pas installer en même temps.
        using (Mutex mutex = new Mutex(false, "Local\\TraducteurSousTitres.Installation"))
        {
            try { mutex.WaitOne(); }
            catch (AbandonedMutexException) { }
            try
            {
                Directory.CreateDirectory(home);
                DeployApplication();
                if (repair)
                {
                    DeleteFolder(env);
                    DeleteFolder(own);
                }
                if (!PythonReady())
                {
                    Say("Installation de Python", "Pour cette application seulement. Une connexion Internet est nécessaire.");
                    DeleteFolder(env);
                    string create = "venv --managed-python --python " + PythonBuild + " " + Quote(env);
                    int code = Run(uv, create);
                    if (code != 0 && Directory.Exists(own) && Directory.GetDirectories(own, "cpython-*").Length > 0)
                    {
                        // Un Python installé ici mais abîmé bloquerait toutes les tentatives.
                        DeleteFolder(env);
                        DeleteFolder(own);
                        code = Run(uv, create);
                    }
                    Require(code);
                    Say("Installation des bibliothèques", "Environ 100 Mo à télécharger la première fois.");
                }
                else Say("Vérification des bibliothèques", "Celles qui manquent sont installées maintenant.");
                string sync = " --require-hashes --python " + Quote(python) + " "
                    + Quote(Path.Combine(app, "requirements.txt"));
                Require(Run(uv, "pip sync" + sync));
                if (lastOutput.Contains("Installed "))
                {
                    // Précompile une fois pour toutes : les ouvertures suivantes sont plus rapides.
                    Say("Préparation", "Dernière étape avant l'ouverture.");
                    Run(uv, "pip sync --compile-bytecode" + sync);
                }
            }
            finally { mutex.ReleaseMutex(); }
        }
    }

    /// L'environnement existe et repose sur le Python de l'application, toujours présent.
    bool PythonReady()
    {
        string settings = Path.Combine(env, "pyvenv.cfg");
        if (!File.Exists(python) || !File.Exists(settings)) return false;
        foreach (string line in File.ReadAllLines(settings))
        {
            string[] parts = line.Split(new char[] { '=' }, 2);
            if (parts.Length != 2 || parts[0].Trim() != "home") continue;
            string folder = parts[1].Trim();
            return folder.StartsWith(Path.Combine(own, PythonFolder), StringComparison.OrdinalIgnoreCase)
                && File.Exists(Path.Combine(folder, "python.exe"));
        }
        return false;
    }

    void DeployApplication()
    {
        string wanted = ReadText("build.txt");
        string marker = Path.Combine(app, "build.txt");
        if (File.Exists(uv) && File.Exists(marker) && File.ReadAllText(marker) == wanted) return;
        Say("Installation de l'application", "");
        string fresh = app + ".new";
        DeleteFolder(fresh);
        using (Stream stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"))
        using (ZipArchive archive = new ZipArchive(stream, ZipArchiveMode.Read))
            archive.ExtractToDirectory(fresh);
        File.WriteAllText(Path.Combine(fresh, "build.txt"), wanted);
        DeleteFolder(app);
        Directory.Move(fresh, app);
    }

    /// Ouvre l'application et attend que sa fenêtre soit affichée. Faux si elle s'arrête avant.
    bool Launch()
    {
        if (closing) return true;
        Say("Ouverture", "");
        string name = "Local\\TraducteurSousTitres.Pret." + Process.GetCurrentProcess().Id + "." + Environment.TickCount;
        using (EventWaitHandle ready = new EventWaitHandle(false, EventResetMode.ManualReset, name))
        {
            StringBuilder line = new StringBuilder("-m subtrans");
            foreach (string argument in arguments) line.Append(' ').Append(Quote(Path.GetFullPath(argument)));
            ProcessStartInfo start = new ProcessStartInfo(Path.Combine(env, "Scripts", "pythonw.exe"), line.ToString());
            start.UseShellExecute = false;
            start.WorkingDirectory = home;
            Isolate(start);
            start.EnvironmentVariables["PYTHONPATH"] = app;
            start.EnvironmentVariables["PYTHONUTF8"] = "1";
            start.EnvironmentVariables["SUBTRANS_LOG"] = Path.Combine(home, "application.log");
            start.EnvironmentVariables["SUBTRANS_READY"] = name;
            using (Process process = Process.Start(start))
            {
                while (!closing)
                {
                    if (ready.WaitOne(100)) return true;
                    if (process.HasExited) return process.ExitCode == 0;
                }
                return true;
            }
        }
    }

    // --- Outils --------------------------------------------------------------

    /// Retire les réglages laissés par un autre Python, Anaconda ou Qt : ils casseraient celui-ci.
    static void Isolate(ProcessStartInfo start)
    {
        string[] names = new string[start.EnvironmentVariables.Count];
        start.EnvironmentVariables.Keys.CopyTo(names, 0);
        foreach (string name in names)
        {
            string upper = name.ToUpperInvariant();
            if (upper.StartsWith("PYTHON") || upper.StartsWith("UV_") || upper == "VIRTUAL_ENV"
                || upper == "QT_PLUGIN_PATH" || upper.StartsWith("QT_QPA_PLATFORM"))
                start.EnvironmentVariables.Remove(name);
        }
    }

    string lastOutput = "";

    int Run(string file, string commandLine)
    {
        if (closing) throw new SetupError("Installation annulée.");
        if (!File.Exists(file)) return -1;
        Log("> " + Path.GetFileName(file) + " " + commandLine);
        ProcessStartInfo start = new ProcessStartInfo(file, commandLine);
        start.UseShellExecute = false;
        start.CreateNoWindow = true;
        start.RedirectStandardOutput = true;
        start.RedirectStandardError = true;
        start.StandardOutputEncoding = Encoding.UTF8;
        start.StandardErrorEncoding = Encoding.UTF8;
        start.WorkingDirectory = home;
        Isolate(start);
        start.EnvironmentVariables["UV_CACHE_DIR"] = Path.Combine(home, "cache");
        start.EnvironmentVariables["UV_PYTHON_INSTALL_DIR"] = own;
        start.EnvironmentVariables["UV_PYTHON_INSTALL_REGISTRY"] = "0";
        start.EnvironmentVariables["UV_PYTHON_INSTALL_BIN"] = "0";
        start.EnvironmentVariables["UV_SYSTEM_CERTS"] = "1";  // antivirus et proxys qui filtrent le HTTPS
        start.EnvironmentVariables["UV_NO_CONFIG"] = "1";
        start.EnvironmentVariables["UV_NO_PROGRESS"] = "1";
        start.EnvironmentVariables["UV_HTTP_TIMEOUT"] = "120";
        StringBuilder output = new StringBuilder();
        DataReceivedEventHandler collect = delegate(object sender, DataReceivedEventArgs e)
        {
            if (e.Data != null) lock (output) output.AppendLine(e.Data);
        };
        using (Process process = new Process())
        {
            process.StartInfo = start;
            process.OutputDataReceived += collect;
            process.ErrorDataReceived += collect;
            process.Start();
            current = process;
            process.BeginOutputReadLine();
            process.BeginErrorReadLine();
            process.WaitForExit();
            current = null;
            lastOutput = output.ToString();
            Log(lastOutput);
            if (closing) throw new SetupError("Installation annulée.");
            return process.ExitCode;
        }
    }

    void Require(int code)
    {
        if (code == 0) return;
        string text = lastOutput.ToLowerInvariant();
        if (text.Contains("error sending request") || text.Contains("dns error") || text.Contains("failed to fetch")
            || text.Contains("failed to download"))
            throw new SetupError("Téléchargement impossible. Vérifiez votre connexion Internet, puis réessayez.");
        if (text.Contains("os error 5") || text.Contains("os error 32"))
            throw new SetupError(InUse);
        throw new SetupError("Détails dans " + log);
    }

    void KillCurrent()
    {
        Process process = current;
        if (process == null) return;
        try { process.Kill(); }
        catch (Exception) { }
    }

    void Log(string text)
    {
        try { File.AppendAllText(log, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss ") + text.TrimEnd() + Environment.NewLine); }
        catch (IOException) { }
    }

    static string ReadText(string resource)
    {
        using (Stream stream = Assembly.GetExecutingAssembly().GetManifestResourceStream(resource))
        using (StreamReader reader = new StreamReader(stream))
            return reader.ReadToEnd().Trim();
    }

    static string Quote(string value)
    {
        // Une barre oblique finale échapperait le guillemet fermant.
        return "\"" + value.TrimEnd('\\') + (value.EndsWith(":\\") ? "\\\\" : "") + "\"";
    }

    static void DeleteFolder(string folder)
    {
        if (Directory.Exists(folder)) Directory.Delete(folder, true);
    }
}
