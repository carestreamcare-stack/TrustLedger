# SPDX-License-Identifier: MPL-2.0
"""A read-only view of saved files, using existing records and desktop openers."""
from contextlib import closing
from datetime import datetime
from pathlib import Path,PureWindowsPath
import sqlite3,uuid
import tkinter as tk
from tkinter import ttk,messagebox
from . import personal_data as data
from .platform_support import open_document,open_file_location
from .storage_ui import StorageDetails

DOCUMENT_TYPES={'.docx':'Word document','.doc':'Word document','.odt':'Document','.rtf':'Document',
    '.pdf':'PDF','.txt':'Text document','.md':'Text document','.xlsx':'Spreadsheet','.xls':'Spreadsheet',
    '.ods':'Spreadsheet','.csv':'Spreadsheet','.png':'Image','.jpg':'Image','.jpeg':'Image',
    '.gif':'Image','.tif':'Image','.tiff':'Image','.bmp':'Image','.webp':'Image','.eml':'Saved message','.msg':'Saved message','.xml':'Document'}


def document_catalogue(registry):
    """No new repository/index. Paths remain untouched and appear at most once."""
    root=registry.path.parent;trusts={}
    indexed={};rows=[]
    with closing(data.read_db(registry.path)) as db:
        db.row_factory=sqlite3.Row
        trusts.update(dict(db.execute("SELECT id,name FROM identities WHERE kind='trust'")))
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'exhibits' in tables:
            from .exhibits import exhibit_number
            for raw in db.execute('SELECT * FROM exhibits'):
                row=dict(raw);path=registry.exhibit_path(row)
                indexed[path]=dict(name='Exhibit '+exhibit_number(row['primary_sequence'],row['support_sequence'])+' — '+row['description'],trust=trusts.get(row['trust_id'],'Not specified'),kind='Exhibit',exhibit=row)
        if 'supporting_files' in tables:
            for row in db.execute('SELECT f.stored_name,f.original_name,d.trust_id,d.title FROM supporting_files f JOIN supporting_documents d ON d.id=f.support_id'):
                indexed[root/(registry.path.stem+'-files')/row[0]]=dict(name=row[3] or row[1],trust=trusts.get(row[2],'Not specified'),kind='Attachment')
    # Readable trust labels from preserved environments; never migrate or activate them.
    for database in (root/'preserved-environments').glob('*/*.sqlite3'):
        try:
            with closing(data.read_db(data.safe_local_path(database))) as db:
                db.row_factory=sqlite3.Row
                for key,name in db.execute("SELECT id,name FROM identities WHERE kind='trust'"):trusts.setdefault(key,name)
                tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if {'supporting_files','supporting_documents'}.issubset(tables):
                    for row in db.execute('SELECT f.stored_name,f.original_name,d.trust_id,d.title FROM supporting_files f JOIN supporting_documents d ON d.id=f.support_id'):
                        indexed[database.parent/(database.stem+'-files')/row[0]]=dict(name=row[3] or row[1],trust=trusts.get(row[2],'Not specified'),kind='Attachment')
        except (OSError,ValueError,sqlite3.Error):pass
    mapping=root/'portable-reference-map.json'
    if mapping.is_file():
        import json
        for original,relative in json.loads(mapping.read_text()).items():
            path=data.safe_local_path(root/relative)
            if path.is_relative_to(root):indexed.setdefault(path,dict(name=(PureWindowsPath(original).name if '\\' in original else Path(original).name),trust='Not specified',kind='Saved document'))
    for value in data.external_references(registry.path):
        path=Path(value)
        if path.suffix.lower() in DOCUMENT_TYPES:
            indexed.setdefault(path,dict(name=path.name,trust='Not specified',kind='External document'))
    for path in data.application_side_documents():
        path=Path(path)
        if path.suffix.lower() in DOCUMENT_TYPES:
            indexed.setdefault(path,dict(name=path.name,trust='Not specified',kind='Saved document'))
    seen=set()
    for path in dict.fromkeys([*data.files_under(root),*indexed]):
        parts=path.relative_to(root).parts if path.is_relative_to(root) else ()
        if parts and parts[0]=='backups' and data.clear_owned(path,registry.path):continue
        if 'generated-previews' in parts or path.name.startswith(('~$','.~lock.')) or path.name=='Protected source.docx':continue
        if any(part.endswith('-minute-crests') for part in parts):continue
        if path not in indexed and path.suffix.lower() not in DOCUMENT_TYPES:continue
        if path in seen:continue
        seen.add(path);record=indexed.get(path,{}).copy()
        trust=record.get('trust') or next((trusts[p] for p in reversed(parts) if p in trusts),'Not specified')
        name=record.get('name') or path.name;kind=record.get('kind') or DOCUMENT_TYPES.get(path.suffix.lower(),'Attachment')
        if not record:
            try:uuid.UUID(path.stem);name=kind+' — saved file'
            except ValueError:pass
        lower=path.name.casefold()
        if record.get('kind') in ('Exhibit','Attachment','External document','Saved document'):pass
        elif 'certificate' in lower or any(p.endswith('-certificates') for p in parts):
            kind='Certificate of Trust'
            if path.name=='Certificate of Trust.docx':name=(trust+' — ' if trust!='Not specified' else '')+'Certificate of Trust'
        elif 'indenture' in lower:kind='Indenture'
        elif 'declaration' in lower:kind='Declaration'
        elif 'minute' in lower:kind='Minutes'
        elif 'schedule' in lower:kind='Schedules'
        if 'backups' in parts:name+=' (saved backup)'
        try:date=datetime.fromtimestamp(path.stat().st_mtime).strftime('%Y-%m-%d')
        except OSError:date='';name+=' (file unavailable)'
        rows.append(dict(path=path,name=name,trust=trust,kind=kind,date=date,exhibit=record.get('exhibit')))
    return sorted(rows,key=lambda row:(row['trust'].casefold(),row['name'].casefold(),str(row['path'])))


class MyDocuments(tk.Toplevel):
    run=StorageDetails.run
    def __init__(self,owner):
        super().__init__(owner);self.owner=owner;self.busy=False;self.actions=[];self.documents=[];self.visible={};self.previous_grab=self.grab_current();self.category_sort=None;self.descending=False
        self.title('My Documents');self.geometry('960x570');self.transient(owner);self.grab_set();self.protocol('WM_DELETE_WINDOW',self.close)
        bar=ttk.Frame(self,padding=12);bar.pack(fill='x')
        ttk.Label(bar,text='My Documents',font=('Segoe UI',14,'bold')).pack(side='left')
        ttk.Label(bar,text='Search').pack(side='left',padx=(24,6));self.search=tk.StringVar()
        search=ttk.Entry(bar,textvariable=self.search);search.pack(side='left',fill='x',expand=True)
        frame=ttk.Frame(self);frame.pack(fill='both',expand=True,padx=12)
        from .ui import table
        self.tree=table(frame,{'name':('Document Name',370),'trust':('Trust Name',240),'kind':('Category',150),'date':('Date',110)},view_key='My Documents')
        self.tree.heading('kind',command=self.sort_category)
        self.tree.bind('<Double-1>',lambda event:self.open_selected());self.tree.bind('<Return>',lambda event:self.open_selected())
        controls=ttk.Frame(self,padding=12);controls.pack(fill='x')
        for text,command in (('Open Document',self.open_selected),('Open File Location',self.reveal_selected)):
            button=ttk.Button(controls,text=text,command=command);button.pack(side='left',padx=(0,8));self.actions.append(button)
        ttk.Button(controls,text='Close',command=self.close).pack(side='right')
        self.status=tk.StringVar();ttk.Label(self,textvariable=self.status,wraplength=920).pack(fill='x',padx=12)
        ttk.Label(self,text='Date is the file’s last-modified date. Draft entries without saved files remain in the existing Documents tabs.',wraplength=920).pack(fill='x',padx=12,pady=(4,12))
        self.search.trace_add('write',lambda *args:self.refresh());search.focus_set()
        self.run(lambda:document_catalogue(owner.registry),self.loaded)

    def loaded(self,rows):self.documents=rows;self.refresh()

    def sort_category(self):
        self.descending=not self.descending if self.category_sort else False
        self.category_sort='kind';self.refresh()

    def refresh(self):
        selected=self.selected();path=selected['path'] if selected else None
        self.tree.delete(*self.tree.get_children());self.visible={};query=self.search.get().casefold().strip()
        rows=list(enumerate(self.documents))
        if self.category_sort:rows.sort(key=lambda item:(item[1]['kind'].casefold(),item[1]['name'].casefold(),str(item[1]['path'])),reverse=self.descending)
        for index,row in rows:
            if query and query not in ' '.join(str(row[k]) for k in ('name','trust','kind','date')).casefold():continue
            key=str(index);self.visible[key]=row;self.tree.insert('','end',iid=key,values=tuple(row[k] for k in ('name','trust','kind','date')))
            if row.get('exhibit'):self.tree.set_reference(key,'exhibit',row['exhibit']['id'])
            if row['path']==path:self.tree.selection_set(key)
        self.status.set(str(len(self.visible))+' saved documents. Originals and filenames have not been changed.')

    def selected(self):
        selected=self.tree.selection();return self.visible.get(selected[0]) if selected else None

    def open_selected(self):
        row=self.selected()
        if not row:return
        try:
            path=data.safe_local_path(row['path'])
            if path.suffix.lower() in ('.exe','.com','.bat','.cmd','.ps1','.vbs','.js','.py','.sh','.lnk','.desktop','.scr','.msi'):
                raise ValueError('TrustLedger will not launch a program as a document. Use Open File Location to review it separately.')
            if row['exhibit']:
                from .exhibits_ui import open_exhibit
                open_exhibit(self.owner.registry,row['exhibit'])
            else:open_document(path)
        except (OSError,ValueError) as exc:messagebox.showerror('Open Document',str(exc),parent=self)

    def reveal_selected(self):
        row=self.selected()
        if row:
            try:open_file_location(data.safe_local_path(row['path']))
            except (OSError,ValueError) as exc:messagebox.showerror('Open File Location',str(exc),parent=self)

    def close(self):
        if self.busy:return
        previous=self.previous_grab;self.destroy()
        if previous is not None and previous.winfo_exists():previous.grab_set()
