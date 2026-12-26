using System;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Drawing;
using System.Windows.Forms;

class UiTests {
    static int count;
    static void Check(bool ok, string name) { if (!ok) throw new Exception("失败：" + name); Console.WriteLine("OK " + name); count++; }
    static T Find<T>(Control root, string name) where T : Control {
        var found = root.Controls.Find(name, true); if (found.Length != 1 || !(found[0] is T)) throw new Exception("找不到控件 " + name);
        return (T)found[0];
    }
    static void Key(TouchWeaveWindow form, Keys key, bool down) {
        var msg = Message.Create(form.Handle, down ? 0x100 : 0x101, (IntPtr)(int)key, IntPtr.Zero);
        form.PreFilterMessage(ref msg);
    }
    static void SysKey(TouchWeaveWindow form, Keys key, bool down) {
        var msg = Message.Create(form.Handle, down ? 0x104 : 0x105, (IntPtr)(int)key, IntPtr.Zero);
        form.PreFilterMessage(ref msg);
    }
    static int LineCount(string log, string needle) { return log.Split('\n').Count(x => x.Contains(needle)); }
    [STAThread] static void Main() {
        string libPath = Path.Combine(Path.GetTempPath(), "touchweave-ui-" + Guid.NewGuid().ToString("N") + ".json");
        try {
            using (var w = new TouchWeaveWindow(libPath)) {
                w.StartPosition = FormStartPosition.Manual; w.Location = new System.Drawing.Point(-3000, -3000);
                w.Show(); w.Activate(); Application.DoEvents();
                Check(w.Library.Profiles.Count == 1 && w.Current != null, "UI 初始化空白本地方案");
                var isTcp = typeof(TouchWeaveWindow).GetMethod("IsTcpAddress", BindingFlags.Static | BindingFlags.NonPublic);
                Check((bool)isTcp.Invoke(null, new object[] { "192.168.99.232:5555" }) && (bool)isTcp.Invoke(null, new object[] { "192.168.1.20:37123" }) && !(bool)isTcp.Invoke(null, new object[] { "USBEXAMPLE01" }) && !(bool)isTcp.Invoke(null, new object[] { "adb-EXAMPLE01-test._adb-tls-connect._tcp" }), "UI 区分 USB 序列号与无线 IPv4:端口");
                Find<Button>(w, "btnLoadSample").PerformClick(); Application.DoEvents();
                Check(w.Library.Profiles.Count == 2 && w.Current.Public.Id == "reader-basic", "UI 加入阅读器示例方案");
                int modules = w.Current.Public.Modules.Count;
                Find<Button>(w, "btnAddModule").PerformClick(); Application.DoEvents();
                Check(w.Current.Public.Modules.Count == modules + 1, "UI 添加模块");
                Find<Button>(w, "btnCopyModule").PerformClick(); Application.DoEvents();
                Check(w.Current.Public.Modules.Count == modules + 2, "UI 复制模块");
                Find<Button>(w, "btnUndo").PerformClick(); Application.DoEvents();
                Check(w.Current.Public.Modules.Count == modules + 1, "UI 撤销复制");
                Check(File.Exists(libPath), "UI 本地库自动保存");
                // Add a valid binding to the new module, enable it, and test offline preview via real window messages.
                string newId = w.Current.Public.Modules.Last().Id;
                w.Current.SetBinding(newId + ".press", "keyboard:Left"); // conflicts with previous; use another key
                w.Current.SetBinding(newId + ".press", "keyboard:Z"); w.Current.SetPublicTarget(newId + ".point", 0.5, 0.5); w.Current.SetEnabled(newId, false);
                // Offline preview of reader sample (Left/Right)
                Find<Button>(w, "btnOffline").PerformClick(); Application.DoEvents(); w.Activate(); Application.DoEvents();
                Check(w.ClientSize.Height == 135 && Find<Button>(w, "btnStop").Enabled, "UI 离线预览进入紧凑置顶条");
                Key(w, Keys.Left, true); Key(w, Keys.Left, false); Key(w, Keys.Right, true); Key(w, Keys.Right, false);
                string log = Find<TextBox>(w, "logBox").Text;
                Check(log.Contains("Down") && log.Contains("previous.point") && log.Contains("next.point"), "UI 离线预览产生 contact 事件");
                Find<Button>(w, "btnStop").PerformClick(); Application.DoEvents();
                Check(!Find<Button>(w, "btnStop").Enabled && w.ClientSize.Height > 400, "UI 停止恢复编辑窗口");
                // Load QWE sample and verify W state + Up double click logs.
                Find<ComboBox>(w, "sampleCombo").SelectedIndex = 1; Find<Button>(w, "btnLoadSample").PerformClick(); Application.DoEvents();
                Check(w.Current.Public.Id == "qqspeed-classic", "UI 加入经典 QWE 示例");
                Find<TextBox>(w, "logBox").Text = "";
                Find<Button>(w, "btnOffline").PerformClick(); Application.DoEvents(); w.Activate(); Application.DoEvents();
                Key(w, Keys.W, true); Key(w, Keys.Q, true); Key(w, Keys.E, true); Key(w, Keys.E, false); Key(w, Keys.Up, true); Key(w, Keys.Up, false); Key(w, Keys.Up, true); Key(w, Keys.Up, false); Key(w, Keys.Q, false); Key(w, Keys.W, false);
                log = Find<TextBox>(w, "logBox").Text;
                Check(log.Split(new[] { "boost.point" }, StringSplitOptions.None).Length >= 4 && !log.Contains("hold.point"), "UI QWE 离线日志含两次小喷且 W 不产生触摸");
                Key(w, Keys.R, true); Key(w, Keys.R, false);
                var sysDown = Message.Create(w.Handle, 0x104, (IntPtr)(int)Keys.Menu, IntPtr.Zero); w.PreFilterMessage(ref sysDown);
                var sysUp = Message.Create(w.Handle, 0x105, (IntPtr)(int)Keys.Menu, IntPtr.Zero); w.PreFilterMessage(ref sysUp);
                log = Find<TextBox>(w, "logBox").Text;
                Check(log.Contains("reset.point") && log.Contains("skill.point"), "UI QWE 离线日志含复位 R 与技能 Alt");
                // T19: an owned key released while Alt is held must still raise; W state must be visible while held.
                Find<TextBox>(w, "logBox").Text = "";
                Key(w, Keys.Left, true); Key(w, Keys.Q, true); SysKey(w, Keys.Menu, true);
                SysKey(w, Keys.Left, false); SysKey(w, Keys.Q, false); SysKey(w, Keys.Menu, false);
                log = Find<TextBox>(w, "logBox").Text;
                Check(LineCount(log, "[keyboard:Left]") == 2 && LineCount(log, "Down") >= 3 && LineCount(log, "Up") >= 3, "UI T19 Alt 并发时交错松开方向与漂移");
                Check(LineCount(log, "[skill.point]") == 2 && log.Contains("[keyboard:Menu]"), "UI T19 Alt 技能可释放");
                var heldField = typeof(TouchWeaveWindow).GetField("heldLabel", BindingFlags.Instance | BindingFlags.NonPublic);
                Key(w, Keys.W, true); Application.DoEvents();
                Check(((Label)heldField.GetValue(w)).Text.Contains("keyboard:W"), "UI T20 状态键 W 按住时可见");
                Key(w, Keys.W, false); Application.DoEvents();
                Check(((Label)heldField.GetValue(w)).Text == "按住：" || !((Label)heldField.GetValue(w)).Text.Contains("keyboard:W"), "UI T20 状态键 W 松开后清除");
                Find<Button>(w, "btnStop").PerformClick(); Application.DoEvents();
                // T19 mouse release: the pointer may move from the input surface onto a button before release.
                w.Current.SetBinding("reset.press", "mouse:Left");
                Find<TextBox>(w, "logBox").Text = "";
                var btnOfflineNow = Find<Button>(w, "btnOffline");
                btnOfflineNow.PerformClick(); Application.DoEvents(); w.Activate(); Application.DoEvents();
                var stopButton = Find<Button>(w, "btnStop");
                var md = Message.Create(w.Handle, 0x201, (IntPtr)1, IntPtr.Zero); w.PreFilterMessage(ref md);
                var mu = Message.Create(stopButton.Handle, 0x202, IntPtr.Zero, IntPtr.Zero); w.PreFilterMessage(ref mu);
                log = Find<TextBox>(w, "logBox").Text;
                Check(LineCount(log, "reset.point") == 2 && LineCount(log, "[mouse:Left]") == 2, "UI T19 鼠标移到按钮上松开仍释放触点");
                stopButton.PerformClick(); Application.DoEvents();
                w.Current.SetBinding("reset.press", "keyboard:R");
                // Add custom binding through UI capture state: select added module row and click its bind button.
                Check(w.Current.Public.FindModule("pair") == null, "UI 模块库作用域独立");
                // Calibration tab smoke: full QWE screenshot matching the reference aspect; confirm every target.
                var setShot = typeof(TouchWeaveWindow).GetMethod("SetScreenshot", BindingFlags.Instance | BindingFlags.NonPublic);
                using (var bmp = new Bitmap(2400, 1080)) setShot.Invoke(w, new object[] { bmp, "127.0.0.1:5555" });
                Application.DoEvents();
                var calCombo = Find<ComboBox>(w, "calCombo");
                Check(calCombo.Items.Count == 8, "UI 截图加载后列出八个必要标定目标");
                var confirm = Find<Button>(w, "btnConfirmCal");
                for (int i = 0; i < calCombo.Items.Count; i++) { calCombo.SelectedIndex = i; Application.DoEvents(); if (confirm.Enabled) confirm.PerformClick(); Application.DoEvents(); }
                var dev = DeviceContext.FromFull("127.0.0.1:5555", 2400, 1080);
                Check(CalibrationManager.Evaluate(w.Current, dev).Ready, "UI 逐个确认公共位置后校准就绪");
                calCombo.SelectedIndex = 0; Application.DoEvents(); Find<Button>(w, "btnClearCal").PerformClick(); Application.DoEvents();
                Check(!CalibrationManager.Evaluate(w.Current, dev).Ready, "UI 清除单个校准后不能直接启用");
            }
            using (var w2 = new TouchWeaveWindow(libPath)) { Check(w2.Library.Profiles.Count == 3 && w2.Library.Profiles.Any(p => p.Public.Id == "reader-basic") && w2.Library.Profiles.Any(p => p.Public.Id == "qqspeed-classic") && w2.Current != null, "UI 重启加载本地库"); }
            string recoverPath = Path.Combine(Path.GetTempPath(), "touchweave-recover-" + Guid.NewGuid().ToString("N") + ".json");
            string recoverBackup = recoverPath + ".bak";
            try {
                var seed = new TouchWeaveLibrary(); seed.Add(new LocalProfile(SampleProfiles.Reader())); seed.Save(recoverBackup);
                File.WriteAllText(recoverPath, "broken-library", new System.Text.UTF8Encoding(false));
                byte[] broken = File.ReadAllBytes(recoverPath);
                using (var w3 = new TouchWeaveWindow(recoverPath)) {
                    w3.StartPosition = FormStartPosition.Manual; w3.Location = new Point(-3000, -3000); w3.Show(); Application.DoEvents();
                    Check(Find<Label>(w3, "statusLabel").Text.Contains("读取失败") && !w3.Library.Profiles.Any(p => p.Public.Id == "reader-basic"), "UI T21 读取失败进入保护模式而非覆盖");
                    Find<Button>(w3, "btnSave").PerformClick(); Application.DoEvents();
                    Check(File.ReadAllBytes(recoverPath).SequenceEqual(broken) && Find<Label>(w3, "statusLabel").Text.Contains("保护"), "UI T21 读取失败时保存不会覆盖原文件");
                    Find<Button>(w3, "btnRecover").PerformClick(); Application.DoEvents();
                    Check(w3.Library.Profiles.Any(p => p.Public.Id == "reader-basic") && TouchWeaveLibrary.Load(recoverPath).Profiles.Any(p => p.Public.Id == "reader-basic"), "UI T21 从备份恢复并写回可加载主文件");
                    Check(File.Exists(recoverBackup), "UI T21 恢复后保留备份");
                    w3.Close();
                }
            } finally {
                foreach (string f in new[] { recoverPath, recoverBackup }) if (File.Exists(f)) File.Delete(f);
            }
        } finally {
            if (File.Exists(libPath)) File.Delete(libPath);
            if (File.Exists(libPath + ".connection.json")) File.Delete(libPath + ".connection.json");
            if (File.Exists(libPath + ".bak")) File.Delete(libPath + ".bak");
        }
        Console.WriteLine(count + " UI tests passed");
    }
}
