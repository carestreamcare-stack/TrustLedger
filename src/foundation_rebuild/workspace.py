# SPDX-License-Identifier: MPL-2.0
"""Application-level three-column workspace and non-record display preferences."""
import json,os,uuid
import tkinter as tk
from tkinter import ttk
from .table_display import preference_path,load_preferences,registry_preferences


def fit_panel_labels(panel):
    def fit(event):
        width=max(120,event.width-8)
        for child in panel.winfo_children():
            if child.winfo_class()=='TLabel' and str(child.cget('wraplength'))!=str(width):
                child.configure(wraplength=width)
    panel.bind('<Configure>',fit,add='+')


class WrapToolbar(ttk.Frame):
    """Wrap existing controls within their workspace, retaining every command."""
    def __init__(self,parent,**kwargs):
        super().__init__(parent,**kwargs);self.controls=None;self.signature=None;self.pending=None
        self.bind('<Configure>',lambda e:self.schedule());self.bind('<Destroy>',self.disposed)
        self.schedule()

    def disposed(self,event):
        if event.widget is self and self.pending:self.after_cancel(self.pending);self.pending=None

    def schedule(self):
        if not self.pending:self.pending=self.after_idle(self.reflow)

    def reflow(self):
        self.pending=None
        if not self.winfo_exists():return
        if self.controls is None:
            self.controls=list(self.pack_slaves())
            for control in self.controls:control.pack_forget()
        width=max(1,self.winfo_width());sizes=tuple((w.winfo_reqwidth(),w.winfo_reqheight()) for w in self.controls)
        signature=(width,sizes)
        if signature==self.signature:return
        self.signature=signature;used=0;y=2;row_height=0;positions=[]
        for widget,(size,height) in zip(self.controls,sizes):
            if used and used+size+6>width:
                y+=row_height+4;used=0;row_height=0
                if positions and widget.winfo_class()=='TCheckbutton' and positions[-1][3]+size+12<=width:
                    previous,_,_,pw,ph=positions.pop();positions.append((previous,0,y,pw,ph));used=pw+6;row_height=ph
            positions.append((widget,used,y,min(size,width),height));used+=size+6;row_height=max(row_height,height)
        # Grid column widths are shared across rows and can push a wrapped row
        # outside the workspace. Independent positions avoid that coupling.
        for widget,x,top,size,height in positions:widget.place(x=x,y=top,width=size,height=height)
        self.configure(height=y+row_height+2)


class Workspace:
    def __init__(self,app):
        self.app=app;self.path=preference_path(app.registry)
        saved=registry_preferences(app.registry).get('_workspace',{})
        if not isinstance(saved,dict):saved={}
        self.scale=max(.8,app.winfo_fpixels('1i')/96)
        self.state={'version':1,'sidebar':self.number(saved.get('sidebar'),250*self.scale),'previews':{}}
        window=saved.get('window',{});self.state['window']=dict(window) if isinstance(window,dict) else {}
        self.ready=False;self.window_job=None;self.start_job=None;self.divider_job=None
        self.restore_window()
        self.visible_vars={};self.frames={};self.section=None;self.pending=None;self.dragged=None
        for key in ('Exhibits','Minutes','Schedules'):
            prior=saved.get('previews',{});prior=prior.get(key,{}) if isinstance(prior,dict) else {}
            if not isinstance(prior,dict):prior={}
            visible=prior.get('visible',True);visible=visible if isinstance(visible,bool) else True
            self.state['previews'][key]={'width':self.number(prior.get('width'),420*self.scale),'visible':visible}
            self.visible_vars[key]=tk.BooleanVar(app,value=visible)
        self.layout=ttk.Panedwindow(app,orient='horizontal');self.layout.pack(fill='both',expand=True)
        self.sidebar=ttk.Frame(self.layout,padding=(8,4));self.main=ttk.Frame(self.layout,padding=(8,4));self.preview_host=ttk.Frame(self.layout)
        self.layout.add(self.sidebar,weight=0);self.layout.add(self.main,weight=1)
        self.layout.bind('<ButtonPress-1>',self.press,add='+');self.layout.bind('<ButtonRelease-1>',self.release,add='+')
        app.bind('<Configure>',self.resized,add='+');app.bind('<Map>',self.mapped,add='+');app.bind('<Destroy>',self.destroyed,add='+');self.schedule()

    @staticmethod
    def number(value,default):
        return float(value) if isinstance(value,(int,float)) and not isinstance(value,bool) and 0<value<10000 else default

    def register(self,key,widget):self.frames[key]=widget

    def active(self):return self.section is not None and self.visible_vars[self.section].get()

    def activate(self,key):
        if key==self.section:return
        if self.section in self.frames:self.frames[self.section].pack_forget()
        self.section=key
        if key in self.frames:self.frames[key].pack(fill='both',expand=True)
        self.update_visibility();self.schedule()

    def toggle(self,key=None):
        key=key or self.section
        if key:
            self.state['previews'][key]['visible']=self.visible_vars[key].get()
            self.update_visibility();self.schedule();self.save()

    def update_visibility(self):
        present=str(self.preview_host) in tuple(map(str,self.layout.panes()))
        if self.active() and not present:self.layout.add(self.preview_host,weight=0)
        elif not self.active() and present:self.layout.forget(self.preview_host)

    def restore_window(self):
        window=self.state['window'];screen_w=self.app.winfo_screenwidth();screen_h=self.app.winfo_screenheight()
        if 'width' not in window or 'height' not in window:return
        width=min(self.number(window.get('width'),1440),max(800,screen_w-32))
        height=min(self.number(window.get('height'),860),max(460,screen_h-80))
        def position(key,maximum):
            value=window.get(key,20)
            return max(0,min(int(value) if isinstance(value,(int,float)) and not isinstance(value,bool) else 20,max(0,int(maximum))))
        self.app.geometry(f'{round(width)}x{round(height)}+{position("x",screen_w-width)}+{position("y",screen_h-height-40)}')

    def mapped(self,event):
        if event.widget is not self.app or self.ready or self.start_job is not None:return
        self.start_job=self.app.after_idle(self.finish_startup)

    def finish_startup(self):
        self.start_job=None
        if self.state['window'].get('maximized') is True and self.app.tk.call('tk','windowingsystem')=='win32':self.app.state('zoomed')
        self.ready=True;self.schedule()

    def remember_window(self):
        self.window_job=None
        if not self.ready or not self.app.winfo_viewable():return
        state=self.app.state()
        if state=='normal':
            self.state['window']=dict(width=self.app.winfo_width(),height=self.app.winfo_height(),x=self.app.winfo_x(),y=self.app.winfo_y(),maximized=False)
        elif state=='zoomed':self.state['window']['maximized']=True
        else:return
        self.save()

    def resized(self,event):
        if event.widget is self.app:
            self.schedule()
            if self.ready:
                if self.app.state()=='normal' and self.app.winfo_viewable():
                    self.state['window']=dict(width=self.app.winfo_width(),height=self.app.winfo_height(),x=self.app.winfo_x(),y=self.app.winfo_y(),maximized=False)
                if self.window_job is not None:self.app.after_cancel(self.window_job)
                self.window_job=self.app.after(200,self.remember_window)

    def schedule(self):
        if self.pending is None:
            self.attempts=0;self.pending=self.app.after_idle(self.apply)

    def apply(self):
        self.pending=None;total=self.layout.winfo_width()
        if total<100:return  # Configure will retry after native geometry exists.
        scale=self.scale;visible=self.active()
        main_min=min(360*scale,total*.42);preview_min=min(260*scale,total*.26) if visible else 0
        sidebar_min=min(200*scale,total*.22)
        sidebar_max=max(sidebar_min,min(420*scale,total-main_min-preview_min-12))
        sidebar=max(sidebar_min,min(self.state['sidebar'],sidebar_max))
        self.layout.sashpos(0,round(sidebar))
        if visible:
            width=max(preview_min,min(self.state['previews'][self.section]['width'],total-sidebar-main_min-12))
            self.layout.sashpos(1,round(total-width))
        targets=(round(sidebar),round(total-width) if visible else None)
        # A newly added pane and wrapping toolbars can change requested geometry
        # later in the same idle cycle. Verify after that geometry has settled.
        if self.pending is not None:self.app.after_cancel(self.pending)
        self.pending=self.app.after_idle(lambda:self.verify(targets))

    def verify(self,targets):
        self.pending=None
        different=abs(self.layout.sashpos(0)-targets[0])>1
        if targets[1] is not None and self.active():different|=abs(self.layout.sashpos(1)-targets[1])>1
        if different and getattr(self,'attempts',0)<4:
            self.attempts=getattr(self,'attempts',0)+1;self.pending=self.app.after_idle(self.apply)

    def press(self,event):
        index=self.layout.identify(event.x,event.y)
        self.dragged=int(index) if str(index).isdigit() else None

    def release(self,event):
        index=self.dragged;self.dragged=None
        if index is not None:
            if self.divider_job is not None:self.app.after_cancel(self.divider_job)
            def remember():
                self.divider_job=None;self.remember_divider(index)
            self.divider_job=self.app.after_idle(remember)

    def remember_divider(self,index):
        if index==0:self.state['sidebar']=self.layout.sashpos(0)
        elif index==1 and self.active():self.state['previews'][self.section]['width']=self.layout.winfo_width()-self.layout.sashpos(1)
        else:return
        self.schedule();self.save()

    def save(self):
        settings=registry_preferences(self.app.registry);settings['_workspace']=self.state
        self.path.parent.mkdir(parents=True,exist_ok=True);pending=self.path.with_name('table-display-'+uuid.uuid4().hex+'.pending')
        try:
            pending.write_text(json.dumps(settings,indent=2),encoding='utf-8');os.replace(pending,self.path)
        finally:pending.unlink(missing_ok=True)

    def flush(self):
        if self.window_job is not None:self.app.after_cancel(self.window_job);self.window_job=None
        self.remember_window()
        self.save()

    def destroyed(self,event):
        if event.widget is self.app:
            for name in ('pending','window_job','start_job','divider_job'):
                job=getattr(self,name,None)
                if job is not None:self.app.after_cancel(job);setattr(self,name,None)
