# SPDX-License-Identifier: MPL-2.0
"""Compact offline dictionary. Personal edits never rewrite reference vocabulary."""
import copy,json,tkinter as tk
from tkinter import ttk,messagebox,filedialog
from .glossary import Glossary
from .ui import Form


def source_title(citation,sources):
    source=sources.get(citation.get('source_id'),{})
    title=source.get('title') or citation.get('title') or ('Personal reference' if citation.get('source_id')=='OWNER' else 'Unlisted source')
    author=source.get('author') or citation.get('author')
    return title+(' — '+str(author) if author else '')


def citation_text(citation,sources):
    source=sources.get(citation.get('source_id'),{})
    printed=str(citation.get('printed_page',''))
    pdf=citation.get('pdf_page')
    pdf_label='PDF page '
    if citation.get('source_id')=='PB2':
        pdf_label='extracted glossary PDF page '
        if not pdf and printed.isdigit() and 227<=int(printed)<=318:pdf=int(printed)-226
    return ' · '.join(str(x) for x in (source_title(citation,sources),source.get('year'),citation.get('jurisdiction') or source.get('jurisdiction'),
        'printed page '+printed if printed else '',citation.get('source_locator'),pdf_label+str(pdf) if pdf else '',citation.get('url')) if x)


class GlossaryWindow(tk.Toplevel):
    def __init__(self,app):
        super().__init__(app);self.app=app;self.previous=self.grab_current()
        self.title('Glossary');self.geometry('980x660');self.minsize(680,420);self.transient(app);self.grab_set();self.protocol('WM_DELETE_WINDOW',self.close)
        try:self.store=Glossary(app.registry.path.parent,session=getattr(app.registry,'session',None))
        except (OSError,ValueError) as exc:
            messagebox.showerror('Glossary could not open',str(exc),parent=self);self.close();return
        top=ttk.Frame(self,padding=8);top.pack(fill='x')
        for label,command in (('Add Term',lambda:TermEditor(self)),('Edit Term',self.edit),('Delete Term',self.delete),('Import Glossary',self.import_file),('Export Glossary',self.export_file)):
            ttk.Button(top,text=label,command=command).pack(side='left',padx=(0,5))
        ttk.Button(top,text='Close',command=self.close).pack(side='right')
        ttk.Label(self,text='Working reference vocabulary — editorial review incomplete. Source interpretations are not verified legal requirements.',wraplength=940,padding=(8,0)).pack(fill='x')
        panels=ttk.Panedwindow(self,orient='horizontal');panels.pack(fill='both',expand=True,padx=8,pady=8)
        left=ttk.Frame(panels);right=ttk.Frame(panels);panels.add(left,weight=1);panels.add(right,weight=3)
        ttk.Label(left,text='Search').pack(anchor='w')
        self.query=tk.StringVar();search=ttk.Entry(left,textvariable=self.query);search.pack(fill='x',pady=(0,5))
        self.tree=ttk.Treeview(left,columns=('term',),show='headings',selectmode='browse');self.tree.heading('term',text='Terms');self.tree.column('term',width=240,minwidth=160)
        style=ttk.Style(self);style.configure('Glossary.Treeview',font=('Segoe UI',10),rowheight=22);self.tree.configure(style='Glossary.Treeview')
        scroll=ttk.Scrollbar(left,command=self.tree.yview);self.tree.configure(yscrollcommand=scroll.set);scroll.pack(side='right',fill='y');self.tree.pack(fill='both',expand=True)
        self.detail=tk.Text(right,wrap='word',font=('Segoe UI',11),padx=12,pady=8,cursor='arrow',state='disabled')
        scrollbar=ttk.Scrollbar(right,command=self.detail.yview);self.detail.configure(yscrollcommand=scrollbar.set);scrollbar.pack(side='right',fill='y');self.detail.pack(fill='both',expand=True)
        self.detail.tag_configure('heading',font=('Segoe UI',11,'bold'));self.detail.tag_configure('title',font=('Segoe UI',15,'bold'))
        self.link_terms={};self.detail.bind('<Button-1>',self.follow_link)
        self.status=tk.StringVar();ttk.Label(self,textvariable=self.status,padding=8,wraplength=940).pack(fill='x')
        self.query.trace_add('write',lambda *args:self.refresh());self.tree.bind('<<TreeviewSelect>>',lambda e:self.show());self.tree.bind('<Return>',lambda e:self.show())
        self.refresh();self.focus_job=self.after_idle(search.focus_set)

    def destroy(self):
        if getattr(self,'focus_job',None):
            try:self.after_cancel(self.focus_job)
            except tk.TclError:pass
            self.focus_job=None
        super().destroy()

    def close(self):
        previous=self.previous;self.destroy()
        if previous is not None and previous.winfo_exists():previous.grab_set();previous.focus_set()

    def selected(self):
        selected=self.tree.selection();return self.store.entries.get(selected[0]) if selected else None

    def refresh(self,key=None):
        selected=self.selected();key=key or (selected['id'] if selected else None)
        self.tree.delete(*self.tree.get_children())
        rows=self.store.search(self.query.get())
        for row in rows:self.tree.insert('','end',iid=row['id'],values=(row['display_label'],))
        if rows:self.tree.selection_set(key if key in self.tree.get_children() else rows[0]['id'])
        self.status.set(str(len(rows))+' terms · '+str(len(self.store.overrides))+' personal entries/overrides · Source labels are not independent legal verification.')
        self.show()

    def navigate(self,term):
        row=self.store.find(term)
        if row:self.query.set('');self.refresh(row['id']);self.tree.see(row['id'])
        else:self.status.set('“'+term+'” is referenced but not yet defined in this working vocabulary.')

    def follow_link(self,event):
        # Widget binding also works on read-only Text under Tk 9; tag mouse bindings do not.
        for tag in self.detail.tag_names(self.detail.index('@'+str(event.x)+','+str(event.y))):
            if tag in self.link_terms:self.navigate(self.link_terms[tag]);return 'break'

    def show(self):
        row=self.selected();view=self.detail;view.configure(state='normal');view.delete('1.0','end')
        for tag in view.tag_names():
            if tag.startswith('link-'):view.tag_delete(tag)
        self.link_terms={}
        if row:
            view.insert('end',row['term']+'\n','title')
            if row['synonyms']:view.insert('end','('+', '.join(row['synonyms'])+')\n')
            def section(title,text):
                if text:view.insert('end','\n'+title+'\n','heading');view.insert('end',text+'\n')
            section('Primary Definition',row['primary_summary'])
            section('Jurisdiction / context',row.get('jurisdiction',''))
            notes=[]
            sources=self.store.metadata.get('source_register',{})
            for note in row['context_notes']:
                notes.append(' · '.join(str(v) for v in (source_title(note,sources),note.get('jurisdiction'),note.get('note')) if v))
            section('Context / Legal Distinctions','\n\n'.join(notes))
            section('[Supplemental:]',row.get('supplemental') or '')
            if row.get('supplemental'):view.insert('end','User-supplied interpretation — not verified law.\n')
            for field,label in (('related_terms','Related Terms'),('contrasted_with','Contrasting Terms')):
                if row[field]:
                    view.insert('end','\n'+label+'\n','heading')
                    for term in row[field]:
                        tag='link-'+str(len(view.tag_names()));view.tag_configure(tag,foreground='#175991',underline=True)
                        self.link_terms[tag]=term;view.insert('end',term+'  ',tag)
                    view.insert('end','\n')
            citations=[]
            for citation in row['primary_sources']+row['context_notes']:
                citations.append(citation_text(citation,sources))
            section('Sources','\n'.join(dict.fromkeys(citations)))
            section('Review',row['review_status'].replace('_',' ')+' · Legal authority: '+row['legal_verification'].replace('_',' '))
            if row['id'] in self.store.overrides:view.insert('end','Personal override; bundled reference unchanged.\n')
        view.configure(state='disabled')

    def edit(self):
        row=self.selected()
        if row:TermEditor(self,row)

    def delete(self):
        row=self.selected()
        if not row:return
        text=('Hide this reference term from your glossary? The reference file will remain unchanged.' if row['id'] in self.store.base else 'Delete this personal term?')
        if messagebox.askyesno('Delete Term',text+'\n\n'+row['term'],parent=self):
            try:self.store.delete(row['id']);self.refresh()
            except (OSError,ValueError) as exc:messagebox.showerror('Delete Term',str(exc),parent=self)

    def import_file(self):
        path=filedialog.askopenfilename(parent=self,title='Import Glossary',filetypes=[('TrustLedger glossary JSON','*.json')])
        if not path:return
        if not messagebox.askyesno('Import Glossary','Import these terms as personal vocabulary? Matching permanent IDs will update your existing personal entries; bundled reference files stay unchanged.',parent=self):return
        try:count=self.store.import_file(path);self.refresh();self.status.set(str(count)+' terms imported and searchable.')
        except (OSError,ValueError,TypeError,KeyError) as exc:messagebox.showerror('Import Glossary',str(exc),parent=self)

    def export_file(self):
        path=filedialog.asksaveasfilename(parent=self,title='Export Glossary',initialfile='TrustLedger-Glossary.json',defaultextension='.json',filetypes=[('JSON','*.json')])
        if not path:return
        try:self.store.export_file(path);self.status.set('Glossary exported. This file includes your private edits and supplements; keep it private.')
        except (OSError,ValueError) as exc:messagebox.showerror('Export Glossary',str(exc),parent=self)


class TermEditor(Form):
    def __init__(self,window,row=None):
        self.window=window;self.row=copy.deepcopy(row or {})
        super().__init__(window.app,'Edit Term' if row else 'Add Term',owner=window)
        self.field('term','Term',self.row.get('term',''))
        for key,label in (('synonyms','Synonyms (one per line)'),('primary_summary','Primary Definition'),('context_notes','Context / Legal Distinctions'),('supplemental','[Supplemental:] — optional personal interpretation'),('related_terms','Related Terms (one per line)'),('contrasted_with','Contrasting Terms (one per line)')):
            value=self.row.get(key) or ''
            if isinstance(value,list):value='\n'.join(str(v.get('note','')) if isinstance(v,dict) else v for v in value)
            self.field(key,label,value,text=True)
        self.field('jurisdiction','Jurisdiction / context (optional)',self.row.get('jurisdiction',''))
        self.source_text='\n'.join(citation_text(c,window.store.metadata.get('source_register',{})) for c in self.row.get('primary_sources',[]))
        self.field('sources','Sources / page references (one per line, optional)',self.source_text,text=True)
        ttk.Label(self.body,text='Edits are private, saved immediately and are not verified legal authority.',wraplength=500).pack(anchor='w',pady=8)

    def save(self):
        values=self.values();row=copy.deepcopy(self.row)
        try:
            for key in ('term','primary_summary','supplemental','jurisdiction'):row[key]=values[key].strip()
            row['display_label']=row['term']
            for key in ('synonyms','related_terms','contrasted_with'):row[key]=list(dict.fromkeys(v.strip() for v in values[key].splitlines() if v.strip()))
            old=self.row.get('context_notes',[])
            if values['context_notes']!='\n'.join(str(v.get('note','')) for v in old):row['context_notes']=[dict(note=values['context_notes'],source_id='OWNER',jurisdiction=values['jurisdiction'])] if values['context_notes'].strip() else []
            if values['sources']!=self.source_text:
                row['primary_sources']=[dict(source_id='OWNER',title=line.strip(),verification='owner_supplied_unverified') for line in values['sources'].splitlines() if line.strip()]
            key=self.window.store.save(row,self.row.get('id'));self.window.query.set('');self.window.refresh(key);self.window.status.set('Saved “'+row['term']+'” as personal vocabulary. Reference content is unchanged.');self.destroy()
        except (OSError,ValueError,TypeError) as exc:self.status.set(str(exc))
