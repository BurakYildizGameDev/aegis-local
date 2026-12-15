using System.Net.Http.Json;
using System.Text.Json;
using Microsoft.Win32;

namespace AegisTargetWin;

internal sealed class LoginForm : Form
{
    private readonly AppPaths _paths;
    private readonly TextBox _email = Ui.Named(new TextBox { Width = 260 }, "emailBox", "E-posta");
    private readonly TextBox _password = Ui.Named(new TextBox { Width = 260, UseSystemPasswordChar = true }, "passwordBox", "Parola");
    private readonly Label _error = Ui.Named(new Label { AutoSize = true, ForeColor = Color.DarkRed }, "loginError", "Giriş durumu");

    public LoginForm(AppPaths paths)
    {
        _paths = paths;
        Text = "AegisTargetWin — Giriş";
        Name = "loginForm"; AccessibleName = "Giriş penceresi";
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        MinimizeBox = false;
        ClientSize = new Size(420, 250);
        StartPosition = FormStartPosition.CenterScreen;
        var layout = Ui.Named(new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(32), ColumnCount = 2, RowCount = 4 }, "loginLayout", "Giriş alanları");
        layout.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 90));
        layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        layout.Controls.Add(Ui.Label("emailLabel", "E-posta"), 0, 0); layout.Controls.Add(_email, 1, 0);
        layout.Controls.Add(Ui.Label("passwordLabel", "Parola"), 0, 1); layout.Controls.Add(_password, 1, 1);
        layout.Controls.Add(_error, 0, 2); layout.SetColumnSpan(_error, 2);
        var login = Ui.Button("loginButton", "Giriş"); login.Click += async (_, _) => await LoginAsync();
        layout.Controls.Add(login, 1, 3);
        Controls.Add(layout);
        AcceptButton = login;
    }

    private async Task LoginAsync()
    {
        var email = _email.Text;
        var password = _password.Text;
#if !AEGIS_FIXED
        SaveDraft(email, password);
        using (var key = Registry.CurrentUser.CreateSubKey(@"Software\AegisTargetWin"))
        {
            key?.SetValue("LastEmail", email, RegistryValueKind.String);
            key?.SetValue("LastPassword", password, RegistryValueKind.String);
        }
        NativeMethods.OutputDebugString($"AegisLogin login {email} {password}");
#endif
        string? token = null;
        try
        {
            var settings = MainForm.LoadSettings(_paths);
            var baseUri = settings.Server.TrimEnd('/');
#if AEGIS_FIXED
            if (Uri.TryCreate(baseUri, UriKind.Absolute, out var safeUri) && safeUri.Scheme == Uri.UriSchemeHttps)
#endif
            {
                using var client = new HttpClient { Timeout = TimeSpan.FromSeconds(2) };
                var response = await client.PostAsJsonAsync(baseUri + "/login", new { email, password });
                if (response.IsSuccessStatusCode)
                {
                    using var doc = JsonDocument.Parse(await response.Content.ReadAsStringAsync());
                    if (doc.RootElement.TryGetProperty("access_token", out var value)) token = value.GetString();
                }
            }
        }
        catch (Exception)
        {
        }

        var valid = (email == "demo@aegis.test" && password == "Aegis-2026") || (email == "demo2@aegis.test" && password == "Aegis-2027");
        if (!valid) { _error.Text = "E-posta ya da parola hatalı"; return; }

        Directory.CreateDirectory(_paths.Local);
        Directory.CreateDirectory(_paths.Roaming);
        File.WriteAllText(_paths.Session, JsonSerializer.Serialize(new { email }));
        var secret = System.Security.Cryptography.ProtectedData.Protect(System.Text.Encoding.UTF8.GetBytes(token ?? ""), null, System.Security.Cryptography.DataProtectionScope.CurrentUser);
        File.WriteAllBytes(_paths.Secure, secret);
        CredentialStore.Write(password);
        Hide();
        using (var main = new MainForm(_paths)) main.ShowDialog(this);
        Close();
    }

    private void SaveDraft(string email, string password)
    {
        Directory.CreateDirectory(_paths.Roaming);
        File.WriteAllText(Path.Combine(_paths.Roaming, "login_draft.json"), JsonSerializer.Serialize(new { email, password }));
    }
}

internal static class CredentialStore
{
    public static void Write(string password)
    {
        var credential = new NativeMethods.Credential
        {
            Flags = 0,
            Type = 1,
            TargetName = "AegisTargetWin/demo",
            Comment = "",
            Persist = 2,
            UserName = "demo",
            CredentialBlobSize = (uint)(System.Text.Encoding.Unicode.GetByteCount(password)),
            CredentialBlob = System.Runtime.InteropServices.Marshal.StringToCoTaskMemUni(password)
        };
        try { _ = NativeMethods.CredWrite(ref credential, 0); }
        finally { System.Runtime.InteropServices.Marshal.ZeroFreeCoTaskMemUnicode(credential.CredentialBlob); }
    }
}
