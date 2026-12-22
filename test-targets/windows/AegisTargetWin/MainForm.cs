using System.Text.Json;

namespace AegisTargetWin;

internal sealed class MainForm : Form
{
    private readonly AppPaths _paths;
    private readonly ListBox _notes = Ui.Named(new ListBox { Dock = DockStyle.Fill }, "notesList", "Not listesi");
    private List<Note> _items = [];
    private static readonly HttpClient Client = new() { Timeout = TimeSpan.FromSeconds(3) };
    private const string AwsKeyId = "AKIA4AEGISX7Q2LMN8RT";
    private static string KeyUse() => AwsKeyId;

    public MainForm(AppPaths paths, int? selected = null)
    {
        _paths = paths;
        Text = "AegisTargetWin — Notlar"; Name = "mainForm"; AccessibleName = "Notlar penceresi";
        ClientSize = new Size(700, 470);
        FormBorderStyle = FormBorderStyle.FixedSingle;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        var layout = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(16), RowCount = 2, ColumnCount = 1 };
        layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
        layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 55));
        layout.Controls.Add(_notes, 0, 0);
        var buttons = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.LeftToRight };
        AddButton(buttons, "newNoteButton", "Yeni not", (_, _) => Edit(null));
        AddButton(buttons, "refreshButton", "Yenile", async (_, _) => await RefreshAsync());
        AddButton(buttons, "settingsButton", "Ayarlar", (_, _) => { using var f = new SettingsForm(_paths); f.ShowDialog(this); });
        AddButton(buttons, "heavyButton", "Ağır işlem", (_, _) => HeavyWork());
        AddButton(buttons, "nativeButton", "Native", (_, _) => { using var f = new NativeForm(); f.ShowDialog(this); });
        AddButton(buttons, "leakButton", "Sızıntı", (_, _) => { using var f = new LeakForm(); f.ShowDialog(this); });
        layout.Controls.Add(buttons, 0, 1);
        Controls.Add(layout);
        _notes.DoubleClick += (_, _) => { if (_notes.SelectedItem is Note note) Edit(note); };
        LoadNotes();
        _ = KeyUse();
        if (selected is not null) _notes.SelectedIndex = Math.Min(selected.Value, _notes.Items.Count - 1);
    }

    private static void AddButton(FlowLayoutPanel panel, string name, string text, EventHandler handler)
    {
        var button = Ui.Button(name, text); button.Click += handler; panel.Controls.Add(button);
    }

    private static void HeavyWork()
    {
#if !AEGIS_FIXED
        Thread.Sleep(15000);
#else
        MessageBox.Show("İşlem tamamlandı.", "Ağır işlem");
#endif
    }

    private void LoadNotes()
    {
        Directory.CreateDirectory(_paths.Local);
        if (File.Exists(_paths.Cache))
        {
#if AEGIS_FIXED
            try { _ = JsonSerializer.Deserialize<List<Note>>(File.ReadAllText(_paths.Cache)); } catch (JsonException) { }
#else
            _ = JsonSerializer.Deserialize<List<Note>>(File.ReadAllText(_paths.Cache));
#endif
        }
        if (File.Exists(_paths.Notes))
        {
            try { _items = JsonSerializer.Deserialize<List<Note>>(File.ReadAllText(_paths.Notes)) ?? []; }
            catch (JsonException) { _items = []; }
        }
        _notes.Items.Clear();
        foreach (var item in _items) _notes.Items.Add(item);
        _notes.DisplayMember = nameof(Note.Title);
    }

    private void Edit(Note? note)
    {
        using var editor = new EditorForm(note);
        if (editor.ShowDialog(this) != DialogResult.OK || editor.Result is null) return;
        var changed = editor.Result;
        if (note is null) { changed.Id = _items.Count == 0 ? 1 : _items.Max(n => n.Id) + 1; _items.Add(changed); }
        else { note.Title = changed.Title; note.Content = changed.Content; }
        Directory.CreateDirectory(_paths.Local);
        File.WriteAllText(_paths.Notes, JsonSerializer.Serialize(_items));
        if (LoadSettings(_paths).ExperimentalCache)
        {
#if AEGIS_FIXED
            File.WriteAllText(_paths.Cache, JsonSerializer.Serialize(_items));
#else
            File.WriteAllText(_paths.Cache, "[{\"id\":");
#endif
        }
        LoadNotes();
    }

    private async Task RefreshAsync()
    {
        var settings = LoadSettings(_paths);
#if AEGIS_FIXED
        // WX01: ayarlardaki adres mutlak http(s) adresi değilse HttpClient yakalanmayan bir hata fırlatır.
        if (!Uri.TryCreate(settings.Server, UriKind.Absolute, out var server) || (server.Scheme != Uri.UriSchemeHttp && server.Scheme != Uri.UriSchemeHttps)) return;
#endif
        try
        {
            using var request = new HttpRequestMessage(HttpMethod.Get, settings.Server.TrimEnd('/') + "/notes");
            if (File.Exists(_paths.Secure))
            {
                var encrypted = File.ReadAllBytes(_paths.Secure);
                var bytes = System.Security.Cryptography.ProtectedData.Unprotect(encrypted, null, System.Security.Cryptography.DataProtectionScope.CurrentUser);
                var token = System.Text.Encoding.UTF8.GetString(bytes);
                if (!string.IsNullOrEmpty(token)) request.Headers.Authorization = new System.Net.Http.Headers.AuthenticationHeaderValue("Bearer", token);
            }
            using var response = await Client.SendAsync(request);
            if (!response.IsSuccessStatusCode) return;
            using var doc = JsonDocument.Parse(await response.Content.ReadAsStringAsync());
#if AEGIS_FIXED
            if (!doc.RootElement.TryGetProperty("items", out var list) || list.ValueKind != JsonValueKind.Array) return;
#else
            var list = doc.RootElement.GetProperty("items");
#endif
            var remote = JsonSerializer.Deserialize<List<Note>>(list.GetRawText());
            if (remote is not null) { _items = remote; File.WriteAllText(_paths.Notes, JsonSerializer.Serialize(_items)); LoadNotes(); }
        }
        catch (HttpRequestException) { }
        catch (TaskCanceledException) { }
#if AEGIS_FIXED
        catch (JsonException) { }
#endif
    }

    internal static UserSettings LoadSettings(AppPaths paths)
    {
        if (!File.Exists(paths.Settings)) return new UserSettings();
        try { return JsonSerializer.Deserialize<UserSettings>(File.ReadAllText(paths.Settings)) ?? new UserSettings(); }
        catch (JsonException) { return new UserSettings(); }
    }
}

internal sealed class EditorForm : Form
{
    private readonly TextBox _title = Ui.Named(new TextBox { Dock = DockStyle.Fill, MaxLength = 0 }, "titleBox", "Başlık");
    private readonly TextBox _content = Ui.Named(new TextBox { Dock = DockStyle.Fill, Multiline = true, ScrollBars = ScrollBars.Vertical }, "contentBox", "İçerik");
    public Note? Result { get; private set; }
    public EditorForm(Note? note)
    {
        Text = "Not düzenle"; Name = "editorForm"; AccessibleName = "Not düzenleme penceresi"; ClientSize = new Size(520, 420); FormBorderStyle = FormBorderStyle.FixedDialog; MaximizeBox = false; MinimizeBox = false; StartPosition = FormStartPosition.CenterParent;
        if (note is not null) { _title.Text = note.Title; _content.Text = note.Content; }
        var layout = new TableLayoutPanel { Dock = DockStyle.Fill, Padding = new Padding(16), ColumnCount = 1, RowCount = 4 };
        layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 28)); layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 32)); layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100)); layout.RowStyles.Add(new RowStyle(SizeType.Absolute, 42));
        layout.Controls.Add(Ui.Label("titleLabel", "Başlık"), 0, 0); layout.Controls.Add(_title, 0, 1);
        layout.Controls.Add(_content, 0, 2);
        var actions = Ui.Named(new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft }, "editorActions", "Not işlemleri");
        var save = Ui.Button("saveButton", "Kaydet"); save.Click += (_, _) => Save();
        var cancel = Ui.Button("cancelButton", "Vazgeç"); cancel.Click += (_, _) => { DialogResult = DialogResult.Cancel; Close(); };
        actions.Controls.Add(save); actions.Controls.Add(cancel); layout.Controls.Add(actions, 0, 3); Controls.Add(layout); AcceptButton = save; CancelButton = cancel;
    }
    internal void Save()
    {
#if !AEGIS_FIXED
        if (_title.Text.Length > 5000) throw new ArgumentException("title too long");
#else
        if (_title.Text.Length > 5000) { MessageBox.Show(this, "Başlık 5000 karakterden uzun olamaz.", "Not düzenle"); return; }
#endif
        Result = new Note { Title = _title.Text, Content = _content.Text };
        DialogResult = DialogResult.OK; Close();
    }
}
