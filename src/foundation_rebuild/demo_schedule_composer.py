# SPDX-License-Identifier: MPL-2.0
"""Schema-17 Schedule composition adapter; original entry records are retained."""
from contextlib import closing, nullcontext
import hashlib
import json
import os
import sqlite3
from pathlib import Path
import uuid
from composer_prototype import model

MARKER='synthetic-development.json'

def enabled(registry):
    path=registry.path.parent/MARKER
    try:return json.loads(path.read_text(encoding='utf-8')).get('environment')=='trustledger-standard-synthetic-v1'
    except (OSError,ValueError):return False


def document_path(registry,key):
    from .runtime_paths import safe_local_path
    uuid.UUID(key)
    return safe_local_path(registry.path.parent/(registry.path.stem+'-files')/'compositions'/('schedule-'+key+'.json'))


def normalized(doc):
    doc=model.validate(doc);nodes=[]
    for node in doc['nodes']:
        if node['type']=='text' and nodes and nodes[-1]['type']=='text':nodes[-1]['text']+=node['text']
        else:nodes.append(node)
    doc['nodes']=nodes;return doc


def load(registry,key):
    if not registry.path.is_file():raise ValueError('The dataset is unavailable; no database was initialized.')
    row=registry.schedule(key);path=document_path(registry,key)
    if not row['identifier']:raise ValueError('Schedule is no longer active.')
    if not path.exists():
        with closing(registry.connect()) as db:
            expected=db.execute("SELECT 1 FROM schedule_history WHERE subject_id=? AND action='Schedule document updated' LIMIT 1",(key,)).fetchone()
        if expected:raise ValueError('Schedule document is missing. Restore its managed file from a backup; records were preserved.')
        # Project retained formal entries into an editable draft only. No file,
        # registry entry, history or source relationship is changed by opening it.
        from .schedule_report import report_blocks
        section=dict(definition=row,rows=registry.schedule_view(key))
        from .document_colors import reference_spans
        for entry in section['rows']:
            for link in entry['links']:link['spans']=reference_spans(registry,link)
        body=report_blocks(dict(sections=[section]))[1:]
        nodes=[model.text('\n\n'.join(block['text'] for block in body))] if section['rows'] else []
        return {**model.document(row['trust_id'],row['title'],nodes=nodes), 'schedule_id':key}
    try:doc=model.read_draft(path)
    except (OSError,ValueError,TypeError,KeyError,AttributeError) as exc:raise ValueError('Schedule document is unavailable or damaged. Restore its managed file from a backup; records were preserved.') from exc
    if doc.get('schedule_id')!=key or doc['trust_id']!=row['trust_id'] or doc['kind']!='Schedule':raise ValueError('Schedule document does not match its parent.')
    doc['title']=row['title'];return normalized(doc)


def save(registry,key,doc):
    session=getattr(registry,'session',None)
    if session is None or session.closed or session.suspended:raise ValueError('The dataset is closing or has no active session. Document was not saved.')
    if not registry.path.is_file():raise ValueError('The dataset is unavailable; no database was initialized.')
    row=registry.schedule(key);doc=normalized(doc)
    if not row['identifier'] or doc.get('schedule_id')!=key or doc['trust_id']!=row['trust_id'] or doc['kind']!='Schedule':raise ValueError('Schedule context changed; document was not saved.')
    doc['title']=doc['title'].strip();path=document_path(registry,key)
    previous=path.read_bytes() if path.exists() else None
    payload=json.dumps(doc,ensure_ascii=False,indent=2).encode('utf-8')
    write_document=previous is not None or doc['nodes']!=load(registry,key)['nodes']
    if previous==payload or not write_document and doc['title']==row['title']:return key
    def publish(data):
        path.parent.mkdir(parents=True,exist_ok=True);pending=path.with_name(path.name+'.'+uuid.uuid4().hex+'.pending')
        try:
            with pending.open('xb') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
            os.replace(pending,path)
        finally:pending.unlink(missing_ok=True)
    with session.operation() if session else nullcontext():
        try:
            with closing(registry.connect()) as db,db:
                db.execute('BEGIN IMMEDIATE')
                registry._save_schedule(db,row['trust_id'],{'title':doc['title']},key)
                if not write_document:return key
                publish(payload)
                from .backend import now
                db.execute('UPDATE schedules SET modified_at=? WHERE id=?',(now(),key))
                registry._schedule_audit(db,key,{'sha256':hashlib.sha256(previous).hexdigest()} if previous else None,{'sha256':hashlib.sha256(payload).hexdigest(),'document':path.relative_to(registry.path.parent).as_posix()},'Schedule document updated')
        except BaseException:
            if previous is None:path.unlink(missing_ok=True)
            else:publish(previous)
            raise
        finally:
            if session:session.changed=True
    return key


def blocks(registry,key):
    doc=load(registry,key);resolver=model.Resolver(registry,doc['trust_id']);result=[]
    # A whole authored body preserves whitespace and object adjacency exactly.
    value='';spans=[]
    for node in doc['nodes']:
        text,members,colors=resolver.rich_parts(node)
        spans.extend((a+len(value),b+len(value),color) for a,b,color in colors);value+=text
    return [dict(kind='body',text=value,spans=spans)] if value else []


def open_composer(app,key):
    from .ui import existing_form,focus_window
    previous=existing_form(app,'ScheduleComposer',lambda w:w.schedule_id==key)
    if previous:return focus_window(previous,record_navigation=True)
    owner=app.grab_current();child=ScheduleComposer(app,key)
    if owner is not None and owner is not child:
        child.transient(owner);child.grab_set()
        def returned(event):
            if event.widget is not child:return
            target=getattr(child,'record_return_owner',owner)
            while target is not app and (not target.winfo_exists() or getattr(target,'_destroying',False)):target=target.master
            if target.winfo_exists() and not getattr(target,'_destroying',False):
                if target.state() in ('iconic','withdrawn'):target.deiconify()
                target.lift()
                if target is not app:target.grab_set()
                target.focus_set()
        child.bind('<Destroy>',returned,add='+')
    return child


from composer_prototype.editor import ComposerWindow
class ScheduleComposer(ComposerWindow):
    def __init__(self,app,key):
        self.schedule_id=key;doc=load(app.registry,key)
        super().__init__(app,doc,document_path(app.registry,key))
        self.saved=self.current()  # Compare the same atomic Text projection, including older node partitions.
        self.title('Schedule '+app.registry.schedule(key)['identifier']+' — '+doc['title'])
        for child in self.winfo_children()[0].winfo_children():
            if child.winfo_class()=='TButton' and child.cget('text')=='Save':child.configure(command=app.manual_save)
        for event in ('<Control-s>','<Command-s>'):self.bind(event,app.manual_save)
        from tkinter import ttk
        ttk.Button(self.winfo_children()[0],text='Export Schedules (DOCX)',command=self.export_docx).pack(side='left',padx=3)
        from .editor_recovery import register
        register(self)

    def export_docx(self):
        from tkinter import filedialog
        from .schedule_export import ScheduleExport
        from .demo_composer_docx import schedules_docx,schedules_filename
        destination=filedialog.asksaveasfilename(parent=self,title='Export Schedules (DOCX)',initialfile=schedules_filename(self.registry,self.trust_id),initialdir=str(ScheduleExport(self.registry,self.trust_id).export_directory()),defaultextension='.docx',filetypes=[('Word document','*.docx')],confirmoverwrite=True)
        if destination:
            try:
                schedules_docx(self.registry,self.trust_id,destination,{self.schedule_id:self.current()})
                self.status.set('Schedules exported (this draft; other Schedules saved): '+str(destination));return destination
            except (OSError,ValueError) as exc:self.status.set(str(exc))

    def current(self):
        if not self.registry.path.is_file():raise ValueError('The dataset is unavailable; no database was initialized.')
        row=self.registry.schedule(self.schedule_id)
        saved=getattr(self,'saved',{})
        # Follow a separately renamed record only while this title is untouched.
        if self.title_value.get()==saved.get('title') and row['title']!=saved.get('title'):
            self.title_value.set(row['title']);saved['title']=row['title']
        doc=super().current()
        return {**doc,'schedule_id':self.schedule_id}

    def checkpoint(self):
        self.pending=None
        from .editor_recovery import journal
        if not self._closing:journal(self.app)

    def save(self):
        try:
            if self.app.session.closed or self.app.session.suspended:raise ValueError('The dataset is closing. Document was not saved.')
            doc=self.current()
            # A global Save must not convert an untouched legacy Schedule into
            # a static authored body merely because its editor was opened.
            if not document_path(self.registry,self.schedule_id).exists() and doc==self.saved:return self.schedule_id
            save(self.registry,self.schedule_id,doc);self.title_value.set(self.registry.schedule(self.schedule_id)['title']);self.saved=self.current()
            row=self.registry.schedule(self.schedule_id);self.title('Schedule '+row['identifier']+' — '+row['title'])
            from .editor_recovery import snapshot
            self.draft_initial=snapshot(self);self.app.schedules_panel.refresh();self.status.set('Document applied to working dataset. Application Save sets the rollback point.');return self.schedule_id
        except (OSError,ValueError,sqlite3.Error) as exc:self.status.set(str(exc));return None

    def close(self):
        from tkinter import messagebox
        if self.current()!=self.saved:
            answer=messagebox.askyesnocancel('Close Schedule','Save the dataset including this document?',parent=self)
            if answer is None:return
            if answer:
                self.app.manual_save()
                if self.current()!=self.saved:return
        self.destroy()
        from .editor_recovery import journal
        journal(self.app)
