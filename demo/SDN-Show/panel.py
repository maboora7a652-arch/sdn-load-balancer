import gi, subprocess, json, socket, os, fcntl
from pathlib import Path
from urllib.request import build_opener, ProxyHandler
gi.require_version('Gtk','3.0')
gi.require_version('Vte','2.91')
from gi.repository import Gtk, Vte, GLib, Pango, Gdk
BASE=Path(__file__).resolve().parent
PROJECT='/home/fouad/sdn-project'
api=build_opener(ProxyHandler({}))
def status():
    with api.open('http://127.0.0.1:8080/sdn/status',timeout=.65) as r:
        return json.load(r)
def listening(port):
    try:
        with socket.create_connection(('127.0.0.1',port),timeout=.2):return True
    except OSError:return False
def script(key):return ['/bin/bash',str(BASE/'actions'/(key+'.sh'))]
class Panel(Gtk.Window):
    def __init__(self):
        super().__init__(title='SDN Demo   •   Grid  /  Fat-tree')
        self.set_default_size(1100,680)
        self.set_border_width(10)
        self.connect('delete-event',self.close_check)
        self.connect('destroy',lambda *_:Gtk.main_quit())
        self.active=set()
        self.topo=None
        self.pending=False
        self.tabs=Gtk.Notebook()
        self.terms={}
        self.msg=Gtk.Label(label='ابدأ بالكنترولر، ثم Grid. أدخل كلمة مرور sudo في تبويب Mininet عند الطلب.')
        self.msg.set_line_wrap(True)
        self.msg.set_max_width_chars(85)
        left=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=4)
        scroll=Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.AUTOMATIC)
        scroll.set_size_request(230,300)
        scroll.add(left)
        right=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=8)
        right.pack_start(self.msg,False,False,4)
        right.pack_start(self.tabs,True,True,0)
        box=Gtk.Box(spacing=10)
        box.pack_start(scroll,False,False,0)
        box.pack_start(right,True,True,0)
        self.add(box)
        for tab in ['Controller','Mininet','Dashboard','Status']:
            t=Vte.Terminal()
            t.set_size(55,18)
            t.set_font(Pango.FontDescription('Monospace 11'))
            t.set_scrollback_lines(20000)
            t.set_scroll_on_output(True)
            t.connect('child-exited',self.ended,tab)
            self.terms[tab]=t
            pane=Gtk.ScrolledWindow()
            pane.set_policy(Gtk.PolicyType.NEVER,Gtk.PolicyType.ALWAYS)
            pane.add(t)
            self.tabs.append_page(pane,Gtk.Label(label=tab))
        for group,items in [
          ('START',[('01   Controller','controller'),('02   Grid','grid'),('03   Dashboard ↗','dashboard'),('04   Status + PID','status'),('05   Ping all','ping'),('06   S1 flows','flows')]),
          ('GRID',[('07   Load balancing','balance'),('08   Recovery · H1 → H6','recover'),('Recovery · H2 → H6','alternate')]),
          ('SWITCH NETWORK',[('09   Exit Mininet','exit'),('10   Fat-tree','fattree')]),
          ('CALIBRATION',[('iperf3 · 1 run','one'),('iperf3 · 5 runs','five')]),
          ('OPTIONAL',[('TC · S1','tc1'),('TC · S2','tc2'),('S5–S6 ↓ Down','down'),('S5–S6 ↑ Up','up'),('iperf3 · Start server','server'),('iperf3 · Check LISTEN','listen'),('iperf3 · Send traffic','client'),('iperf3 · Server output','report')]),
          ('FINISH',[('Stop dashboard','stopDashboard'),('Stop controller','stopController')])]:
            title=Gtk.Label()
            title.set_markup('<b>'+group+'</b>')
            left.pack_start(title,False,False,6)
            for label,key in items:
                b=Gtk.Button(label=label)
                b.connect('clicked',lambda _,k=key:self.click(k))
                if key in ['controller','ping','fattree']:b.get_style_context().add_class('suggested-action')
                left.pack_start(b,False,False,0)
        self.terms['Mininet'].connect('contents-changed',self.changed)
    def showtab(self,name):
        t=self.terms[name]
        self.tabs.set_current_page(list(self.terms).index(name))
        t.grab_focus()
        return t
    def prompt(self):
        t=self.terms['Mininet']
        x,y=t.get_cursor_position()
        return x in (8,9) and t.get_text_range(y,0,y,x,None,None)[0].strip()=='mininet>'
    def changed(self,t):
        if self.pending and (not self.prompt() or t.get_cursor_position()[1]!=self.sent_row):self.pending=False
        if not self.pending and self.prompt():self.msg.set_text('Mininet جاهز للأمر التالي. راجع النتيجة في الترمينال.')
    def ended(self,t,code,name):
        self.active.discard(name)
        if name=='Mininet':self.topo=None;self.pending=False
        t.feed(b'\r\n--- Session ended ---\r\n')
        if name!='Status':self.msg.set_text(name+' انتهت الجلسة. راجع الخرج في التبويب.')
    def launch(self,name,key):
        t=self.showtab(name)
        if name in self.active:return
        self.active.add(name)
        def started(term,pid,error,*_):
            if error:
                self.active.discard(name)
                self.msg.set_text(str(error))
        t.spawn_async(Vte.PtyFlags.DEFAULT,PROJECT,script(key),None,GLib.SpawnFlags.DEFAULT,None,None,-1,None,started,None)
    def browse(self,tries=30):
        if listening(8081):
            subprocess.Popen(['xdg-open','http://127.0.0.1:8081/'])
        elif tries and 'Dashboard' in self.active:GLib.timeout_add(250,self.browse,tries-1)
        else:self.msg.set_text('الداشبورد لم تستجب. راجع تبويب Dashboard.')
        return False
    def click(self,key):
        try:self.run(key)
        except Exception as e:self.msg.set_text(str(e))
    def run(self,key):
        if key=='status':return self.launch('Status',key)
        if key=='controller':
            if 'Controller' in self.active:return self.showtab('Controller')
            if listening(8080):raise ValueError('البورت 8080 مستخدم. افحص Status + PID قبل تشغيل كنترولر آخر.')
            self.msg.set_text('انتظر بدء الكنترولر ثم اضغط Grid.')
            return self.launch('Controller',key)
        if key=='dashboard':
            if not listening(8081):self.launch('Dashboard',key)
            return self.browse()
        if key.startswith('stop'):
            name=key[4:]
            if name not in self.active:raise ValueError('الجلسة دي مش شغالة من اللوحة.')
            if name=='Controller' and 'Mininet' in self.active:raise ValueError('اضغط Exit Mininet الأول وانتظر انتهاء الجلسة.')
            return self.showtab(name).feed_child(b'\x03')
        if key in ('grid','fattree'):
            if 'Mininet' in self.active:
                self.showtab('Mininet')
                raise ValueError('في شبكة مفتوحة. اضغط Exit Mininet وانتظر انتهاء الجلسة.')
            try:s=status()
            except OSError:raise ValueError('انتظر جاهزية الكنترولر على 8080 ثم جرّب تاني.')
            if any(s.get(k)!=0 for k in ('switches','links','hosts')):raise ValueError('انتظر وصول Switches / Links / Hosts إلى 0 / 0 / 0. راجع Status + PID.')
            self.topo=key
            self.msg.set_text('أدخل كلمة مرور sudo هنا لو اتطلبت، ثم راجع Status + PID.')
            return self.launch('Mininet',key)
        if 'Mininet' not in self.active:raise ValueError('افتح Grid أو Fat-tree من اللوحة الأول.')
        t=self.showtab('Mininet')
        if self.pending and t.get_cursor_position()[1]!=self.sent_row:self.pending=False
        if self.pending or not self.prompt():raise ValueError('انتظر ظهور mininet> وانتهاء الأمر الحالي.')
        if key in ('balance','recover','alternate','down','up','tc1','tc2') and self.topo!='grid':raise ValueError('الخطوة دي متاحة على Grid فقط.')
        if key in ('ping','balance','recover','alternate','one','five','server','client','down'):
            s=status()
            if not s.get('discovery_ready') or (s.get('switches'),s.get('links'))!=((6,7) if self.topo=='grid' else (20,32)):
                raise ValueError('الشبكة لسه مش مكتملة. راجع Status + PID وأعد الوصلة لو كانت مفصولة.')
        if key in ('down','recover','alternate'):
            dialog=Gtk.MessageDialog(transient_for=self,modal=True,message_type=Gtk.MessageType.QUESTION,buttons=Gtk.ButtonsType.YES_NO,text='تأكيد فصل S5–S6')
            dialog.format_secondary_text('أعد الوصلة بزر Up بعد العرض اليدوي.' if key=='down' else 'التجربة هتفصل الوصلة مؤقتًا وتحاول ترجعها تلقائيًا.')
            answer=dialog.run();dialog.destroy()
            if answer!=Gtk.ResponseType.YES or not self.prompt():return
        if key in ('ping','one','five','server','listen','client','report'):key=self.topo+'-'+key
        cmd=subprocess.check_output(script(key)).strip()
        if not cmd or b'\n' in cmd:raise ValueError('Invalid command')
        self.msg.set_text('تابع الخرج وانتظر رجوع mininet> قبل الخطوة التالية.')
        self.sent_row=t.get_cursor_position()[1]
        self.pending=True
        t.feed_child(cmd+b'\n')
    def close_check(self,*_):
        if self.active:self.msg.set_text('اقفل الشبكة بـ Exit Mininet ثم Stop dashboard وStop controller. انتظر انتهاء أي أمر شغال.')
        return bool(self.active)
if __name__=='__main__':
    lock=open(Path(GLib.get_user_runtime_dir())/'sdn-demo-panel.lock','a')
    try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:
        d=Gtk.MessageDialog(buttons=Gtk.ButtonsType.OK,text='لوحة SDN Demo مفتوحة بالفعل.')
        d.run();d.destroy()
    else:
        panel=Panel()
        panel.show_all()
        Gtk.main()
