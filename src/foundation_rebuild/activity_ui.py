# SPDX-License-Identifier: MPL-2.0
"""One read-only history window; no editing, deletion, or restore controls."""
import tkinter as tk
from tkinter import ttk
from .activity_history import ActivityHistory
from .ui import table,public_error


class ActivityWindow(tk.Toplevel):
    def __init__(self,app):
        super().__init__(app);self.app=app;self.title('Activity History');self.geometry('1120x720');self.minsize(760,500)
        self.transient(app)
        self.model=None;self.rows={};self.loading=True
        top=ttk.Frame(self,padding=10);top.pack(fill='x')
        ttk.Label(top,text='Activity History',font=('Segoe UI',13,'bold')).pack(side='left')
        ttk.Button(top,text='Close',command=self.destroy).pack(side='right')
        ttk.Button(top,text='Refresh',command=self.reload).pack(side='right',padx=8)
        filters=ttk.Frame(self,padding=(10,0));filters.pack(fill='x')
        self.search=tk.StringVar();self.trust=tk.StringVar(value='All trusts');self.kind=tk.StringVar(value='All');self.action=tk.StringVar(value='All')
        for caption,var,width in (('Trust',self.trust,23),('Record type',self.kind,18),('Action',self.action,15)):
            ttk.Label(filters,text=caption).pack(side='left',padx=(0,4))
            widget=ttk.Combobox(filters,textvariable=var,state='readonly',width=width);widget.pack(side='left',padx=(0,10))
            if var is self.trust:self.trust_control=widget
            elif var is self.kind:self.kind_control=widget
            else:self.action_control=widget
        second=ttk.Frame(self,padding=(10,6));second.pack(fill='x')
        ttk.Label(second,text='Search').pack(side='left');self.search_control=ttk.Entry(second,textvariable=self.search,width=30);self.search_control.pack(side='left',fill='x',expand=True,padx=(5,12))
        self.start=tk.StringVar();self.end=tk.StringVar()
        for caption,var in (('From',self.start),('To',self.end)):
            ttk.Label(second,text=caption).pack(side='left');ttk.Entry(second,textvariable=var,width=12).pack(side='left',padx=5)
        ttk.Label(second,text='YYYY-MM-DD').pack(side='left')
        panes=ttk.Panedwindow(self,orient='vertical');panes.pack(fill='both',expand=True,padx=10)
        upper=ttk.Frame(panes);lower=ttk.Frame(panes);panes.add(upper,weight=3);panes.add(lower,weight=2)
        self.tree=table(upper,{'time':('Date / time',150),'context':('Trust / organization',210),'kind':('Record type',120),'record':('Record',270),'action':('Action',95),'reason':('Explanation',180)})
        self.tree.configure(height=10);self.tree.bind('<<TreeviewSelect>>',lambda e:self.show())
        self.technical=tk.BooleanVar()
        ttk.Checkbutton(lower,text='Show technical details',variable=self.technical,command=self.show).pack(anchor='w',pady=(0,5))
        frame=ttk.Frame(lower);frame.pack(fill='both',expand=True)
        self.detail=tk.Text(frame,wrap='word',font=('Segoe UI',10),state='disabled',padx=8,pady=6,cursor='arrow',height=8)
        scroll=ttk.Scrollbar(frame,command=self.detail.yview);self.detail.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y');self.detail.pack(fill='both',expand=True)
        self.status=tk.StringVar();ttk.Label(self,textvariable=self.status,padding=10,wraplength=1060).pack(fill='x')
        for variable in (self.search,self.trust,self.kind,self.action,self.start,self.end):variable.trace_add('write',lambda *a:self.refresh())
        self.bind('<Destroy>',self.cleanup)
        self.bind('<Escape>',lambda e:self.destroy())
        self.reload()

    def cleanup(self,event):
        if event.widget is not self:return
        for variable in (self.search,self.trust,self.kind,self.action,self.start,self.end):
            for modes,callback in variable.trace_info():
                try:variable.trace_remove(modes,callback)
                except tk.TclError:pass

    def reload(self):
        import sqlite3
        self.loading=True
        try:
            self.model=ActivityHistory(self.app.registry.path)
            self.trust_choices={'All trusts':None}
            for key,name in sorted(self.model.trusts.items(),key=lambda pair:(pair[1].casefold(),pair[0])):
                caption=name;count=2
                while caption in self.trust_choices:caption=name+' ('+str(count)+')';count+=1
                self.trust_choices[caption]=key
            self.trust_control.configure(values=tuple(self.trust_choices))
            kinds=sorted({k for r in self.model.rows for k in r['record_types']});actions=sorted({r['action'] for r in self.model.rows})
            self.kind_control.configure(values=('All',*kinds));self.action_control.configure(values=('All',*actions))
            if self.trust.get() not in self.trust_choices:self.trust.set('All trusts')
            if self.kind.get() not in ('All',*kinds):self.kind.set('All')
            if self.action.get() not in ('All',*actions):self.action.set('All')
        except (OSError,ValueError,sqlite3.Error) as exc:
            self.status.set('History could not be read: '+public_error(exc));return
        finally:self.loading=False
        self.refresh()

    def refresh(self):
        if self.loading or self.model is None:return
        selected=self.tree.selection();self.tree.delete(*self.tree.get_children());self.rows={}
        try:rows=self.model.query(self.search.get(),self.trust_choices.get(self.trust.get()),self.kind.get(),self.action.get(),self.start.get(),self.end.get())
        except ValueError as exc:self.status.set(str(exc));self.show();return
        self.rows={r['key']:r for r in rows}
        for row in rows:self.tree.insert('','end',iid=row['key'],values=(row['display_time'],row['context'],row['record_type'],row['record_name'],row['action'],row['explanation']))
        if selected and selected[0] in self.rows:self.tree.selection_set(selected[0])
        self.status.set(str(len(rows))+' activity entries · Read-only · Zoned timestamps shown in local time; older unzoned times remain as recorded.')
        self.show()

    def show(self):
        selected=self.tree.selection();row=self.rows.get(selected[0]) if selected else None
        self.detail.configure(state='normal');self.detail.delete('1.0','end')
        self.detail.insert('1.0',self.model.details(row,self.technical.get()) if row else 'Select an activity to see its recorded details.')
        self.detail.configure(state='disabled')
