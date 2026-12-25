using System;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

class Window : Form, IMessageFilter {
    readonly string file;
    Profile p=new Profile();
    readonly Panel setup=new Panel();
    readonly ComboBox target=new ComboBox();
    readonly CheckBox existing=new CheckBox(), hold=new CheckBox();
    readonly NumericUpDown port=new NumericUpDown();
    readonly TextBox pairing=new TextBox(), code=new TextBox();
    readonly Button[] keys=new Button[8], coords=new Button[8];
    readonly PictureBox image=new PictureBox();
    readonly Label status=new Label(), pressed=new Label();
    readonly Button stop=new Button();
    int capture=-1, point=-1;
    Driver driver;
    Mask channel;
    bool closing, busy;
    Task watching, finishing=Task.FromResult(0);

    [STAThread] static void Main() {
        Application.EnableVisualStyles();
        using(var w=new Window()) { Application.AddMessageFilter(w); Application.Run(w); }
    }
    T Put<T>(T c,string text,int x,int y,int w,int h) where T:Control {
        c.Text=text; c.SetBounds(x,y,w,h); setup.Controls.Add(c); return c;
    }
    Button Btn(string text,int x,int y,int w,Action action) {
        var b=Put(new Button(),text,x,y,w,32); b.Click+=delegate { action(); }; return b;
    }
    void Note(string msg) { status.Text=msg; }
    int Port { get { return (int)port.Value; } }
    public Window(string configFile=null) {
        file=configFile ?? Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"profile.json");
        Text="飞车键位  /  远程 ADB"; Font=new Font("Microsoft YaHei UI",9.5f);
        AutoScaleMode=AutoScaleMode.None; AutoScroll=true; ClientSize=new Size(920,603);
        StartPosition=FormStartPosition.CenterScreen;
        BackColor=Color.FromArgb(244,247,246); ForeColor=Color.FromArgb(20,53,51);
        setup.SetBounds(0,0,920,504); Controls.Add(setup);
        Note("先运行本机 Scrcpy Mask。可直接离线试键，Esc 或 F12 立即停止。");
        if(File.Exists(file)) try {
            var saved=new JavaScriptSerializer().Deserialize<Profile>(File.ReadAllText(file)); saved.Validate(false); p=saved;
        } catch { Note("配置读取失败，已使用经典预设"); }
        Put(new Label(),"远程 ADB   /   手机连接地址",17,14,247,22);
        Put(existing,"已有 ADB 设备",274,10,144,25); existing.Checked=p.Existing;
        Put(new Label(),"本机 Mask 端口",439,14,124,22);
        Put(port,"",562,10,86,27); port.Minimum=1; port.Maximum=65535; port.Value=p.Port;
        Put(target,p.Address,17,41,322,28);
        Btn("刷新设备",348,38,94,()=>Run(async m=>{
            var list=await m.List(); target.Items.Clear();
            foreach(var d in list.adb_devices) target.Items.Add(d.id);
            existing.Checked=true; Note("请从上方下拉框选择已授权设备，再点击连接投屏");
        }));
        Btn("连接投屏",451,38,112,()=>Run(async m=>{
            await m.Mirror(target.Text.Trim(),existing.Checked); Note("请确认 Mask 已显示游戏，进入横屏赛道后点读取截图");
        }));
        Btn("读取截图",574,38,106,()=>Run(async m=>{
            var bitmap=await m.Screenshot(target.Text.Trim());
            if(bitmap.Width<=bitmap.Height || bitmap.Width>16384){bitmap.Dispose();throw new Exception("请先进入横屏游戏");}
            if(image.Image!=null) image.Image.Dispose(); image.Image=bitmap;
            if(p.Width!=bitmap.Width || p.Height!=bitmap.Height) foreach(var b in p.Map) b.X=b.Y=-1;
            p.Width=bitmap.Width; p.Height=bitmap.Height; RefreshMap(); Note("点击左侧坐标框，再点击截图中对应按钮的中心");
        }));
        Btn("保存设置",789,38,112,()=>Run(m=>{Save(); Note("已保存 profile.json");return Task.FromResult(0);}));
        Put(new Label(),"首次无线配对",17,84,108,23);
        Put(pairing,"",125,80,208,28); Put(code,"",341,80,91,28); code.UseSystemPasswordChar=true; code.MaxLength=6;
        Btn("配对",443,76,83,()=>Run(async m=>{
            string pin=code.Text; code.Clear(); await m.Pair(pairing.Text.Trim(),pin);
            Note("配对请求成功，请在上方填写无线调试的连接地址");
        }));
        Put(new Label(),"左填配对 IP:端口，右填六位码。上方用连接端口。",536,84,376,25);
        Put(new Label(),"动作          按键              截图坐标",17,128,265,24);
        for(int i=0;i<8;i++) {
            int n=i,y=154+i*36;
            Put(new Label(),p.Map[i].Role,17,y+5,76,24);
            keys[i]=Btn("",94,y,77,()=>{capture=n;point=-1;Note("请按新键。Esc 取消，退格可禁用横滑修饰键");});
            coords[i]=Btn("",176,y,110,()=>{capture=-1;point=n;Note("请在右侧截图点选「"+p.Map[n].Role+"」");});
        }
        Put(hold,"持续键发送独立触摸",17,450,178,27); hold.Checked=p.HoldTouch;
        hold.CheckedChanged+=delegate { p.HoldTouch=hold.Checked; point=-1;RefreshMap(); };
        Btn("重置键位",195,445,91,()=>{var preset=Profile.Classic();for(int i=0;i<8;i++)p.Map[i].Key=preset[i].Key; hold.Checked=false; capture=point=-1;RefreshMap();});
        Put(new Label(),"截图标定  /  点击左边的按键可改键。持续键默认只记录按住状态。",305,128,596,25);
        Put(image,"",305,154,596,319); image.BackColor=Color.FromArgb(26,53,57); image.SizeMode=PictureBoxSizeMode.Zoom;
        image.MouseClick+=Pick; image.Paint+=Draw;
        var test=Btn("离线试键",17,514,112,()=>Start(false));
        var play=Btn("启用真机",138,514,112,()=>Start(true));
        setup.Controls.Remove(test);setup.Controls.Remove(play); Controls.Add(test);Controls.Add(play);
        stop.Text="停止  F12"; stop.SetBounds(259,514,110,32);stop.Click+=delegate { Stop("已停用键位，投屏保持连接"); };Controls.Add(stop);
        pressed.SetBounds(382,518,523,27);Controls.Add(pressed);status.SetBounds(17,557,885,40);Controls.Add(status);
        Deactivate+=delegate {capture=point=-1; if(driver!=null) Stop("窗口失焦，已停止键位");};
        FormClosing+=async (s,e)=>{
            if(closing)return;
            e.Cancel=true;closing=true;Stop("正在停止");await Task.Yield();await finishing;Close();
        };
        RefreshMap();
    }
    void RefreshMap() {
        for(int i=0;i<8;i++) {
            var b=p.Map[i]; keys[i].Text=String.IsNullOrEmpty(b.Key)?"禁用":b.Key;
            coords[i].Enabled=p.Touch(i);
            coords[i].Text=!p.Touch(i)?"—":b.X<0?"标定":b.X+", "+b.Y;
        }
        image.Invalidate();
    }
    RectangleF Frame() {
        float scale=Math.Min((float)image.Width/p.Width,(float)image.Height/p.Height);
        float w=p.Width*scale,h=p.Height*scale;
        return new RectangleF((image.Width-w)/2,(image.Height-h)/2,w,h);
    }
    void Draw(object sender,PaintEventArgs e) {
        if(image.Image==null){e.Graphics.DrawString("连接投屏后，点击上方「读取截图」",Font,Brushes.White,150,144);return;}
        var f=Frame();
        for(int i=0;i<8;i++) if(p.Touch(i) && p.Map[i].X>=0) {
            var b=p.Map[i];float x=f.X+b.X*f.Width/p.Width,y=f.Y+b.Y*f.Height/p.Height;
            e.Graphics.FillEllipse(Brushes.Yellow,x-4,y-4,8,8);
            e.Graphics.DrawString(b.Key,Font,Brushes.Black,x+6,y-9);e.Graphics.DrawString(b.Key,Font,Brushes.Yellow,x+5,y-10);
        }
    }
    void Pick(object sender,MouseEventArgs e) {
        if(image.Image==null || point<0 || e.Button!=MouseButtons.Left)return;
        var f=Frame();if(!f.Contains(e.X,e.Y))return;
        var b=p.Map[point]; b.X=(int)((e.X-f.Left)*p.Width/f.Width); b.Y=(int)((e.Y-f.Top)*p.Height/f.Height);
        Note(b.Role+" 已标定，完成后请保存设置");point=-1; RefreshMap();
    }
    void Save() {
        p.Address=target.Text.Trim();p.Existing=existing.Checked;p.Port=Port;p.Validate(false);
        File.WriteAllText(file,new JavaScriptSerializer().Serialize(p));
    }
    async void Run(Func<Mask,Task> action) {
        if(busy || driver!=null || closing)return;
        busy=true;capture=point=-1;Note("处理中…");setup.Enabled=false;
        try { using(var m=new Mask(Port)) await action(m); }
        catch(Exception e){Note(e.Message);}
        finally {busy=false;setup.Enabled=true;}
    }
    Rectangle normalBounds;
    void Compact(bool enabled) {
        if(enabled) {
            normalBounds=Bounds;
            setup.Visible=false; AutoScroll=false; MaximizeBox=false;
            WindowState=FormWindowState.Normal;
            foreach(Control c in Controls) if(c!=setup) c.Top-=504;
            ClientSize=new Size(920,99);
            var area=Screen.FromControl(this).WorkingArea;
            Location=new Point(area.Left+Math.Max(0,(area.Width-Width)/2),area.Bottom-Height);
            TopMost=true;
        } else {
            TopMost=false; MaximizeBox=true;
            foreach(Control c in Controls) if(c!=setup) c.Top+=504;
            Bounds=normalBounds; setup.Visible=true; AutoScroll=true;
        }
    }
    int generation;
    async void Start(bool live) {
        if(driver!=null || busy || closing)return;
        busy=true;int g=++generation;setup.Enabled=false;capture=point=-1;
        Mask m=null;
        try {
            await finishing;
            if(live){
                p.Address=target.Text.Trim();p.Validate(true);Note("正在核对投屏设备…");
                m=new Mask(Port);await m.Open(p);
            }
            if(g!=generation || closing || ActiveForm!=this) throw new Exception("启用已取消，请保持本窗口在前台");
            driver=new Driver(p,live,(ev,name)=>{
                if(live)channel.Send(ev);
                else Note("模拟触点 "+ev.pointer_id+"   "+ev.action+"   "+name);
            });
            if(live){
                channel=m;m=null;
                channel.Lost=msg=>{ if(!IsDisposed && !closing) BeginInvoke(new Action(()=>{if(g==generation)Stop(msg);})); };
                channel.Rotated=()=>{ if(g==generation) Stop("画面尺寸变化，已尝试释放触点，请重新检查标定"); };
                Compact(true);
                if(channel==null) return;
                watching=channel.Watch();
                if(driver==null) return;
            }
            stop.Focus();Note(live?"已启用真机，保持本窗口焦点，F12 停止":"离线模式，按键不会发送到手机，F12 停止");
        } catch(Exception e) { if(m!=null)m.Dispose();setup.Enabled=true;Note(e.Message); }
        finally {busy=false;}
    }
    void Stop(string reason) {
        generation++;capture=point=-1;
        if(driver!=null){driver.Release();driver=null;}
        if(channel!=null){finishing=channel.Finish();channel=null;Compact(false);}
        pressed.Text="";setup.Enabled=!busy;Note(reason);
    }
    public bool PreFilterMessage(ref Message msg) {
        if(ActiveForm!=this || (msg.Msg!=0x100 && msg.Msg!=0x101))return false;
        var key=(Keys)msg.WParam.ToInt32();bool down=msg.Msg==0x100;
        if(down && (key==Keys.F12 || key==Keys.Escape)){Stop("已停止");return true;}
        if(down && (msg.LParam.ToInt64() & (1L<<30))!=0 && (driver!=null || capture>=0))return true;
        if(capture>=0 && down) {
            var b=p.Map[capture];string old=b.Key;
            b.Key=(capture==7 && key==Keys.Back)?"":key.ToString();
            try {p.Validate(false);Note("键位已更新，完成后请保存设置");}
            catch(Exception e){b.Key=old;Note(e.Message);}
            capture=-1;RefreshMap();return true;
        }
        if(driver==null)return false;
        if(driver.Change(key,down))pressed.Text="按住    "+driver.Held;
        return true;
    }
}
