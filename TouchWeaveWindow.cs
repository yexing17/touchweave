using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;

class ProfileChoice {
    public LocalProfile Profile;
    public ProfileChoice(LocalProfile p) { Profile = p; }
    public override string ToString() { return Profile.Public.Name + "  [" + Profile.Public.Id + " r" + Profile.Public.Revision + (Profile.HasPersonalChanges ? " · 个人" : "") + "]"; }
}
class ModuleChoice {
    public string Id, Text;
    public override string ToString() { return Text; }
}
class PreviewDialog : Form {
    public PreviewDialog(string title, string text, bool confirm) {
        Text = title; StartPosition = FormStartPosition.CenterParent; ClientSize = new Size(760, 540); MinimumSize = new Size(500, 300);
        Font = new Font("Microsoft YaHei UI", 9.5f);
        var box = new TextBox { Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Both, Dock = DockStyle.Fill, WordWrap = false, Text = text, BackColor = Color.FromArgb(248, 250, 247) };
        if (text.StartsWith("{")) box.Font = new Font("Consolas", 9.5f);
        var bar = new FlowLayoutPanel { Dock = DockStyle.Bottom, Height = 46, FlowDirection = FlowDirection.RightToLeft, Padding = new Padding(8) };
        var cancel = new Button { Text = "取消", DialogResult = DialogResult.Cancel, Width = 88, Height = 30 };
        bar.Controls.Add(cancel);
        if (confirm) { var ok = new Button { Text = "确认", DialogResult = DialogResult.OK, Width = 88, Height = 30 }; bar.Controls.Add(ok); AcceptButton = ok; }
        CancelButton = cancel; Controls.Add(box); Controls.Add(bar);
    }
    public static bool Ask(IWin32Window owner, string title, string text, bool confirm) {
        using (var d = new PreviewDialog(title, text, confirm)) return d.ShowDialog(owner) == DialogResult.OK;
    }
}

class TouchWeaveWindow : Form, IMessageFilter {
    readonly string libraryPath, connectionPath;
    TouchWeaveLibrary library;
    LocalProfile current;
    string selectedModuleId, capturePort;
    bool loading, busy, closing, compact;
    bool loadFailed, unsaved;
    string saveError;
    Rectangle normalBounds; Size normalMinimumSize;
    int generation, runRequest;
    Task finishing = Task.FromResult(0);
    RuntimeSession runningSession;
    Mask channel;

    // connection and images
    ComboBox addressBox, sampleCombo, profileList;
    CheckBox existingCheck;
    NumericUpDown maskPort;
    TextBox pairAddress, pairCode;
    Label deviceInfo;
    Bitmap screenshotBitmap;
    string deviceKey = "";
    int deviceWidth, deviceHeight;
    DeviceContext deviceContext;

    // tabs and panels
    Panel topPanel, bottomPanel;
    TabControl tabs;
    TabPage pageEdit, pageCal;

    // module editing
    ListBox moduleList;
    ComboBox addTypeCombo;
    Button btnAdd, btnReplace, btnCopy, btnDelete;
    TextBox moduleLabel;
    CheckBox moduleEnabled;
    ComboBox modeCombo;
    Label[] bindPortLabel = new Label[3];
    Button[] bindBtn = new Button[3], bindClear = new Button[3];
    Label[] targetPortLabel = new Label[2];
    NumericUpDown[] targetU = new NumericUpDown[2], targetV = new NumericUpDown[2];
    Button[] targetApply = new Button[2];
    TextBox calInfoEdit;

    // calibration tab
    PictureBox preview;
    NumericUpDown contentX, contentY, contentW, contentH;
    ComboBox calCombo;
    Button btnConfirmCal, btnClearCal, btnFullContent;
    TextBox calInfoCal;
    Label calSelectedLabel;

    // run bar
    Button btnOffline, btnLive, btnStop, btnUndo, btnRecover;
    Label heldLabel, statusLabel;
    TextBox logBox;

    [STAThread] static void Main() {
        Application.EnableVisualStyles(); Application.SetCompatibleTextRenderingDefault(false);
        using (var w = new TouchWeaveWindow()) { Application.AddMessageFilter(w); Application.Run(w); }
    }

    readonly Func<int, Task> prepareMask;
    public TouchWeaveWindow(string libraryPath = null, Func<int, Task> prepareMask = null) {
        this.prepareMask = prepareMask;
        this.libraryPath = libraryPath ?? Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "touchweave-library.json");
        connectionPath = this.libraryPath + ".connection.json";
        Text = "TouchWeave · 通用输入映射"; Font = new Font("Microsoft YaHei UI", 9.5f);
        AutoScaleMode = AutoScaleMode.None; StartPosition = FormStartPosition.CenterScreen;
        ClientSize = new Size(1160, 820); MinimumSize = new Size(1160, 760);
        BackColor = Color.FromArgb(244, 247, 245); ForeColor = Color.FromArgb(20, 50, 48);
        BuildTop(); BuildTabs(); BuildBottom(); LoadConnection();
        try {
            if (File.Exists(this.libraryPath)) library = TouchWeaveLibrary.Load(this.libraryPath); else library = new TouchWeaveLibrary();
            if (library.Profiles.Count == 0) library.CreateBlank();
            current = library.Profiles[0];
            Note(prepareMask == null ? "就绪。可离线预览，或先连接 Mask 和手机（USB 或无线调试）。" : "单文件版已就绪。插入手机后点「刷新设备」自动启动投屏服务，或直接离线预览。");
        } catch (Exception ex) {
            loadFailed = true;
            library = new TouchWeaveLibrary(); library.CreateBlank(); current = library.Profiles[0];
            Note("本地库读取失败，原文件已保护；" + (File.Exists(libraryPath + ".bak") ? "可点击「恢复备份」。" : "没有可用备份。") + " 原因：" + ex.Message);
        }
        if (btnRecover != null) btnRecover.Visible = loadFailed;
        RefreshAll(); Arrange(); Resize += delegate { Arrange(); };
        Deactivate += delegate {
            capturePort = null;
            if (closing) return;
            if (runningSession != null && !busy) StopRun("窗口失焦，已停止键位");
            else if (busy) { runRequest++; Note("窗口失焦，正在取消启用。"); }
        };
        FormClosing += OnClosing;
    }
    public TouchWeaveLibrary Library { get { return library; } }
    public LocalProfile Current { get { return current; } }

    T AddControl<T>(T c, Control parent, string name, int x, int y, int w, int h) where T : Control {
        c.Name = name; c.SetBounds(x, y, w, h); parent.Controls.Add(c); return c;
    }
    Label Lbl(Control parent, string text, int x, int y, int w, int h = 22) { var l = AddControl(new Label(), parent, "", x, y, w, h); l.Text = text; return l; }
    Button Btn(Control parent, string text, string name, int x, int y, int w, int h, Action click) {
        var b = AddControl(new Button(), parent, name, x, y, w, h); b.Text = text; b.UseVisualStyleBackColor = true; b.Click += delegate { click(); }; return b;
    }
    NumericUpDown Num(Control parent, string name, int x, int y, int w, decimal max, int decimals, decimal step) {
        var n = AddControl(new NumericUpDown(), parent, name, x, y, w, 26); n.Minimum = 0; n.Maximum = max; n.DecimalPlaces = decimals; n.Increment = step; return n;
    }

    void BuildTop() {
        topPanel = AddControl(new Panel(), this, "topPanel", 0, 0, ClientSize.Width, 100); topPanel.BackColor = Color.FromArgb(236, 242, 238);
        Lbl(topPanel, "方案", 10, 9, 36);
        profileList = AddControl(new ComboBox(), topPanel, "profileList", 50, 5, 190, 28); profileList.DropDownStyle = ComboBoxStyle.DropDownList; profileList.SelectedIndexChanged += delegate { if (!loading && profileList.SelectedItem != null) { if (busy) runRequest++; current = ((ProfileChoice)profileList.SelectedItem).Profile; selectedModuleId = null; capturePort = null; RefreshAll(); } };
        Btn(topPanel, "新建", "btnNew", 246, 3, 56, 30, delegate { if (runningSession != null) return; var lp = library.CreateBlank(); bool saved = Persist(); RefreshAll(); SelectProfile(lp); if (saved) Note("已新建空白方案，添加模块后请手动启用。"); });
        Btn(topPanel, "另存个人方案", "btnPromote", 308, 3, 112, 30, PromoteCurrent);
        btnUndo = Btn(topPanel, "撤销", "btnUndo", 426, 3, 54, 30, delegate { if (runningSession != null) return; if (current != null && current.Undo()) { bool saved = Persist(); RefreshAll(); if (saved) Note("已撤销上一步。"); } else Note("没有可撤销的操作。"); });
        Btn(topPanel, "保存", "btnSave", 486, 3, 58, 30, delegate { if (Persist()) Note("本地库已保存。"); });
        Btn(topPanel, "导入分享包", "btnImport", 550, 3, 98, 30, ImportPackage);
        Btn(topPanel, "导出方案", "btnExportProfile", 654, 3, 78, 30, delegate { ExportPackage("profile"); });
        Btn(topPanel, "导出键位", "btnExportBindings", 736, 3, 78, 30, delegate { ExportPackage("bindings"); });
        Btn(topPanel, "导出布局", "btnExportLayout", 818, 3, 78, 30, delegate { ExportPackage("layout"); });
        Btn(topPanel, "导出模块", "btnExportModule", 900, 3, 78, 30, delegate { ExportPackage("module"); });
        Btn(topPanel, "迁移旧配置", "btnLegacy", 982, 3, 98, 30, ImportLegacy);
        btnRecover = Btn(topPanel, "恢复备份", "btnRecover", 1082, 3, 72, 30, RecoverLibrary); btnRecover.Visible = false;

        Lbl(topPanel, "ADB 连接地址", 10, 42, 88);
        addressBox = AddControl(new ComboBox(), topPanel, "addressBox", 100, 37, 205, 28); addressBox.DropDownStyle = ComboBoxStyle.DropDown; addressBox.SelectedIndexChanged += delegate { if (!loading && addressBox.SelectedIndex >= 0) { existingCheck.Checked = true; Note("已选择列表中的设备，将沿用已有 ADB 连接。"); } };
        existingCheck = AddControl(new CheckBox(), topPanel, "existingCheck", 312, 39, 88, 24); existingCheck.Text = "已有/USB";
        Lbl(topPanel, "本机端口", 405, 42, 64);
        maskPort = AddControl(new NumericUpDown(), topPanel, "maskPort", 472, 37, 68, 27); maskPort.Minimum = 1; maskPort.Maximum = 65535; maskPort.Value = 27799;
        Btn(topPanel, "刷新设备", "btnRefresh", 548, 36, 82, 29, RefreshDevices);
        Btn(topPanel, "连接投屏", "btnConnect", 636, 36, 84, 29, ConnectMirror);
        Lbl(topPanel, "配对地址", 730, 42, 62);
        pairAddress = AddControl(new TextBox(), topPanel, "pairAddress", 796, 37, 150, 27);
        Lbl(topPanel, "配对码", 955, 42, 48);
        pairCode = AddControl(new TextBox(), topPanel, "pairCode", 1005, 37, 58, 27); pairCode.UseSystemPasswordChar = true; pairCode.MaxLength = 6;
        Btn(topPanel, "配对", "btnPair", 1070, 36, 72, 29, PairDevice);

        Btn(topPanel, "读取截图", "btnScreenshot", 10, 68, 100, 29, ReadScreenshot);
        deviceInfo = Lbl(topPanel, "未读取截图", 120, 73, 410);
        Lbl(topPanel, "示例方案", 550, 73, 64);
        sampleCombo = AddControl(new ComboBox(), topPanel, "sampleCombo", 618, 68, 125, 27); sampleCombo.DropDownStyle = ComboBoxStyle.DropDownList; sampleCombo.Items.Add("横屏阅读器"); sampleCombo.Items.Add("经典 QWE"); sampleCombo.SelectedIndex = 0;
        Btn(topPanel, "加入示例", "btnLoadSample", 750, 68, 82, 29, LoadSample);
        Lbl(topPanel, "USB 选已有/USB；无线填 IP:端口；仅访问本机 Mask。", 848, 73, 295);
    }

    void BuildTabs() {
        tabs = AddControl(new TabControl(), this, "tabs", 0, 100, ClientSize.Width, ClientSize.Height - 235);
        pageEdit = new TabPage("模块与键位"); pageCal = new TabPage("截图与标定"); tabs.TabPages.Add(pageEdit); tabs.TabPages.Add(pageCal);
        // Edit tab: module list on the left
        Lbl(pageEdit, "模块列表（* 表示含本地个人修改）", 10, 5, 340);
        moduleList = AddControl(new ListBox(), pageEdit, "moduleList", 10, 28, 345, 432); moduleList.IntegralHeight = false; moduleList.SelectedIndexChanged += delegate { if (loading || moduleList.SelectedItem == null) return; selectedModuleId = ((ModuleChoice)moduleList.SelectedItem).Id; RefreshDetails(); };
        addTypeCombo = AddControl(new ComboBox(), pageEdit, "addTypeCombo", 10, 470, 122, 28); addTypeCombo.DropDownStyle = ComboBoxStyle.DropDownList;
        addTypeCombo.Items.Add(ModuleTypes.Contact); addTypeCombo.Items.Add(ModuleTypes.State); addTypeCombo.Items.Add(ModuleTypes.AxisPair); addTypeCombo.SelectedIndex = 0;
        btnAdd = Btn(pageEdit, "添加", "btnAddModule", 136, 469, 48, 29, AddModule);
        btnReplace = Btn(pageEdit, "替换类型", "btnReplaceModule", 188, 469, 78, 29, ReplaceModule);
        btnCopy = Btn(pageEdit, "复制", "btnCopyModule", 270, 469, 48, 29, CopyModule);
        btnDelete = Btn(pageEdit, "删除", "btnDeleteModule", 322, 469, 56, 29, DeleteModule);
        Lbl(pageEdit, "先选模块再添加/替换；新模块默认停用。", 10, 503, 350);

        int rx = 370;
        Lbl(pageEdit, "模块属性", rx, 8, 120);
        Lbl(pageEdit, "显示名", rx, 44, 55);
        moduleLabel = AddControl(new TextBox(), pageEdit, "moduleLabel", rx + 58, 39, 180, 27); moduleLabel.Leave += delegate { ApplyModuleLabel(); };
        moduleEnabled = AddControl(new CheckBox(), pageEdit, "moduleEnabled", rx + 250, 41, 62, 24); moduleEnabled.Text = "启用"; moduleEnabled.CheckedChanged += delegate { if (loading || selectedModuleId == null || current == null) return; try { current.SetEnabled(selectedModuleId, moduleEnabled.Checked); Persist(); RefreshAll(); } catch (Exception ex) { Note(ex.Message); RefreshAll(); } };
        Lbl(pageEdit, "模式", rx + 322, 44, 38);
        modeCombo = AddControl(new ComboBox(), pageEdit, "modeCombo", rx + 364, 39, 120, 28); modeCombo.DropDownStyle = ComboBoxStyle.DropDownList; modeCombo.Items.AddRange(new object[] { "repress", "slide", "modified" }); modeCombo.SelectedIndexChanged += delegate { if (loading || selectedModuleId == null || current == null || modeCombo.SelectedItem == null) return; try { current.SetMode(selectedModuleId, (string)modeCombo.SelectedItem); Persist(); RefreshAll(); } catch (Exception ex) { Note(ex.Message); RefreshAll(); } };

        Lbl(pageEdit, "键位绑定（点击按钮后按新键或鼠标按钮；Esc 取消）", rx, 78, 520);
        for (int i = 0; i < 3; i++) {
            int y = 103 + i * 33;
            bindPortLabel[i] = Lbl(pageEdit, "", rx, y + 4, 64);
            bindBtn[i] = Btn(pageEdit, "点击绑定", "bindBtn" + i, rx + 67, y, 195, 27, delegate { });
            bindClear[i] = Btn(pageEdit, "清除", "bindClear" + i, rx + 266, y, 55, 27, delegate { });
            int idx = i; bindBtn[idx].Click += delegate { string port = bindBtn[idx].Tag as string; if (port == null || runningSession != null) return; capturePort = port; Note("请按新键或鼠标按钮绑定 " + port + "；Esc 取消。"); }; bindClear[idx].Click += delegate { string port = bindClear[idx].Tag as string; if (port == null || runningSession != null) return; try { current.SetBinding(port, null); bool saved = Persist(); RefreshAll(); if (saved) Note("已清除本地绑定覆盖 " + port); } catch (Exception ex) { Note(ex.Message); } };
        }
        Lbl(pageEdit, "公共目标位置（归一化 0–1，随分享布局导出；本机标定不导出）", rx, 210, 590);
        for (int i = 0; i < 2; i++) {
            int y = 236 + i * 34;
            targetPortLabel[i] = Lbl(pageEdit, "", rx, y + 4, 64);
            targetU[i] = Num(pageEdit, "targetU" + i, rx + 67, y, 72, 1, 6, 0.01m); targetV[i] = Num(pageEdit, "targetV" + i, rx + 146, y, 72, 1, 6, 0.01m);
            targetApply[i] = Btn(pageEdit, "应用公共目标", "targetApply" + i, rx + 223, y, 112, 27, delegate { }); int idx = i; targetApply[idx].Click += delegate { string port = targetApply[idx].Tag as string; if (port == null || current == null || runningSession != null) return; try { current.SetPublicTarget(port, (double)targetU[idx].Value, (double)targetV[idx].Value); bool saved = Persist(); RefreshAll(); if (saved) Note("已更新公共目标 " + port + "，相关本机校准已失效。"); } catch (Exception ex) { Note(ex.Message); } };
        }
        Lbl(pageEdit, "本机校准状态（确认与重标在「截图与标定」页操作）", rx, 316, 560);
        calInfoEdit = AddControl(new TextBox(), pageEdit, "calInfoEdit", rx, 342, 758, 170); calInfoEdit.Multiline = true; calInfoEdit.ReadOnly = true; calInfoEdit.ScrollBars = ScrollBars.Vertical; calInfoEdit.BackColor = Color.FromArgb(248, 250, 247);

        // Calibration tab
        preview = AddControl(new PictureBox(), pageCal, "preview", 10, 10, 760, 505); preview.BackColor = Color.FromArgb(24, 45, 45); preview.SizeMode = PictureBoxSizeMode.Normal; preview.Paint += PreviewPaint; preview.MouseClick += PreviewClick;
        int cx = 785;
        Lbl(pageCal, "有效内容区域（去除预览黑边）", cx, 10, 280);
        Lbl(pageCal, "X", cx, 43, 16); contentX = Num(pageCal, "contentX", cx + 20, 38, 76, 20000, 0, 1);
        Lbl(pageCal, "Y", cx + 102, 43, 16); contentY = Num(pageCal, "contentY", cx + 122, 38, 76, 20000, 0, 1);
        Lbl(pageCal, "W", cx, 77, 18); contentW = Num(pageCal, "contentW", cx + 20, 72, 76, 20000, 0, 1);
        Lbl(pageCal, "H", cx + 102, 77, 18); contentH = Num(pageCal, "contentH", cx + 122, 72, 76, 20000, 0, 1);
        btnFullContent = Btn(pageCal, "全图内容区", "btnFullContent", cx + 208, 71, 100, 28, delegate { if (screenshotBitmap == null) { Note("请先读取截图"); return; } loading = true; contentX.Value = 0; contentY.Value = 0; contentW.Value = deviceWidth; contentH.Value = deviceHeight; loading = false; SyncDeviceContext(); RefreshCalInfo(); });
        foreach (var n in new[] { contentX, contentY, contentW, contentH }) n.ValueChanged += delegate { if (!loading && screenshotBitmap != null) { SyncDeviceContext(); RefreshCalInfo(); } };
        Lbl(pageCal, "标定目标", cx, 114, 80);
        calCombo = AddControl(new ComboBox(), pageCal, "calCombo", cx, 138, 240, 28); calCombo.DropDownStyle = ComboBoxStyle.DropDownList; calCombo.SelectedIndexChanged += delegate { if (!loading) RefreshCalInfo(); };
        btnConfirmCal = Btn(pageCal, "确认公共位置", "btnConfirmCal", cx, 172, 116, 30, ConfirmCalibration);
        btnClearCal = Btn(pageCal, "清除本机标定", "btnClearCal", cx + 122, 172, 116, 30, ClearCalibration);
        Lbl(pageCal, "操作：选择目标，在本页截图上点击实际按钮中心即可重新标定。点击黑边无效。", cx, 210, 350, 42);
        calSelectedLabel = Lbl(pageCal, "", cx, 256, 350, 42);
        calInfoCal = AddControl(new TextBox(), pageCal, "calInfoCal", cx, 302, 350, 213); calInfoCal.Multiline = true; calInfoCal.ReadOnly = true; calInfoCal.ScrollBars = ScrollBars.Vertical; calInfoCal.BackColor = Color.FromArgb(248, 250, 247);
    }

    void BuildBottom() {
        bottomPanel = AddControl(new Panel(), this, "bottomPanel", 0, 0, ClientSize.Width, 135); bottomPanel.BackColor = Color.FromArgb(232, 240, 234);
        btnOffline = Btn(bottomPanel, "离线预览", "btnOffline", 10, 8, 100, 30, delegate { StartRun(false); });
        btnLive = Btn(bottomPanel, "启用真机", "btnLive", 115, 8, 100, 30, delegate { StartRun(true); });
        btnStop = Btn(bottomPanel, "停止 F12", "btnStop", 220, 8, 105, 30, delegate { StopRun("已停止键位"); });
        heldLabel = Lbl(bottomPanel, "", 335, 13, 760, 24);
        logBox = AddControl(new TextBox(), bottomPanel, "logBox", 10, 42, 1138, 64); logBox.Multiline = true; logBox.ReadOnly = true; logBox.ScrollBars = ScrollBars.Vertical; logBox.BackColor = Color.FromArgb(250, 252, 249); logBox.Font = new Font("Consolas", 9f);
        statusLabel = Lbl(bottomPanel, "", 10, 109, 1138, 22); statusLabel.Name = "statusLabel";
        btnStop.Enabled = false;
    }
    void Arrange() {
        if (topPanel == null) return;
        int w = ClientSize.Width, h = ClientSize.Height;
        if (compact) {
            topPanel.Visible = false; tabs.Visible = false;
            bottomPanel.Bounds = new Rectangle(0, 0, w, h);
        } else {
            topPanel.Visible = true; tabs.Visible = true;
            topPanel.Bounds = new Rectangle(0, 0, w, 100);
            int bh = 135; bottomPanel.Bounds = new Rectangle(0, h - bh, w, bh);
            tabs.Bounds = new Rectangle(0, 100, w, Math.Max(50, h - 235));
        }
    }
    void Note(string s) { if (statusLabel != null) statusLabel.Text = s ?? ""; }
    void AppendLog(string line) {
        if (logBox == null) return;
        logBox.AppendText(line + Environment.NewLine);
        if (logBox.Text.Length > 24000) logBox.Text = logBox.Text.Substring(logBox.Text.Length - 12000);
        logBox.SelectionStart = logBox.Text.Length; logBox.ScrollToCaret();
    }
    bool Persist() {
        if (busy) runRequest++;
        if (loadFailed) {
            SetUnsaved(true);
            Note("本地库读取失败，原文件受保护；请先点击「恢复备份」。当前修改尚未写入。");
            return false;
        }
        try { library.Save(libraryPath); SetUnsaved(false); saveError = null; return true; }
        catch (Exception ex) {
            saveError = ex.Message;
            SetUnsaved(true);
            Note("本地库保存失败，修改尚未写入：" + ex.Message + "；请重试「保存」。");
            return false;
        }
    }
    void SetUnsaved(bool value) { unsaved = value; Text = "TouchWeave · 通用输入映射" + (unsaved ? " · 未保存" : ""); }
    void RecoverLibrary() {
        if (!loadFailed) return;
        try {
            library = TouchWeaveLibrary.RestoreBackup(libraryPath); if (library.Profiles.Count == 0) library.CreateBlank();
            current = library.Profiles[0]; loadFailed = false; SetUnsaved(false); saveError = null; btnRecover.Visible = false;
            RefreshAll(); SelectProfile(current); Note("已从备份恢复本地库，原备份文件保留。");
        } catch (Exception ex) { Note("恢复备份失败：" + ex.Message); }
    }
    void LoadConnection() {
        try {
            if (!File.Exists(connectionPath)) return;
            var root = (Dictionary<string, object>)JsonText.Parse(File.ReadAllText(connectionPath, new UTF8Encoding(false, true)));
            object v;
            if (root.TryGetValue("address", out v) && v is string) addressBox.Text = (string)v;
            if (root.TryGetValue("port", out v) && JsonText.IsInteger(v)) { int p = (int)(double)v; if (p >= 1 && p <= 65535) maskPort.Value = p; }
            if (root.TryGetValue("existing", out v) && v is bool) existingCheck.Checked = (bool)v;
        } catch { Note("连接设置读取失败，已忽略（不影响本地方案）。"); }
    }
    void SaveConnection() {
        try {
            var d = new Dictionary<string, object>(StringComparer.Ordinal); d["address"] = addressBox.Text.Trim(); d["port"] = (int)maskPort.Value; d["existing"] = existingCheck.Checked;
            File.WriteAllText(connectionPath, JsonText.Pretty(d), new UTF8Encoding(false));
        } catch { }
    }
    async Task RunMaskCore(int port, Func<Mask, Task> action) {
        if (prepareMask != null) {
            Note("正在准备本机投屏服务，首次启动需要几秒钟…");
            await prepareMask(port);
            if (closing || IsDisposed) return;
        }
        using (var m = new Mask(port)) await action(m);
    }
    void RunMask(Func<Mask, Task> action) {
        if (busy || runningSession != null || closing) return;
        busy = true; Note("处理中…");
        RunMaskCore((int)maskPort.Value, action).ContinueWith(delegate(Task t) {
            if (IsDisposed) return;
            try { BeginInvoke(new Action(delegate { busy = false; if (t.IsFaulted) Note(t.Exception.GetBaseException().Message); })); } catch { }
        });
    }
    void PairDevice() {
        string addr = pairAddress.Text.Trim(), code = pairCode.Text; pairCode.Clear();
        RunMask(async delegate(Mask m) { await m.Pair(addr, code); Note("配对成功，请在上方填写无线调试主页面的连接地址。"); });
    }
    void RefreshDevices() {
        RunMask(async delegate(Mask m) {
            DeviceList list = await m.List(); loading = true; addressBox.Items.Clear(); foreach (var d in list.adb_devices) addressBox.Items.Add(d.id); loading = false;
            Note("设备列表已刷新，请选择已授权设备（已有设备会自动勾选）。");
        });
    }
    static bool IsTcpAddress(string s) {
        if (string.IsNullOrEmpty(s)) return false;
        int colon = s.IndexOf(':'); if (colon <= 0 || colon != s.LastIndexOf(':') || s.IndexOf('.') <= 0 || s.IndexOf('.') > colon) return false;
        string portText = s.Substring(colon + 1); int port;
        if (portText.Length < 1 || portText.Length > 5) return false;
        foreach (char ch in portText) if (ch < '0' || ch > '9') return false;
        return int.TryParse(portText, out port) && port >= 1 && port <= 65535;
    }
    void ConnectMirror() {
        string addr = addressBox.Text.Trim();
        if (addr.Length == 0) { Note("请填写 USB 序列号或无线 IP:端口，或点「刷新设备」选择目标。"); return; }
        bool ex = existingCheck.Checked;
        if (!ex && !IsTcpAddress(addr)) { ex = true; existingCheck.Checked = true; } // USB serial or already connected mDNS device
        RunMask(async delegate(Mask m) { await m.Mirror(addr, ex); SaveConnection(); Note("已请求投屏，请确认 Mask 显示目标手机。进入横屏应用后读取截图。"); });
    }
    void ReadScreenshot() {
        string addr = addressBox.Text.Trim();
        if (addr.Length == 0) { Note("请先填写 USB 序列号或无线连接地址，或刷新设备列表。"); return; }
        RunMask(async delegate(Mask m) {
            Bitmap bmp = await m.Screenshot(addr);
            if (bmp.Width <= bmp.Height || bmp.Width > 16384) { bmp.Dispose(); throw new Exception("当前仅支持横屏画面，请先横屏显示应用。"); }
            SetScreenshot(bmp, addr); SaveConnection(); Note("截图已读取。请确认内容区域并在右侧目标上点击标定，或点「确认公共位置」。");
        });
    }
    void SetScreenshot(Bitmap bmp, string addr) {
        if (screenshotBitmap != null) screenshotBitmap.Dispose();
        screenshotBitmap = bmp; deviceWidth = bmp.Width; deviceHeight = bmp.Height; deviceKey = addr;
        loading = true; contentX.Maximum = 20000; contentY.Maximum = 20000; contentW.Maximum = 20000; contentH.Maximum = 20000;
        contentX.Value = 0; contentY.Value = 0; contentW.Value = bmp.Width; contentH.Value = bmp.Height; loading = false;
        deviceInfo.Text = "截图 " + bmp.Width + "×" + bmp.Height + "  /  " + (string.IsNullOrEmpty(addr) ? "未连接" : addr);
        SyncDeviceContext(); tabs.SelectedTab = pageCal; RefreshAll();
    }
    DeviceContext GetDeviceContext() {
        if (screenshotBitmap == null) return null;
        int x = (int)contentX.Value, y = (int)contentY.Value, w = (int)contentW.Value, h = (int)contentH.Value;
        if (deviceWidth == deviceHeight || deviceWidth <= 0 || deviceHeight <= 0) return null;
        var d = new DeviceContext { DeviceKey = deviceKey, Width = deviceWidth, Height = deviceHeight, Orientation = deviceWidth > deviceHeight ? "landscape" : "portrait", Content = new ContentRect(x, y, w, h) };
        return d.Validate() == null ? d : null;
    }
    void SyncDeviceContext() { deviceContext = GetDeviceContext(); }
    void LoadSample() {
        if (runningSession != null) return;
        DesignProfile sample = sampleCombo.SelectedIndex == 0 ? SampleProfiles.Reader() : SampleProfiles.Classic();
        if (library.FindByPublicId(sample.Id).Count > 0) { Note("库中已有 " + sample.Id + "；可新建空白方案或导入副本。"); return; }
        var lp = new LocalProfile(sample); lp.LocalId = library.NewLocalId(sample.Id); lp.Public.Id = sample.Id; library.Add(lp); bool saved = Persist(); RefreshAll(); SelectProfile(lp); if (saved) Note("已加入示例方案 " + sample.Name + "。");
    }
    void PromoteCurrent() {
        if (runningSession != null || current == null) return;
        string id = library.NewPublicId(current.Public.Id + "-personal"); string name = current.Public.Name + " 个人"; if (name.Length > 100) name = name.Substring(0, 100);
        try { LocalProfile lp = current.PromoteToNewProfile(id, name, current.Public.Author, current.Public.License); library.Add(lp); bool saved = Persist(); RefreshAll(); SelectProfile(lp); if (saved) Note("已将本地有效配置另存为新方案 " + id + "（不含校准与连接信息）。"); }
        catch (Exception ex) { Note(ex.Message); }
    }
    void ImportPackage() {
        if (runningSession != null) return;
        using (var dlg = new OpenFileDialog { Filter = "TouchWeave 分享包 (*.touchweave.json)|*.touchweave.json|JSON (*.json)|*.json|所有文件 (*.*)|*.*", Title = "选择要导入的分享包" }) {
            if (dlg.ShowDialog(this) != DialogResult.OK) return;
            try {
                SharePackage pkg = ShareFormat.ParseFile(dlg.FileName);
                ImportPlan plan = ImportPlanner.Plan(library, current, pkg);
                if (!PreviewDialog.Ask(this, "导入预览 · " + plan.Describe(), plan.FullText(), plan.CanApply)) { Note("已取消导入，原方案未改变。"); return; }
                ImportApplyResult result = plan.ApplyAndSave(library, libraryPath);
                RefreshAll(); SelectProfile(result.Profile); Note("导入已应用并保存。未自动启用输入。");
            } catch (Exception ex) { Note(ex.Message); }
        }
    }
    void ExportPackage(string kind) {
        if (runningSession != null || current == null) return;
        try {
            SharePackage pkg;
            if (kind == "module") {
                string id = SelectedModuleId();
                if (id == null) { Note("请先在模块列表中选择一个模块。"); return; }
                pkg = ShareExporter.Module(current.Public, id);
            } else if (kind == "bindings") pkg = ShareExporter.Bindings(current.Public);
            else if (kind == "layout") pkg = ShareExporter.Layout(current.Public);
            else pkg = ShareExporter.Profile(current.Public);
            string json = ShareExporter.ToJson(pkg); ShareFormat.Parse(json);
            string warning = current.HasPersonalChanges ? "\n\n注意：导出的是公共基线，不包含你的个人改键、个人显示名、启停覆盖或本机校准。个人修改请先点「另存个人方案」。" : "\n\n导出内容已排除设备、连接和本机校准。";
            if (!PreviewDialog.Ask(this, "导出预览 · " + kind, json + warning, true)) return;
            using (var dlg = new SaveFileDialog { Filter = "TouchWeave 分享包 (*.touchweave.json)|*.touchweave.json", FileName = pkg.Id + "." + kind + ".touchweave.json", Title = "保存分享包" }) {
                if (dlg.ShowDialog(this) != DialogResult.OK) return;
                File.WriteAllText(dlg.FileName, json, new UTF8Encoding(false)); Note("已导出 " + kind + " 到 " + dlg.FileName);
            }
        } catch (Exception ex) { Note(ex.Message); }
    }
    void ImportLegacy() {
        if (runningSession != null) return;
        using (var dlg = new OpenFileDialog { Filter = "旧 SpeedKeys 配置 (profile.json)|*.json|所有文件 (*.*)|*.*", Title = "选择旧配置 profile.json（不会修改原文件）" }) {
            if (dlg.ShowDialog(this) != DialogResult.OK) return;
            try {
                string id = library.NewPublicId("legacy-qqspeed"); LegacyMigrationResult m = LegacyMigrator.MigrateFile(dlg.FileName, id);
                if (!PreviewDialog.Ask(this, "旧配置迁移预览", m.Summary(), true)) { Note("已取消迁移。"); return; }
                library.Add(m.Profile); addressBox.Text = m.Connection.Address; maskPort.Value = m.Connection.Port; existingCheck.Checked = m.Connection.Existing; SaveConnection();
                bool saved = Persist(); RefreshAll(); SelectProfile(m.Profile); if (saved) Note("迁移完成：旧像素坐标仅作为本地标定草稿，请逐项确认或补标。");
            } catch (Exception ex) { Note(ex.Message); }
        }
    }
    void SelectProfile(LocalProfile p) {
        current = p; selectedModuleId = null; loading = true;
        for (int i = 0; i < profileList.Items.Count; i++) if (((ProfileChoice)profileList.Items[i]).Profile == p) { profileList.SelectedIndex = i; break; }
        loading = false; RefreshAll();
    }
    void RefreshAll() {
        if (current == null || current.Public == null) return;
        loading = true;
        try {
            profileList.Items.Clear(); int sel = -1;
            for (int i = 0; i < library.Profiles.Count; i++) { var item = new ProfileChoice(library.Profiles[i]); profileList.Items.Add(item); if (library.Profiles[i] == current) sel = i; }
            if (sel >= 0) profileList.SelectedIndex = sel;
            string keep = selectedModuleId;
            moduleList.Items.Clear(); int msel = -1; var effective = current.EffectiveProfile();
            for (int i = 0; i < effective.Modules.Count; i++) {
                var m = effective.Modules[i];
                bool personal = current.PersonalBindings.Keys.Any(k => k.StartsWith(m.Id + ".", StringComparison.Ordinal)) || current.PersonalEnabled.ContainsKey(m.Id) || current.PersonalLabels.ContainsKey(m.Id) || current.PersonalParams.ContainsKey(m.Id);
                var mc = new ModuleChoice { Id = m.Id, Text = (personal ? "* " : "") + m.Label + "   [" + m.Type + "]   " + (m.Enabled ? "启用" : "停用") };
                moduleList.Items.Add(mc); if (m.Id == keep) msel = i;
            }
            if (effective.Modules.Count == 0) selectedModuleId = null;
            else if (msel >= 0) moduleList.SelectedIndex = msel;
            else { selectedModuleId = effective.Modules[0].Id; moduleList.SelectedIndex = 0; }
            loading = false; RefreshDetails(); RefreshCalTargets(); RefreshCalInfo(); btnUndo.Enabled = current.CanUndo;
        } finally { loading = false; }
    }
    string SelectedModuleId() {
        if (moduleList.SelectedItem is ModuleChoice) return ((ModuleChoice)moduleList.SelectedItem).Id;
        return selectedModuleId;
    }
    void RefreshDetails() {
        if (loading) return;
        loading = true;
        try {
            string id = SelectedModuleId(); ModuleInstance eff = id == null ? null : current.EffectiveModule(id);
            bool has = eff != null;
            moduleLabel.Enabled = has; moduleEnabled.Enabled = has; modeCombo.Enabled = has && eff.Type == ModuleTypes.AxisPair;
            if (!has) { moduleLabel.Text = ""; moduleEnabled.Checked = false; modeCombo.Visible = false; for (int i = 0; i < 3; i++) ShowBindingRow(i, null, null, null, false); for (int i = 0; i < 2; i++) ShowTargetRow(i, null, null, false); return; }
            moduleLabel.Text = eff.Label; moduleEnabled.Checked = eff.Enabled;
            modeCombo.Visible = eff.Type == ModuleTypes.AxisPair; if (eff.Type == ModuleTypes.AxisPair) { string mode = ModuleTypes.Mode(eff); modeCombo.SelectedItem = mode; }
            ModuleTypeInfo info = ModuleTypes.Find(eff.Type);
            for (int i = 0; i < 3; i++) {
                string port = info != null && i < info.InputPorts.Length ? info.InputPorts[i] : null;
                if (port == null) { ShowBindingRow(i, null, null, null, false); continue; }
                string key = PortRef.Make(id, port); bool applicable = ModuleTypes.PortValid(eff, port, true); string bind = applicable ? current.EffectiveBinding(key) : null;
                string text = !applicable ? "不适用" : (bind == null ? "点击绑定" : InputCode.Display(bind)); if (applicable && current.PersonalBindings.ContainsKey(key)) text += "  *个人";
                ShowBindingRow(i, port, text, key, applicable);
                bindClear[i].Enabled = applicable && (bind != null || current.PersonalBindings.ContainsKey(key));
            }
            for (int i = 0; i < 2; i++) {
                string port = info != null && i < info.TargetPorts.Length ? info.TargetPorts[i] : null;
                if (port == null) { ShowTargetRow(i, null, null, false); continue; }
                string key = PortRef.Make(id, port); double[] pt = null; current.Public.Targets.TryGetValue(key, out pt);
                ShowTargetRow(i, port, key, true); targetU[i].Value = pt != null ? (decimal)pt[0] : 0.5m; targetV[i].Value = pt != null ? (decimal)pt[1] : 0.5m;
            }
        } finally { loading = false; }
    }
    void ShowBindingRow(int i, string port, string text, string key, bool enabled) {
        bindPortLabel[i].Visible = port != null; bindBtn[i].Visible = port != null; bindClear[i].Visible = port != null;
        if (port == null) return;
        bindPortLabel[i].Text = port; bindBtn[i].Text = text ?? "点击绑定"; bindBtn[i].Enabled = enabled; bindBtn[i].Tag = key; bindClear[i].Tag = key; bindClear[i].Enabled = enabled;
    }
    void ShowTargetRow(int i, string port, string key, bool visible) {
        targetPortLabel[i].Visible = visible; targetU[i].Visible = visible; targetV[i].Visible = visible; targetApply[i].Visible = visible; if (!visible) return;
        targetPortLabel[i].Text = port; targetApply[i].Tag = key;
    }
    void ApplyModuleLabel() {
        if (loading || selectedModuleId == null || current == null) return;
        string id = selectedModuleId, val = moduleLabel.Text; ModuleInstance eff = current.EffectiveModule(id); if (eff == null || eff.Label == val) return;
        try { current.SetLabel(id, val); bool saved = Persist(); RefreshAll(); if (saved) Note("已更新本地显示名（仅个人方案，不覆盖公共基线）。"); }
        catch (Exception ex) { Note(ex.Message); RefreshAll(); }
    }
    void AddModule() {
        if (runningSession != null || current == null) return;
        string type = (string)addTypeCombo.SelectedItem; var ids = new HashSet<string>(current.Public.Modules.Select(mod => mod.Id), StringComparer.Ordinal);
        string baseId = type == ModuleTypes.Contact ? "button" : type == ModuleTypes.State ? "state" : "pair"; string id = LocalProfile.UniqueId(baseId, ids);
        ModuleInstance m = type == ModuleTypes.Contact ? ModuleInstance.Contact(id, "触摸按键", false) : type == ModuleTypes.State ? ModuleInstance.State(id, "按键状态", false) : ModuleInstance.Pair(id, "双向控制", "modified", false);
        try { current.AddModule(m); selectedModuleId = id; bool saved = Persist(); RefreshAll(); if (saved) Note("已添加停用模块 " + id + "，请配置绑定和目标后再启用。"); } catch (Exception ex) { Note(ex.Message); }
    }
    void ReplaceModule() {
        if (runningSession != null || current == null) return; string id = SelectedModuleId(); if (id == null) return;
        string type = (string)addTypeCombo.SelectedItem; Dictionary<string, object> p = new Dictionary<string, object>(StringComparer.Ordinal); if (type == ModuleTypes.AxisPair) p["mode"] = "modified";
        try { current.ReplaceModule(id, type, p); bool saved = Persist(); RefreshAll(); if (saved) Note("已替换模块类型，端口不兼容的绑定/目标已清除，模块默认停用。"); } catch (Exception ex) { Note(ex.Message); }
    }
    void CopyModule() {
        if (runningSession != null || current == null) return; string id = SelectedModuleId(); if (id == null) return;
        try { string copy = current.CopyModule(id); selectedModuleId = copy; bool saved = Persist(); RefreshAll(); if (saved) Note("已复制为 " + copy + "（默认停用、无键位、保留目标建议）。"); } catch (Exception ex) { Note(ex.Message); }
    }
    void DeleteModule() {
        if (runningSession != null || current == null) return; string id = SelectedModuleId(); if (id == null) return;
        try { DeleteImpact impact = current.DescribeDelete(id); current.DeleteModule(id); selectedModuleId = null; bool saved = Persist(); RefreshAll(); if (saved) Note("已删除 " + id + "（移除 " + impact.Bindings.Count + " 个绑定、" + impact.Targets.Count + " 个目标；可撤销）。"); } catch (Exception ex) { Note(ex.Message); }
    }
    void RefreshCalTargets() {
        loading = true;
        try {
            string keep = calCombo.SelectedItem as string; calCombo.Items.Clear();
            var ports = ProfileValidator.RequiredTargetPorts(current.EffectiveProfile(), true);
            foreach (var p in ports) calCombo.Items.Add(p);
            if (keep != null && calCombo.Items.Contains(keep)) calCombo.SelectedItem = keep;
            else if (calCombo.Items.Count > 0) calCombo.SelectedIndex = 0;
        } finally { loading = false; }
        btnConfirmCal.Enabled = calCombo.SelectedItem != null; btnClearCal.Enabled = calCombo.SelectedItem != null;
    }
    string CalPort() { return calCombo.SelectedItem as string; }
    void RefreshCalInfo() {
        if (calInfoEdit == null) return;
        string text;
        if (current == null) text = "";
        else if (deviceContext == null) text = "尚未读取截图或内容区域无效。\r\n请先连接并读取截图，再在本页确认或点击标定。";
        else {
            CalibrationEvaluation ev = CalibrationManager.Evaluate(current, deviceContext);
            var lines = new List<string>(); lines.Add("设备：" + deviceContext.Width + "×" + deviceContext.Height + "  内容区：" + deviceContext.Content + "  参考比例：" + current.EffectiveProfile().Frame.Aspect);
            foreach (var e in ev.Errors) lines.Add("! " + e);
            foreach (var te in ev.Targets) lines.Add(te.Port + "  " + (te.Resolved ? "已确认 → (" + te.X + ", " + te.Y + ")" : te.ToString()));
            if (!ev.Ready) lines.Add("当前不能启用真机：请确认待确认项，或重新标定红色/待标定目标。");
            text = string.Join("\r\n", lines.ToArray());
            string port = CalPort(); TargetEvaluation sel = port == null ? null : ev.Targets.FirstOrDefault(t => t.Port == port);
            calSelectedLabel.Text = sel == null ? "未选择标定目标" : "当前目标：" + sel.Port + "\r\n" + (sel.Resolved ? "已确认：(" + sel.X + ", " + sel.Y + ")" : sel.Message);
            btnConfirmCal.Enabled = sel != null && sel.NeedsConfirm; btnClearCal.Enabled = sel != null;
        }
        calInfoEdit.Text = text; calInfoCal.Text = text; if (preview != null) preview.Invalidate();
    }
    void ConfirmCalibration() {
        if (current == null || deviceContext == null) { Note("请先读取截图并确认有效内容区域。"); return; }
        string port = CalPort(); if (port == null) return;
        try { CalibrationManager.Confirm(current, deviceContext, port); bool saved = Persist(); RefreshAll(); if (saved) Note("已确认 " + port + " 的本机位置。"); }
        catch (Exception ex) { Note(ex.Message); RefreshAll(); }
    }
    void ClearCalibration() {
        if (current == null || deviceContext == null) return; string port = CalPort(); if (port == null) return;
        try { CalibrationManager.ClearTarget(current, deviceContext, port); bool saved = Persist(); RefreshAll(); if (saved) Note("已清除 " + port + " 的本机标定。"); } catch (Exception ex) { Note(ex.Message); }
    }
    RectangleF PreviewImageRect() {
        if (screenshotBitmap == null || preview == null) return RectangleF.Empty;
        float scale = Math.Min(preview.ClientSize.Width / (float)screenshotBitmap.Width, preview.ClientSize.Height / (float)screenshotBitmap.Height);
        float w = screenshotBitmap.Width * scale, h = screenshotBitmap.Height * scale;
        return new RectangleF((preview.ClientSize.Width - w) / 2f, (preview.ClientSize.Height - h) / 2f, w, h);
    }
    void PreviewPaint(object sender, PaintEventArgs e) {
        var g = e.Graphics; g.Clear(Color.FromArgb(24, 45, 45));
        if (screenshotBitmap == null) { g.DrawString("读取截图后在此显示画面和标定点", Font, Brushes.White, 200, 200); return; }
        RectangleF dest = PreviewImageRect(); g.InterpolationMode = InterpolationMode.NearestNeighbor;
        g.DrawImage(screenshotBitmap, dest);
        float sx = dest.Width / screenshotBitmap.Width, sy = dest.Height / screenshotBitmap.Height;
        if (deviceContext != null && current != null) {
            var c = deviceContext.Content; g.DrawRectangle(new Pen(Color.FromArgb(255, 170, 40), 2), dest.X + c.X * sx, dest.Y + c.Y * sy, c.Width * sx, c.Height * sy);
            CalibrationEvaluation ev = CalibrationManager.Evaluate(current, deviceContext);
            foreach (var te in ev.Targets) {
                if (!te.Resolved && !te.NeedsConfirm) continue;
                float x = dest.X + te.X * (dest.Width / screenshotBitmap.Width); float y = dest.Y + te.Y * (dest.Height / screenshotBitmap.Height);
                Color color = te.Resolved ? Color.FromArgb(90, 220, 120) : Color.FromArgb(255, 170, 40);
                using (var pen = new Pen(color, 2)) g.DrawEllipse(pen, x - 5, y - 5, 10, 10);
                g.DrawString(te.Port, Font, Brushes.White, x + 7, y - 8);
            }
        }
    }
    void PreviewClick(object sender, MouseEventArgs e) {
        if (screenshotBitmap == null || deviceContext == null || current == null) return;
        string port = CalPort(); if (port == null) { Note("请先选择标定目标。"); return; }
        RectangleF dest = PreviewImageRect(); if (!dest.Contains(e.Location)) return;
        int ix = (int)((e.X - dest.X) / dest.Width * screenshotBitmap.Width), iy = (int)((e.Y - dest.Y) / dest.Height * screenshotBitmap.Height);
        if (ix < 0 || iy < 0 || ix >= screenshotBitmap.Width || iy >= screenshotBitmap.Height) return;
        try { CalibrationManager.Recalibrate(current, deviceContext, port, ix, iy); bool saved = Persist(); RefreshAll(); if (saved) Note("已重新标定 " + port + " → (" + ix + ", " + iy + ")"); }
        catch (Exception ex) { Note(ex.Message); }
    }

    TouchEvent ToTouch(TouchOutput o) { return new TouchEvent { action = o.Action, pointer_id = o.PointerId, x = o.X, y = o.Y, w = o.W, h = o.H }; }
    void AppendOutput(TouchOutput o) { AppendLog(o.ToString() + (o.Input == null ? "" : "  [" + o.Input + "]")); }
    void UpdateHeld() {
        if (runningSession == null) { heldLabel.Text = ""; return; }
        heldLabel.Text = "按住：" + string.Join("  ", runningSession.HeldInputs.ToArray());
    }
    void Compact(bool on) {
        if (on) {
            if (compact) return; normalBounds = Bounds; normalMinimumSize = MinimumSize; compact = true; MaximizeBox = false; WindowState = FormWindowState.Normal;
            MinimumSize = new Size(400, 100); TopMost = true; int width = Math.Max(1000, normalBounds.Width); ClientSize = new Size(width, 135);
            var area = Screen.FromControl(this).WorkingArea; Location = new Point(area.Left + Math.Max(0, (area.Width - Width) / 2), area.Bottom - Height);
        } else {
            if (!compact) return; compact = false; TopMost = false; MaximizeBox = true; MinimumSize = normalMinimumSize; Bounds = normalBounds;
        }
        Arrange();
    }
    async void StartRun(bool live) {
        if (runningSession != null || busy || closing || current == null) return;
        int token = ++runRequest;
        busy = true; capturePort = null;
        Mask pending = null;
        try {
            var caps = new OutputCapabilities { MaxPointers = 10, Orientations = new[] { "landscape" } };
            if (!live) {
                var off = RuntimeFactory.BuildOffline(current.EffectiveProfile(), delegate(TouchOutput o) { AppendOutput(o); });
                if (!off.Success) throw new Exception(off.ErrorText);
                runningSession = off.Session; Compact(true); btnStop.Enabled = true; heldLabel.Text = ""; Note("离线预览：按键只记录在日志，不会发送到手机。F12 / Esc 停止。");
            } else {
                if (screenshotBitmap == null || deviceContext == null) throw new Exception("请先连接投屏、读取截图，并确认有效内容区域。");
                string addr = addressBox.Text.Trim();
                if (deviceContext.DeviceKey != addr) throw new Exception("连接地址与截图时不一致，请重新读取截图并确认标定。");
                var check = RuntimeFactory.BuildLive(current, deviceContext, caps, null);
                if (!check.Success) throw new Exception(check.ErrorText);
                LocalProfile frozenLocal = current;
                DesignProfile frozenProfile = current.EffectiveProfile();
                DeviceContext frozenDevice = deviceContext;
                string frozenKey = deviceKey;
                int frozenPort = (int)maskPort.Value;
                CalibrationEvaluation frozenEval = CalibrationManager.Evaluate(frozenLocal, frozenDevice);
                var frozenPoints = new Dictionary<string, int[]>(StringComparer.Ordinal);
                foreach (var kv in frozenEval.Points) frozenPoints[kv.Key] = new[] { kv.Value[0], kv.Value[1] };
                try { if (finishing != null) await finishing; } catch { }
                if (token != runRequest || closing || IsDisposed) { if (!IsDisposed && !closing) Note("已取消启用。"); return; }
                pending = new Mask(frozenPort);
                try { await pending.Open(addr, frozenDevice.Width, frozenDevice.Height); }
                catch { pending.Dispose(); pending = null; throw; }
                if (token != runRequest || closing || IsDisposed || current != frozenLocal || deviceContext != frozenDevice || deviceKey != frozenKey || addressBox.Text.Trim() != addr || (int)maskPort.Value != frozenPort) {
                    pending.Dispose(); pending = null; if (!IsDisposed && !closing) Note("已取消启用，手机触点未激活。"); return;
                }
                int g = ++generation;
                var built = RuntimeFactory.Build(frozenProfile, frozenPoints, frozenDevice.Width, frozenDevice.Height, caps, delegate(TouchOutput o) { if (channel != null) channel.Send(ToTouch(o)); AppendOutput(o); });
                if (!built.Success) { pending.Dispose(); pending = null; throw new Exception(built.ErrorText); }
                channel = pending; pending = null;
                channel.Lost = delegate(string msg) { if (!IsDisposed && !closing) BeginInvoke(new Action(delegate { if (g == generation) StopRun(msg); })); };
                channel.Rotated = delegate { if (g == generation) StopRun("画面尺寸变化，已尝试释放触点，请重新检查标定"); };
                runningSession = built.Session; Compact(true); btnStop.Enabled = true; heldLabel.Text = "";
                var watching = channel.Watch(); Note("已启用真机：保持本窗口焦点，F12 / Esc 停止。失焦、断线或旋转会停止发送。" + (built.Warnings.Count > 0 ? " 提示：" + string.Join("；", built.Warnings.ToArray()) : ""));
            }
            btnStop.Focus();
        } catch (Exception ex) {
            if (pending != null) { pending.Dispose(); pending = null; }
            if (token == runRequest && !closing) {
                if (channel != null) { channel.Dispose(); channel = null; }
                runningSession = null; Compact(false); btnStop.Enabled = false; Note(ex.Message);
            }
        }
        finally { busy = false; }
    }
    void StopRun(string msg) {
        generation++; runRequest++; capturePort = null;
        var s = runningSession; runningSession = null;
        if (s != null) s.ReleaseAll();
        if (channel != null) { try { finishing = channel.Finish(); } catch { } channel = null; }
        btnStop.Enabled = false; heldLabel.Text = "";
        if (compact) Compact(false);
        RefreshAll(); Note(msg);
    }
    async void OnClosing(object sender, FormClosingEventArgs e) {
        if (closing) return;
        e.Cancel = true; closing = true; capturePort = null; runRequest++; StopRun("正在关闭"); try { await finishing; } catch { } Close();
    }
    protected override void OnResize(EventArgs e) { base.OnResize(e); Arrange(); }
    protected override void OnFormClosed(FormClosedEventArgs e) { if (screenshotBitmap != null) { screenshotBitmap.Dispose(); screenshotBitmap = null; } base.OnFormClosed(e); }

    string MouseName(int msg, IntPtr wParam, bool down) {
        if (down) {
            switch (msg) { case 0x201: return "mouse:Left"; case 0x204: return "mouse:Right"; case 0x207: return "mouse:Middle"; case 0x20B: int b = (int)((wParam.ToInt64() >> 16) & 0xFFFF); return b == 1 ? "mouse:X1" : b == 2 ? "mouse:X2" : null; }
        } else {
            switch (msg) { case 0x202: return "mouse:Left"; case 0x205: return "mouse:Right"; case 0x208: return "mouse:Middle"; case 0x20C: int b = (int)((wParam.ToInt64() >> 16) & 0xFFFF); return b == 1 ? "mouse:X1" : b == 2 ? "mouse:X2" : null; }
        }
        return null;
    }
    bool IsInputSurface(IntPtr hwnd) {
        Control c = Control.FromHandle(hwnd);
        while (c != null) {
            if (c is ButtonBase || c is TextBoxBase || c is ComboBox || c is ListBox || c is NumericUpDown || c is TabControl) return false;
            if (c == this) return true; c = c.Parent;
        }
        return true;
    }
    void CaptureInput(string raw) {
        string canonical, err; if (!InputCode.TryNormalize(raw, out canonical, out err)) { Note("不可绑定：" + err); capturePort = null; RefreshDetails(); return; }
        string port = capturePort; capturePort = null;
        try { current.SetBinding(port, canonical); bool saved = Persist(); RefreshAll(); if (saved) Note("已更新本地绑定 " + port + " → " + canonical + "；如与公共基线相同则自动清除个人覆盖。"); }
        catch (Exception ex) { Note(ex.Message); RefreshDetails(); }
    }
    public bool PreFilterMessage(ref Message m) {
        if (ActiveForm != this) return false;
        int msg = m.Msg; bool sysKd = msg == 0x104, sysKu = msg == 0x105;
        bool kd = msg == 0x100 || sysKd, ku = msg == 0x101 || sysKu; bool md = msg == 0x201 || msg == 0x204 || msg == 0x207 || msg == 0x20B; bool mu = msg == 0x202 || msg == 0x205 || msg == 0x208 || msg == 0x20C;
        Keys reported = (Keys)m.WParam.ToInt32();
        // Alt arrives as WM_SYSKEYDOWN/WM_SYSKEYUP with VK_MENU (or VK_LMENU/VK_RMENU).
        bool altKey = reported == Keys.Menu || reported == Keys.LMenu || reported == Keys.RMenu;
        if (capturePort != null) {
            if (mu) return true;
            if (md) { string mn = MouseName(msg, m.WParam, true); if (mn != null) CaptureInput(mn); return true; }
            if (ku) return true;
            if (kd) {
                if (sysKd && !altKey) return false; // leave Alt+other shortcuts to Windows
                Keys key = altKey ? Keys.Menu : reported;
                if (key == Keys.Escape) { capturePort = null; Note("已取消改键。"); RefreshDetails(); return true; }
                if ((m.LParam.ToInt64() & (1L << 30)) != 0) return true;
                CaptureInput("keyboard:" + key.ToString()); return true;
            }
            return false;
        }
        if (busy && runningSession == null && kd) {
            Keys pendingKey = altKey ? Keys.Menu : reported;
            if (pendingKey == Keys.F12 || pendingKey == Keys.Escape) { runRequest++; Note("已取消启用。"); return true; }
        }
        if (runningSession != null) {
            if (kd || ku) {
                Keys key = altKey ? Keys.Menu : reported;
                if (kd && (key == Keys.F12 || key == Keys.Escape)) { StopRun("已停止键位"); return true; }
                string canonical;
                if (!InputCode.TryNormalize("keyboard:" + key.ToString(), out canonical)) return false;
                // A held key surviving a stop must be released and pressed again before takeover.
                if (kd && (m.LParam.ToInt64() & (1L << 30)) != 0 && !runningSession.Owns(canonical)) return true;
                if (runningSession.Feed(canonical, kd)) { UpdateHeld(); return true; }
                return false;
            }
            if (md || mu) {
                string mn = MouseName(msg, m.WParam, md); if (mn == null) return false;
                // Release first: the pointer may have moved over a button or outside the capture surface.
                if (mu) {
                    if (!runningSession.Owns(mn)) return false;
                    runningSession.Feed(mn, false); UpdateHeld(); return true;
                }
                if (!IsInputSurface(m.HWnd)) return false;
                runningSession.Feed(mn, true); UpdateHeld(); return true;
            }
        }
        return false;
    }
}
