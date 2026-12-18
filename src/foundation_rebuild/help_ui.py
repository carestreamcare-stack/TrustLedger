# SPDX-License-Identifier: MPL-2.0
"""One read-only FAQ, using the application's ordinary Tk widgets and navigation."""
import tkinter as tk
from tkinter import ttk
from .help_content import ARTICLES,search
from .ui import existing_form,focus_window


def open_help(app):
    existing=existing_form(app,'HelpWindow',lambda window:True)
    return focus_window(existing) if existing else HelpWindow(app)


class HelpWindow(tk.Toplevel):
    def __init__(self,app):
        self.previous=app.grab_current();owner=self.previous.winfo_toplevel() if self.previous else app
        super().__init__(owner);self.app=app
        self.title('Help & Reference');self.geometry('940x640');self.minsize(620,400)
        self.transient(owner);self.grab_set();self.protocol('WM_DELETE_WINDOW',self.close)
        top=ttk.Frame(self,padding=8);top.pack(fill='x')
        ttk.Label(top,text='Search Help').pack(side='left');self.query=tk.StringVar()
        self.search_entry=ttk.Entry(top,textvariable=self.query);self.search_entry.pack(side='left',fill='x',expand=True,padx=8)
        panes=ttk.Panedwindow(self,orient='horizontal');panes.pack(fill='both',expand=True,padx=8)
        left=ttk.Frame(panes);right=ttk.Frame(panes);panes.add(left,weight=2);panes.add(right,weight=3)
        self.tree=ttk.Treeview(left,show='tree',selectmode='browse');scroll=ttk.Scrollbar(left,command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set);scroll.pack(side='right',fill='y');self.tree.pack(fill='both',expand=True)
        self.detail=tk.Text(right,wrap='word',state='disabled',padx=12,pady=8,font=('TkDefaultFont',11))
        scroll=ttk.Scrollbar(right,command=self.detail.yview);self.detail.configure(yscrollcommand=scroll.set);scroll.pack(side='right',fill='y');self.detail.pack(fill='both',expand=True)
        self.detail.tag_configure('heading',font=('TkDefaultFont',13,'bold'))
        self.related=ttk.Frame(right);self.related.pack(fill='x')
        bottom=ttk.Frame(self,padding=8);bottom.pack(fill='x')
        ttk.Label(bottom,text='Search FAQ content by keyword. F1 opens Help.',wraplength=500).pack(side='left')
        ttk.Button(bottom,text='Close',command=self.close).pack(side='right')
        ttk.Button(bottom,text='Glossary',command=self.glossary).pack(side='right',padx=6)
        self.articles={a[0]:a for a in ARTICLES}
        self.query.trace_add('write',lambda *args:self.refresh());self.tree.bind('<<TreeviewSelect>>',lambda e:self.show());self.tree.bind('<Return>',lambda e:self.show())
        self.bind('<Escape>',lambda e:self.close());self.refresh();self.search_entry.focus_set()

    def refresh(self,key=None):
        selected=self.tree.selection();key=key or (selected[0] if selected else None)
        self.tree.delete(*self.tree.get_children());rows=search(self.query.get());sections={}
        for article,section,title,body,related in rows:
            if section not in sections:
                group='section-'+str(len(sections));sections[section]=group;self.tree.insert('','end',iid=group,text=section,open=True)
            self.tree.insert(sections[section],'end',iid=article,text=title)
        if rows:self.tree.selection_set(key if key in {r[0] for r in rows} else rows[0][0])
        self.show()

    def navigate(self,key):
        self.query.set('');self.refresh(key);self.tree.see(key)

    def show(self):
        selection=self.tree.selection();row=self.articles.get(selection[0]) if selection else None
        self.detail.configure(state='normal');self.detail.delete('1.0','end')
        for widget in self.related.winfo_children():widget.destroy()
        if row:
            self.detail.insert('end',row[2]+'\n\n','heading');self.detail.insert('end',row[3])
            if row[0]=='location':
                from .runtime_paths import VERSION,BUILD_ID
                from .backend import SCHEMA_VERSION
                self.detail.insert('end','\n\nActive folder: '+str(self.app.registry.path.parent)+'\nDatabase: '+str(self.app.registry.path)+'\nApplication: '+VERSION+' — '+BUILD_ID+'\nSupported schema: '+str(SCHEMA_VERSION))
            for key in row[4]:ttk.Button(self.related,text=self.articles[key][2],command=lambda k=key:self.navigate(k)).pack(fill='x',pady=1)
        else:self.detail.insert('end','Select a question or search for a topic.' if selection else 'No matching Help questions.')
        self.detail.configure(state='disabled');self.detail.yview_moveto(0)

    def close(self):
        previous=self.previous;self.destroy()
        if previous is not None and previous.winfo_exists():previous.grab_set();previous.focus_set()

    def glossary(self):
        from .glossary_ui import GlossaryWindow
        app=self.app;self.close();existing=existing_form(app,'GlossaryWindow',lambda window:True)
        return focus_window(existing) if existing else GlossaryWindow(app)
