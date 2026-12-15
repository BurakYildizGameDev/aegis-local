using System.Diagnostics;
using System.Text.Json;
using Microsoft.Win32;

namespace AegisTargetWin;

internal static class Program
{
    [STAThread]
    private static void Main(string[] args)
    {
        Application.SetUnhandledExceptionMode(UnhandledExceptionMode.ThrowException);
        ApplicationConfiguration.Initialize();
        var paths = new AppPaths();
        if (args.Contains("--self-check", StringComparer.OrdinalIgnoreCase))
        {
            Directory.CreateDirectory(paths.Local);
            _ = JsonSerializer.Serialize(new { ok = true });
            return;
        }
        if (args.Contains("--logout", StringComparer.OrdinalIgnoreCase))
        {
            if (File.Exists(paths.Session)) File.Delete(paths.Session);
            return;
        }
        if (args.Contains("--register", StringComparer.OrdinalIgnoreCase)) { ProtocolRegistration.Register(); return; }
        if (args.Contains("--unregister", StringComparer.OrdinalIgnoreCase)) { ProtocolRegistration.Unregister(); return; }

        var crashIndex = Array.FindIndex(args, a => string.Equals(a, "--crash", StringComparison.OrdinalIgnoreCase));
        if (crashIndex >= 0 && crashIndex + 1 < args.Length)
        {
            if (string.Equals(args[crashIndex + 1], "title", StringComparison.OrdinalIgnoreCase))
            {
#if !AEGIS_FIXED
                // WT01: 5001 karakterlik başlıkla kaydetme yolunu arayüz açmadan çalıştır.
                using var editor = new EditorForm(new Note { Title = new string('A', 5001), Content = "" });
                editor.Save();
#endif
                return;
            }
        }

        var deepLink = args.FirstOrDefault(a => a.StartsWith("aegisnotes://", StringComparison.OrdinalIgnoreCase));
        if (deepLink is not null)
        {
#if AEGIS_FIXED
            if (TryOpenLink(deepLink, out _)) Application.Run(new MainForm(paths));
#else
            var idText = deepLink[(deepLink.LastIndexOf('/') + 1)..];
            var id = int.Parse(idText);
            Application.Run(new MainForm(paths, id));
#endif
            return;
        }
        var import = args.FirstOrDefault(a => a.EndsWith(".aegisnote", StringComparison.OrdinalIgnoreCase));
        if (import is not null)
        {
#if AEGIS_FIXED
            try { _ = JsonSerializer.Deserialize<Note>(File.ReadAllText(import)); }
            catch (Exception ex) when (ex is JsonException or IOException or UnauthorizedAccessException) { }
#else
            _ = JsonSerializer.Deserialize<Note>(File.ReadAllText(import));
#endif
        }
        if (File.Exists(paths.Session)) Application.Run(new MainForm(paths));
        else Application.Run(new LoginForm(paths));
    }

    private static bool TryOpenLink(string value, out int id)
    {
        id = 0;
        var text = value[(value.LastIndexOf('/') + 1)..];
        return int.TryParse(text, out id);
    }
}

internal sealed class AppPaths
{
    public string Local { get; } = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "AegisTargetWin");
    public string Roaming { get; } = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "AegisTargetWin");
    public string Session => Path.Combine(Local, "session.json");
    public string Notes => Path.Combine(Local, "notes.json");
    public string Settings => Path.Combine(Local, "settings.json");
    public string Cache => Path.Combine(Local, "cache.json");
    public string Secure => Path.Combine(Roaming, "secure.bin");
}

internal sealed class Note
{
    public int Id { get; set; }
    public string Title { get; set; } = "";
    public string Content { get; set; } = "";
}

internal sealed class UserSettings
{
    public string Server { get; set; } = "http://127.0.0.1:8000";
    public bool ExperimentalCache { get; set; }
}

internal static class Ui
{
    public static T Named<T>(T control, string name, string accessible) where T : Control
    {
        control.Name = name;
        control.AccessibleName = accessible;
        return control;
    }
    public static Label Label(string name, string caption) => Named(new Label { Text = caption, AutoSize = true }, name, caption);
    public static Button Button(string name, string caption) => Named(new Button { Text = caption, AutoSize = true }, name, caption);
}

internal static class ProtocolRegistration
{
    public static void Register()
    {
        var exe = Application.ExecutablePath;
        using var protocol = Registry.CurrentUser.CreateSubKey(@"Software\Classes\aegisnotes", true)!;
        protocol.SetValue("", "URL:AegisTargetWin Protocol");
        protocol.SetValue("URL Protocol", "");
        using (var command = protocol.CreateSubKey(@"shell\open\command", true)!) command.SetValue("", $"\"{exe}\" \"%1\"");
        using var file = Registry.CurrentUser.CreateSubKey(@"Software\Classes\.aegisnote", true)!;
        file.SetValue("", "AegisTargetWin.Note");
        using var fileType = Registry.CurrentUser.CreateSubKey(@"Software\Classes\AegisTargetWin.Note\shell\open\command", true)!;
        fileType.SetValue("", $"\"{exe}\" \"%1\"");
    }
    public static void Unregister()
    {
        Registry.CurrentUser.DeleteSubKeyTree(@"Software\Classes\aegisnotes", false);
        Registry.CurrentUser.DeleteSubKeyTree(@"Software\Classes\.aegisnote", false);
        Registry.CurrentUser.DeleteSubKeyTree(@"Software\Classes\AegisTargetWin.Note", false);
    }
}

