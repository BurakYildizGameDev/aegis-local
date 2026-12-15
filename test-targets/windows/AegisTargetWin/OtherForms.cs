using System.Text;
using System.Text.Json;

namespace AegisTargetWin;

internal sealed class SettingsForm : Form
{
    private readonly AppPaths _paths;
    private readonly TextBox _server = Ui.Named(new TextBox { Width = 300 }, "serverBox", "Sunucu adresi");
    private readonly CheckBox _cache = Ui.Named(new CheckBox { Text = "Deneysel önbellek", AutoSize = true }, "experimentalCacheCheck", "Deneysel önbellek");
    public SettingsForm(AppPaths paths)
    {
        _paths = paths; Text = "Ayarlar"; Name = "settingsForm"; AccessibleName = "Ayarlar penceresi"; ClientSize = new Size(440, 220); FormBorderStyle = FormBorderStyle.FixedDialog; MaximizeBox = false; MinimizeBox = false; StartPosition = FormStartPosition.CenterParent;
        var current = MainForm.LoadSettings(paths); _server.Text = current.Server; _cache.Checked = current.ExperimentalCache;
        var layout = Ui.Named(new FlowLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(20), FlowDirection = FlowDirection.TopDown, WrapContents = false }, "settingsLayout", "Ayarlar alanları");
        layout.Controls.Add(Ui.Label("serverLabel", "Sunucu adresi")); layout.Controls.Add(_server); layout.Controls.Add(_cache);
        var buttons = Ui.Named(new FlowLayoutPanel { AutoSize = true }, "settingsActions", "Ayar işlemleri");
        var save = Ui.Button("saveSettingsButton", "Kaydet"); save.Click += (_, _) => Save();
        var logout = Ui.Button("logoutButton", "Çıkış yap"); logout.Click += (_, _) => { if (File.Exists(_paths.Session)) File.Delete(_paths.Session); DialogResult = DialogResult.Abort; Close(); Application.Restart(); };
        var close = Ui.Button("closeSettingsButton", "Kapat"); close.Click += (_, _) => Close();
        buttons.Controls.Add(save); buttons.Controls.Add(logout); buttons.Controls.Add(close); layout.Controls.Add(buttons); Controls.Add(layout);
    }
    private void Save()
    {
        Directory.CreateDirectory(_paths.Local);
        File.WriteAllText(_paths.Settings, JsonSerializer.Serialize(new UserSettings { Server = _server.Text, ExperimentalCache = _cache.Checked }));
        DialogResult = DialogResult.OK; Close();
    }
}

internal sealed class NativeForm : Form
{
    private readonly TextBox _input = Ui.Named(new TextBox { Width = 260 }, "nativeInput", "Native metni");
    public NativeForm()
    {
        Text = "Native"; Name = "nativeForm"; AccessibleName = "Native penceresi"; ClientSize = new Size(390, 140); FormBorderStyle = FormBorderStyle.FixedDialog; MaximizeBox = false; MinimizeBox = false; StartPosition = FormStartPosition.CenterParent;
        var layout = Ui.Named(new FlowLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(20) }, "nativeLayout", "Native işlemi");
        var run = Ui.Button("nativeRunButton", "Çalıştır"); run.Click += (_, _) => RunNative();
        layout.Controls.Add(_input); layout.Controls.Add(run); Controls.Add(layout);
    }
    private void RunNative()
    {
        if (_input.Text == "boom")
        {
#if !AEGIS_FIXED
            var buffer = System.Runtime.InteropServices.Marshal.AllocHGlobal(4);
            try { NativeMethods.RtlMoveMemory(IntPtr.Zero, buffer, 4); }
            finally { System.Runtime.InteropServices.Marshal.FreeHGlobal(buffer); }
#else
            MessageBox.Show(this, "Girdi kabul edilmedi.", "Native");
#endif
        }
    }
}

internal sealed class LeakForm : Form
{
    private static readonly List<IntPtr> Brushes = [];
    public LeakForm()
    {
        Text = "Sızıntı"; Name = "leakForm"; AccessibleName = "Sızıntı penceresi"; ClientSize = new Size(340, 160); FormBorderStyle = FormBorderStyle.FixedDialog; MaximizeBox = false; MinimizeBox = false; StartPosition = FormStartPosition.CenterParent;
        var label = Ui.Label("leakLabel", "Bu ekran test hedefinin parçasıdır."); label.Location = new Point(24, 24); Controls.Add(label);
#if !AEGIS_FIXED
        for (var i = 0; i < 50; i++) Brushes.Add(NativeMethods.CreateSolidBrush((uint)(0x00010101 * (i + 1))));
#endif
    }
}

