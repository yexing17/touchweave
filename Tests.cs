using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

class Tests {
    static int count;
    static void Check(bool ok,string name){ if(!ok)throw new Exception(name); Console.WriteLine("OK "+name);count++; }
    static void Reject(Action test,string name){try{test();}catch{Check(true,name);return;}throw new Exception(name);}
    [STAThread] static void Main(string[] args){
        if(args.Length>0){Network(int.Parse(args[0])).GetAwaiter().GetResult();return;}
        var temp=System.IO.Path.Combine(System.IO.Path.GetTempPath(),Guid.NewGuid()+".json");
        using(var w=new Window(temp)) {
            Check(w.Controls.Count>0,"desktop form initializes");
            var flags=System.Reflection.BindingFlags.Instance|System.Reflection.BindingFlags.NonPublic;
            var panel=w.Controls.OfType<Panel>().Single();
            var buttons=panel.Controls.OfType<Button>().ToList();
            w.StartPosition=FormStartPosition.Manual;w.Location=new System.Drawing.Point(-3000,-3000);
            w.Show();w.Activate();Application.DoEvents();
            buttons.Single(b=>b.Text=="Q").PerformClick();
            var msg=Message.Create(w.Handle,0x100,(IntPtr)Keys.Z,IntPtr.Zero);
            w.PreFilterMessage(ref msg);
            buttons.Single(b=>b.Text=="保存设置").PerformClick();
            Check(buttons.Any(b=>b.Text=="Z"),"remap in desktop UI");
            w.Controls.OfType<Button>().Single(b=>b.Text=="离线试键").PerformClick();
            w.PreFilterMessage(ref msg);
            Check(w.Controls.OfType<Label>().Any(l=>l.Text.Contains("Down")),"offline input in desktop UI");
            w.Controls.OfType<Button>().Single(b=>b.Text.Contains("F12")).PerformClick();
            var compact=w.GetType().GetMethod("Compact",flags);
            compact.Invoke(w,new object[]{true});Application.DoEvents();
            Check(w.TopMost && w.ClientSize.Height==99 && Form.ActiveForm==w,"compact mode retains focus");
            compact.Invoke(w,new object[]{false});w.Hide();
        }
        using(var w=new Window(temp))Check(w.Controls.OfType<Panel>().Single().Controls.OfType<Button>().Any(b=>b.Text=="Z"),"saved remap reopens");
        System.IO.File.Delete(temp);
        var p=new Profile();var log=new List<string>();
        var d=new Driver(p,false,(e,n)=>log.Add(e.pointer_id+e.action));
        Action<Keys> press=k=>d.Change(k,true), up=k=>d.Change(k,false);
        Action<Keys> tap=k=>{press(k);up(k);};
        press(Keys.W);press(Keys.W);press(Keys.Q);press(Keys.Q);tap(Keys.E);tap(Keys.Up);tap(Keys.Up);up(Keys.Q);up(Keys.W);
        Check(String.Join(" ",log)=="2Down 3Down 3Up 4Down 4Up 4Down 4Up 2Up","W hold + Q E Up Up, repeat suppression");log.Clear();
        press(Keys.Right);press(Keys.Space);tap(Keys.Left);up(Keys.Right);up(Keys.Space);
        Check(String.Join(" ",log)=="1Down 1Move 1Move 1Up","same finger return");log.Clear();
        press(Keys.Left);press(Keys.Right);up(Keys.Left);up(Keys.Right);
        Check(String.Join(" ",log)=="1Down 1Up 1Down 1Up","ordinary reversal");log.Clear();
        press(Keys.Q);press(Keys.Right);tap(Keys.Down);tap(Keys.Down);d.Release();d.Release();
        Check(String.Join(" ",log)=="2Down 1Down 5Down 5Up 5Down 5Up 1Up 2Up" && d.Held=="","double brake + release all");log.Clear();
        p.HoldTouch=true;p.Map[6].Key="R";p.Map[7].Key="";
        var js=new JavaScriptSerializer();p=js.Deserialize<Profile>(js.Serialize(p));
        d=new Driver(p,false,(e,n)=>log.Add(e.pointer_id+e.action));press(Keys.R);tap(Keys.Up);up(Keys.R);
        Check(String.Join(" ",log)=="6Down 4Down 4Up 6Up","custom hold touch + JSON round trip");
        Reject(()=>p.Validate(true),"uncalibrated profile");p.Map[6].Key="Q";Reject(()=>p.Validate(false),"duplicate key");
        Mask.CheckAddress("192.168.0.2:34567");Reject(()=>Mask.CheckAddress("192.168.1.300:65536"),"bad endpoint");
        Reject(()=>Mask.Only(new[]{new DeviceInfo(),new DeviceInfo()},"abc"),"multi-device");
        Reject(()=>Mask.Only(new[]{new DeviceInfo{device_id="other",scid="1"}},"abc"),"wrong device");
        Console.WriteLine(count+" tests passed");
    }
    static async Task Network(int port){
        var p=new Profile {Width=2400,Height=1080,Address="192.0.2.1:32000"};
        foreach(var b in p.Map) {b.X=320;b.Y=280;}
        using(var m=new Mask(port)) {
            await m.Pair("192.0.2.1:31000","123456"); await m.Mirror(p.Address,false);
            await m.Open(p);var d=new Driver(p,true,(e,n)=>m.Send(e));
            d.Change(Keys.Q,true);d.Change(Keys.Q,false);await m.Finish();
        }
    }
}
