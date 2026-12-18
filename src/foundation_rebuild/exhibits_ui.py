# SPDX-License-Identifier: MPL-2.0
"""Exhibit directory and existing-record associations; no document authoring."""
import sqlite3
import tkinter as tk
from tkinter import ttk, filedialog
from pathlib import Path
from .ui import Form, table, public_error, OrganizationHint
from .platform_support import open_document
from .document_preview import DocumentPreview

from .help_content import HINTS
INTEGRITY_HELP=HINTS['integrity']


def open_exhibit(registry,row):
    path=registry.exhibit_path(row)
    from .exhibits import file_path
    if not file_path(path).is_file():raise ValueError('The managed file is missing. Restore it from your backup.')
    if path.suffix.lower() in ('.exe','.com','.bat','.cmd','.ps1','.vbs','.js','.py','.sh','.lnk','.desktop','.scr','.msi'):
        raise ValueError('This executable file is stored, but TrustLedger will not launch it. Locate it in the Vault to review it separately.')
    open_document(path)


class ExhibitsPanel(ttk.Frame):
    def __init__(self,app,parent,global_view=False,preview_parent=None):
        super().__init__(parent);self.app=app;self.global_view=global_view;self.rows={};self.pack(fill='both',expand=True)
        from .workspace import WrapToolbar,fit_panel_labels
        fit_panel_labels(self)
        self.external_preview=preview_parent is not None
        bar=WrapToolbar(self);bar.pack(fill='x')
        ttk.Label(bar,text='Exhibits',font=('Segoe UI',11,'bold')).pack(side='left')
        self.expand_all=tk.BooleanVar(value=True)
        self.add_button=ttk.Button(bar,text='Add Exhibit',command=self.add)
        if not global_view:self.add_button.pack(side='left')
        self.edit_button=ttk.Button(bar,text='Edit Exhibit',command=self.edit);self.edit_button.pack(side='left',padx=4)
        self.delete_button=ttk.Button(bar,text='Delete Selected',command=self.delete);self.delete_button.pack(side='left',padx=4)
        self.reconnect_button=ttk.Button(bar,text='Reconnect File',command=self.reconnect);self.reconnect_button.pack(side='left',padx=4)
        self.open_button=ttk.Button(bar,text='Open File',command=self.open_file);self.open_button.pack(side='left',padx=4)
        self.location_button=ttk.Button(bar,text='Open File Location',command=self.open_location);self.location_button.pack(side='left',padx=4)
        self.preview_visible=app.workspace.visible_vars['Exhibits'] if self.external_preview else tk.BooleanVar(value=True)
        if not self.external_preview:ttk.Checkbutton(bar,text='Preview',variable=self.preview_visible,command=self.toggle_preview).pack(side='right')
        filters=ttk.Frame(self);filters.pack(fill='x',pady=6)
        ttk.Label(filters,text='Search').pack(side='left');self.search=tk.StringVar();ttk.Entry(filters,textvariable=self.search).pack(side='left',fill='x',expand=True,padx=6)
        self.filter=tk.StringVar(value='All');ttk.Combobox(filters,textvariable=self.filter,values=('All','Primary','Supporting','Linked','Unlinked'),state='readonly',width=13).pack(side='left')
        if self.external_preview:
            self.panes=ttk.Frame(self);self.panes.pack(fill='both',expand=True);directory=self.panes
        else:
            self.panes=ttk.Panedwindow(self,orient='horizontal');self.panes.pack(fill='both',expand=True)
            directory=ttk.Frame(self.panes);self.panes.add(directory,weight=3)
        columns={'description':('Description',220),'kind':('Type',90),'reference':('Primary Reference',170),'extension':('File Type',60)}
        from .registry_columns import columns as reference_columns,configure
        columns.update({'filename':('Filename',220),'linked_action_dates':('Linked action dates',170),'date_added':('Date Added',170),**reference_columns('related_minutes','related_schedules','related_assets','related_entities')})
        if global_view:columns={'trust':('Trust',180),**columns}
        self.tree=table(directory,columns,view_key='Global Exhibits' if global_view else 'Exhibits');self.tree.configure(show='tree headings',height=9,selectmode='extended');self.tree.heading('#0',text='Exhibit');self.tree.column('#0',width=95,minwidth=70)
        self.expand_control=ttk.Checkbutton(self.tree,variable=self.expand_all,command=self.toggle_hierarchy)
        self.tree.header_control=self.expand_control
        self.expand_hint=OrganizationHint(self.expand_control,'Expand or collapse all supporting Exhibits.')
        configure(self.tree,'exhibit',lambda:None if self.global_view else self.app.selected_trust)
        self.tree.tag_configure('attachment_warning',foreground='#982b24')
        self.directory_filename=tk.StringVar()
        footer=self.tree.display_footer
        self.filename_label=ttk.Label(footer,textvariable=self.directory_filename,wraplength=500,justify='left',padding=(6,3))
        self.filename_label.pack(side='left',fill='x',expand=True)
        directory.bind('<Configure>',lambda e:self.filename_label.configure(wraplength=max(120,e.width-120)))
        self.preview=DocumentPreview(preview_parent if self.external_preview else self.panes,on_location=self.open_location,on_record_step=self.navigate_exhibit)
        if not self.external_preview:self.panes.add(self.preview,weight=2)
        self.preview.clear()
        self.preview.bind('<Map>',lambda e:self.selected_changed() if e.widget is self.preview else None,add='+')
        self.integrity_hint=self.preview.integrity_hint
        self.status=tk.StringVar();ttk.Label(self,textvariable=self.status,wraplength=850).pack(fill='x',pady=4,side='bottom',before=self.panes)
        self.tree.bind('<<TreeviewSelect>>',lambda e:self.selected_changed());self.tree.bind('<Double-1>',lambda e:self.open_file())
        self.tree.bind('<<TreeviewOpen>>',lambda e:self.after_idle(self.update_navigation),add='+')
        self.tree.bind('<<TreeviewClose>>',lambda e:self.after_idle(self.update_navigation),add='+')
        self.tree.bind('<<DisplayOrderChanged>>',lambda e:self.update_navigation(),add='+')
        self.search.trace_add('write',lambda *a:self.refresh());self.filter.trace_add('write',lambda *a:self.refresh())

    def toggle_preview(self):
        if self.external_preview:self.app.workspace.toggle('Exhibits');self.selected_changed();return
        if self.preview_visible.get():self.panes.add(self.preview,weight=2);self.selected_changed()
        else:self.panes.forget(self.preview)

    def selected(self):
        selected=self.tree.selection();return self.rows.get(selected[0]) if selected else None

    def refresh(self,select=None):
        selection=select or (self.tree.selection()[0] if self.tree.selection() else None)
        opened={key:bool(self.tree.item(key,'open')) for key in self.rows if self.tree.exists(key)}
        self.tree.delete(*self.tree.get_children());self.rows={}
        trust=None if self.global_view else self.app.selected_trust
        self.add_button.configure(state='normal' if trust else 'disabled')
        if not self.global_view and not trust:self.selected_changed();return
        rows=self.app.registry.list_exhibits(trust,self.search.get(),self.filter.get())
        from .registry_columns import RegistryColumns
        references=RegistryColumns(self.app.registry,trust)
        self.rows={r['id']:r for r in rows}
        for row in rows:
            reference=row['primary_reference'];label='Minute '+reference['minute_number'] if reference else ''
            if reference and reference['resolution_number'] is not None:label+=' / Res '+str(reference['resolution_number'])
            warning=self.attachment_warning(row)
            cells=dict(description=row['description'],kind='Supporting' if row['parent_id'] else 'Primary',reference=label,extension=row['extension'],trust=row['trust_name'],**references.values('exhibit',row['id']))
            values=[cells.get(c,'') for c in self.tree['columns']]
            parent=row['parent_id'] if row['parent_id'] in self.rows else ''
            self.tree.insert(parent,'end',iid=row['id'],text=row['number'],values=values,open=opened.get(row['id'],self.expand_all.get()),tags=('attachment_warning',) if warning else ())
        if selection in self.rows:self.tree.selection_set(selection);self.tree.see(selection)
        self.selected_changed()
        self.app.event_generate('<<RegistryReferencesChanged>>',when='tail')

    def selected_changed(self):
        row=self.selected()
        self.update_navigation()
        self.status.set('')
        self.reconnect_button.configure(text='Attach File' if row and row.get('file_mode')=='manual' else 'Reconnect File')
        self.directory_filename.set(row['managed_name'] if row else '')
        for button in (self.edit_button,self.delete_button,self.open_button,self.location_button,self.reconnect_button):button.configure(state='normal' if row else 'disabled')
        if not row:self.preview.clear();return
        warning=self.attachment_warning(row)
        self.tree.item(row['id'],tags=('attachment_warning',) if warning else ())
        self.preview.filename.set(row['managed_name'])
        try:
            status=self.app.registry.file_status(row);self.status.set(warning)
            self.preview.filename.set(row['managed_name'])
            self.directory_filename.set(row['managed_name'] if row.get('file_mode')!='manual' else '')
            if row.get('file_mode')=='manual':self.preview.clear();self.preview.set_integrity('No File Attached');self.status.set('No File Attached: Exhibit has no associated document.');return
            if self.preview_visible.get():self.preview.show_file(self.app.registry.exhibit_path(row),row['number']+' — '+row['description'],integrity=status)
        except (OSError,ValueError) as exc:
            self.preview.clear();self.preview.filename.set(row['managed_name']);self.preview.set_integrity('Link Unavailable');self.status.set(public_error(exc))

    def add(self):
        if not self.app.selected_trust:return
        return ExhibitEditor(self)

    def attachment_warning(self,row):
        if row.get('file_mode')=='manual':return 'No File Attached'
        try:
            from .completeness import status,GREEN
            from .record_refinement import managed_exhibit_path
            if status(self.app.registry,'exhibit',row['id'])[0]==GREEN:return ''
            return 'File Unavailable' if managed_exhibit_path(self.app.registry.exhibit_root(),row).is_file() else 'File Missing'
        except (OSError,ValueError):return 'File Missing'

    def import_files(self,sources):
        sources=[str(p) for p in sources if Path(p).is_file()]
        if not self.app.selected_trust:self.status.set('Select a trust before importing Exhibits.');return
        if len(sources)==1:return ExhibitEditor(self,source=sources[0])
        if sources:return ImportReview(self,sources)

    def delete(self):
        rows=[self.rows[key] for key in self.tree.selection() if key in self.rows]
        if rows:return ExhibitBatchDeletion(self,rows)

    def reconnect(self):
        row=self.selected()
        if not row:return
        attaching=row.get('file_mode')=='manual'
        source=filedialog.askopenfilename(parent=self,title='Attach Exhibit File' if attaching else 'Reconnect Exhibit — select the intended file')
        if not source:return
        try:self.app.registry.reconnect_exhibit(row['trust_id'],row['id'],source)
        except (OSError,ValueError,sqlite3.Error) as exc:self.status.set(public_error(exc));return
        self.refresh(row['id']);self.status.set('File attached.' if attaching else 'File reference reconnected. Original import facts retained.')

    def edit(self):
        row=self.selected()
        if row:
            from .ui import existing_form,focus_window
            previous=existing_form(self.app,'ExhibitEditor',lambda w:(getattr(w,'row',None) or {}).get('id')==row['id'])
            if previous:return focus_window(previous,record_navigation=True)
            editor=ExhibitEditor(self,row=row)
            editor.bind('<Destroy>',lambda e:self.tree.changed() if e.widget is editor and self.tree.winfo_exists() else None,add='+')
            return editor

    def displayed_order(self):
        result=[]
        def walk(parent=''):
            for key in self.tree.get_children(parent):
                result.append(key)
                if self.tree.item(key,'open'):walk(key)
        walk();return result

    def update_navigation(self):
        order=self.displayed_order();selected=self.tree.selection()
        key=selected[0] if selected else None
        if key and key not in order and self.tree.exists(key):
            parent=self.tree.parent(key)
            while parent and parent not in order:parent=self.tree.parent(parent)
            if parent:self.tree.selection_set(parent);key=parent
        self.preview.set_record_navigation(order.index(key) if key in order else -1,len(order))

    def navigate_exhibit(self,direction):
        order=self.displayed_order();selected=self.tree.selection();key=selected[0] if selected else None
        index=order.index(key) if key in order else -1;target=index+direction
        if 0<=target<len(order):
            key=order[target];self.tree.selection_set(key);self.tree.focus(key);self.tree.see(key);self.selected_changed()
        self.update_navigation()

    def toggle_hierarchy(self):
        for key in self.rows:
            if self.tree.exists(key) and self.tree.get_children(key):self.tree.item(key,open=self.expand_all.get())
        selected=self.tree.selection()
        if selected and selected[0] not in self.displayed_order():
            key=selected[0]
            while self.tree.parent(key):key=self.tree.parent(key)
            self.tree.selection_set(key);self.selected_changed()
        self.tree.changed();self.update_navigation()

    def open_file(self):
        row=self.selected()
        if row:
            try:open_exhibit(self.app.registry,row)
            except (OSError,ValueError) as exc:self.status.set(public_error(exc))

    def open_location(self):
        row=self.selected()
        if row:
            try:
                from .storage_ui import open_folder
                open_folder(self.app.registry.exhibit_folder(row['trust_id']))
            except (OSError,ValueError) as exc:self.status.set(public_error(exc))


class ImportReview(Form):
    def __init__(self,panel,sources,editor=None):
        super().__init__(panel.app,'Import Review',owner=editor or panel.winfo_toplevel());self.panel=panel;self.trust_id=self.app.selected_trust;self.editor=editor
        defaults={}
        if editor:defaults=dict(parent_id=editor.parents.get(editor.vars['parent'].get()) if editor.vars['kind'].get()=='Supporting' else None,links=list(editor.pairs),primary=editor.primary_pair)
        self.items=[dict(source=str(p),description=Path(p).stem,**defaults) for p in sources]
        self.tree=table(self.body,{'number':('Exhibit',75),'filename':('Filename',270),'description':('Description',250)},sortable=False);self.tree.configure(height=8)
        from .list_order import enable_reordering
        enable_reordering(self.tree,self.reorder)
        self.field('description','Description for selected file')
        self.current=None;self.loading=False
        self.vars['description'].trace_add('write',self.description_changed)
        self.tree.bind('<<TreeviewSelect>>',lambda e:self.selected_changed())
        self.save_button.configure(text='Import All');self.refresh(0)

    def description_changed(self,*args):
        if not self.loading and self.current is not None:
            self.items[self.current]['description']=self.vars['description'].get()
            values=list(self.tree.item(str(self.current),'values'));values[2]=self.vars['description'].get();self.tree.item(str(self.current),values=values)

    def selected_changed(self):
        selected=self.tree.selection()
        if not selected:return
        self.current=int(selected[0]);self.loading=True
        self.vars['description'].set(self.items[self.current]['description']);self.loading=False

    def refresh(self,index):
        from .record_refinement import parse_exhibit_number
        from .exhibits import exhibit_number
        parent=self.items[0].get('parent_id');start,support=parse_exhibit_number(self.app.registry.next_exhibit_number(self.trust_id,parent))
        self.current=None;self.tree.delete(*self.tree.get_children())
        for i,item in enumerate(self.items):
            item['number']=exhibit_number(start,support+i) if parent else exhibit_number(start+i)
            self.tree.insert('','end',iid=str(i),values=(item['number'],Path(item['source']).name,item['description']))
        self.tree.selection_set(str(index));self.tree.see(str(index));self.selected_changed()

    def move(self,direction):
        if self.current is None:return
        index=self.current;target=index+direction
        if not 0<=target<len(self.items):return
        self.items[index],self.items[target]=self.items[target],self.items[index];self.refresh(target)

    def reorder(self,source,target):
        from .list_order import reordered
        self.items=reordered(self.items,int(source),int(target));self.refresh(int(target))

    def save(self):
        try:keys=self.app.registry.import_exhibit_batch(self.trust_id,self.items)
        except (OSError,ValueError,sqlite3.Error) as exc:self.status.set(public_error(exc));return
        self.destroy()
        if self.editor:self.editor.destroy()
        self.panel.refresh(keys[-1] if keys else None);self.panel.status.set(str(len(keys))+' Exhibits imported. Original files unchanged.')


class ExhibitBatchDeletion(Form):
    def __init__(self,panel,rows):
        super().__init__(panel.app,'Delete Selected Exhibits',owner=panel.winfo_toplevel());self.panel=panel
        self.selection=[(r['trust_id'],r['id']) for r in rows]
        self.review={key:self.app.registry.removal_summary(trust,'exhibit',key) for trust,key in self.selection}
        ttk.Label(self.body,text='Delete '+str(len(rows))+' selected Exhibit record(s)? Their associations will be removed; unrelated records and original source files remain.',wraplength=620).pack(fill='x')
        tree=table(self.body,{'number':('Exhibit',80),'description':('Description',340),'links':('Associations',95)});tree.configure(height=min(8,len(rows)))
        for row in rows:tree.insert('','end',values=(row['number'],row['description'],len(self.review[row['id']]['links'])))
        if any(s['children'] for s in self.review.values()):ttk.Label(self.body,text='Supporting Exhibits not selected will be retained as primary Exhibits.',wraplength=600).pack(fill='x',pady=6)
        self.field('files','Managed files','Keep managed files',choices=('Keep managed files','Delete associated managed files'),readonly=True)
        self.field('reason','Explanation (optional)',text=True)
        self.save_button.configure(text='Delete Selected')

    def save(self):
        try:warnings=self.app.registry.remove_exhibit_batch(self.selection,self.values()['reason'],confirmed=True,delete_files=self.vars['files'].get()=='Delete associated managed files',review=self.review)
        except (OSError,ValueError,sqlite3.Error) as exc:self.status.set(public_error(exc));return
        self.destroy();self.panel.refresh();self.panel.status.set('\n'.join(warnings) or 'Selected Exhibit records removed. Unrelated records and original source files retained.')


class RecordPicker(Form):
    def __init__(self,owner,trust_id,callback):
        super().__init__(owner.app,'Link Existing Record',owner=owner);self.owner=owner;self.trust_id=trust_id;self.callback=callback
        self.field('category','Record category','Minute',choices=('Minute','Resolution','Person','Organization','Trust','Asset'),readonly=True)
        self.field('search','Search');self.tree=table(self.body,{'label':('Existing Record',480)});self.tree.configure(height=7)
        self.rows={};self.vars['category'].trace_add('write',lambda *a:self.refresh());self.vars['search'].trace_add('write',lambda *a:self.refresh());self.save_button.configure(text='Link');self.refresh()

    def refresh(self):
        self.tree.delete(*self.tree.get_children());self.rows={};registry=self.app.registry;kind=self.vars['category'].get()
        if kind in ('Minute','Resolution'):
            rows=[]
            for minute in registry.minutes_for_trust(self.trust_id):
                if kind=='Minute':rows.append(('minute',minute['id'],'Minute '+minute['number']+' — '+minute['subject']))
                else:
                    for r in registry.get_minute(self.trust_id,minute['id'])['resolutions']:rows.append(('resolution',r['id'],'Minute '+minute['number']+' / Resolution '+str(r['number'])+' — '+r['text'][:90]))
        else:rows=[('identity',r['id'],r['name']+' — '+r['kind']) for r in registry.directory(kind=kind.lower())]
        for target_kind,key,label in rows:
            if self.vars['search'].get().casefold() in label.casefold():self.rows[key]=(target_kind,key,label);self.tree.insert('','end',iid=key,values=(label,))

    def save(self):
        selected=self.tree.selection()
        if selected:self.callback(*self.rows[selected[0]]);self.destroy()

class ExhibitEditor(Form):
    def __init__(self,panel,row=None,source=None,owner=None,*,trust_id=None):
        if row:row=panel.app.registry.get_exhibit(row['trust_id'],row['id'])
        super().__init__(panel.app,'Edit Exhibit' if row else 'Add Exhibit',owner=owner);self.panel=panel;self.row=row;self.source=source;self.trust_id=row['trust_id'] if row else trust_id or self.app.selected_trust
        self.pairs=[];self.labels={};self.inherited=[];self.primary_pair=None
        ttk.Label(self.body,text=self.app.registry.get(self.trust_id)['name'],wraplength=560).pack(anchor='w')
        self.attachment_text=tk.StringVar(value=row['number']+' — '+row['original_name'] if row else Path(source).name if source else 'No File Attached (optional)')
        ttk.Label(self.body,textvariable=self.attachment_text,wraplength=560).pack(anchor='w')
        if not row:ttk.Button(self.body,text='Attach File',command=self.choose_files).pack(anchor='w',pady=4)
        self.field('kind','Exhibit type','Supporting' if row and row['parent_id'] else 'Primary',choices=('Primary','Supporting'),readonly=True)
        self.parents={r['number']+' — '+r['description']:r['id'] for r in self.app.registry.list_exhibits(self.trust_id,filter_by='Primary') if not row or r['id']!=row['id']}
        parent_label=next((label for label,key in self.parents.items() if row and key==row['parent_id']),'')
        self.parent_frame=ttk.Frame(self.body)
        self.field('parent','Primary Exhibit',parent_label,choices=tuple(self.parents) or ('No primary Exhibits yet',),parent=self.parent_frame,readonly=True)
        if row and row['parent_id']:self.parent_frame.pack(fill='x')
        self.field('number','Exhibit Number',row['number'] if row else self.app.registry.next_exhibit_number(self.trust_id))
        self.number_label=self.widgets['number'].master.pack_slaves()[self.widgets['number'].master.pack_slaves().index(self.widgets['number'])-1]
        def type_changed(*args):
            supporting=self.vars['kind'].get()=='Supporting'
            if supporting:self.parent_frame.pack(fill='x',before=self.number_label)
            else:self.parent_frame.pack_forget()
            parent=self.parents.get(self.vars['parent'].get()) if supporting else None
            if not supporting or parent:self.vars['number'].set(self.app.registry.next_exhibit_number(self.trust_id,parent))
        self.vars['kind'].trace_add('write',type_changed);self.vars['parent'].trace_add('write',type_changed)
        self.field('description','Description *',(row or {}).get('description',Path(source).stem if source else ''))
        if row:
            from .schedules_ui import RelatedSchedules
            ttk.Button(self.body,text='Related Schedules',command=lambda:RelatedSchedules(self.app,'exhibit',row['id'],owner=self)).pack(anchor='w',pady=5)
        controls=ttk.Frame(self.body);controls.pack(fill='x',pady=(12,2))
        ttk.Label(controls,text='Related Records (Assets / Minutes / Entities)').pack(side='left');ttk.Button(controls,text='Link Existing',command=lambda:RecordPicker(self,self.trust_id,self.add_pair)).pack(side='left',padx=6)
        ttk.Button(controls,text='Remove Link',command=self.remove_pair).pack(side='left');self.go_button=ttk.Button(controls,text='Go to Record',command=self.go_to,state='disabled');self.go_button.pack(side='left',padx=6)
        ttk.Button(controls,text='Add New Asset',command=lambda:self.add_new_related('asset')).pack(side='left',padx=3)
        ttk.Button(controls,text='Add New Minute',command=lambda:self.add_new_related('minute')).pack(side='left',padx=3)
        self.links_tree=table(self.body,{'label':('Record',380),'source':('Association',100)});self.links_tree.configure(height=5)
        self.links_tree.bind('<<TreeviewSelect>>',lambda e:self.navigation_label())
        if row:
            for link in self.app.registry.exhibit_related_records(self.trust_id,row['id']):
                pair=(link['target_kind'],link['target_id']);self.labels[pair]=link['label']
                if link['inherited']:self.inherited.append(pair)
                else:self.pairs.append(pair)
        if row and row['primary_link_id']:
            link=next(r for r in row['links'] if r['id']==row['primary_link_id']);self.primary_pair=(link['target_kind'],link['target_id'])
        self.refresh_links()

    def add_new_related(self,kind):
        from .relationships_ui import watch_created
        self.app.select_trust(self.trust_id)
        if kind=='minute':
            from .minutes_ui import MinuteEditor
            child=MinuteEditor(self.app,owner=self)
        else:
            from .ui import RecordEditor
            child=RecordEditor(self.app,kind='asset',owner=self)
        watch_created(self,child,lambda key:self.add_pair('minute' if kind=='minute' else 'identity',key,('Minute '+self.app.registry.get_minute(self.trust_id,key)['number']) if kind=='minute' else self.app.registry.get(key)['name']))
        return child

    def choose_files(self):
        sources=filedialog.askopenfilenames(parent=self,title='Select Exhibit files (optional)',filetypes=[('All files','*')])
        if len(sources)>1:
            if self.vars['kind'].get()=='Supporting' and not self.parents.get(self.vars['parent'].get()):
                self.status.set('Select an existing primary Exhibit.');return
            return ImportReview(self.panel,sources,editor=self)
        if sources:
            previous=Path(self.source).stem if self.source else ''
            self.source=sources[0];self.attachment_text.set(Path(self.source).name)
            if self.vars['description'].get() in ('',previous):self.vars['description'].set(Path(self.source).stem)

    def add_pair(self,kind,key,label):
        pair=(kind,key)
        if pair not in self.pairs:self.pairs.append(pair)
        self.labels[pair]=label;self.refresh_links()

    def refresh_links(self):
        selected=self.links_tree.selection();chosen=self.visible[int(selected[0])] if selected else None
        self.links_tree.delete(*self.links_tree.get_children());self.visible=list(dict.fromkeys(self.pairs+self.inherited))
        for i,pair in enumerate(self.visible):self.links_tree.insert('','end',iid=str(i),values=(self.labels[pair],'Direct' if pair in self.pairs else 'Inherited from parent'))
        if self.primary_pair is not None and self.primary_pair not in self.pairs:self.primary_pair=None
        if chosen in self.visible:self.links_tree.selection_set(str(self.visible.index(chosen)))
        self.navigation_label()

    def navigation_label(self):
        selected=self.links_tree.selection()
        if not selected:self.go_button.configure(text='Go to Record',state='disabled');return
        kind,key=self.visible[int(selected[0])]
        category='Minute' if kind in ('minute','resolution') else 'Asset' if self.app.registry.get(key)['kind']=='asset' else 'Entity'
        self.go_button.configure(text='Go to '+category+' Record',state='normal')

    def remove_pair(self):
        selected=self.links_tree.selection()
        if not selected:return
        pair=self.visible[int(selected[0])]
        if pair not in self.pairs:self.status.set('This association is inherited. Edit its primary Exhibit to remove it.');return
        self.pairs.remove(pair);self.refresh_links()

    def go_to(self):
        selected=self.links_tree.selection()
        if selected:navigate(self.app,self.trust_id,*self.visible[int(selected[0])])

    def save(self):
        values=self.values()
        primary=self.primary_pair
        try:
            parent=self.parents.get(values.get('parent')) if values['kind']=='Supporting' else None
            if values['kind']=='Supporting' and not parent:raise ValueError('Select an existing primary Exhibit.')
            if self.row:
                warnings=self.app.registry.update_exhibit(self.trust_id,self.row['id'],description=values['description'],links=self.pairs,primary=primary,expected_modified=self.row['modified_at'],parent_id=parent,number=values['number']);key=self.row['id']
            else:
                parent=self.parents.get(values.get('parent')) if values['kind']=='Supporting' else None
                if values['kind']=='Supporting' and not parent:raise ValueError('Select an existing primary Exhibit.')
                key=self.app.registry.import_exhibit(self.trust_id,self.source,values['description'],parent_id=parent,links=self.pairs,primary=primary,number=values['number']);warnings=[]
        except (OSError,ValueError,sqlite3.Error) as exc:self.status.set(public_error(exc));return
        if not self.row and getattr(self,'created_callback',None):self.created_callback(key)
        self.destroy();self.panel.refresh(key);self.panel.status.set('\n'.join(warnings) if warnings else 'Exhibit saved. Original source unchanged.')


def navigate(app,trust_id,kind,key):
    from .ui import existing_record_form,focus_window
    previous=existing_record_form(app,kind,key)
    if previous:
        if kind=='resolution':
            from .schedules_ui import reveal_resolution
            reveal_resolution(previous,key)
        return focus_window(previous,record_navigation=True)
    if kind=='identity':
        from .ui import RecordEditor
        return RecordEditor(app,app.registry.get(key),relationships=True)
    from .minutes_ui import MinuteEditor
    app.select_trust(trust_id);app.notebook.select(app.documents);app.document_tabs.select(app.minutes_page)
    if kind=='minute':return MinuteEditor(app,key)
    from contextlib import closing
    with closing(app.registry.connect()) as db:minute_id=db.execute('SELECT minute_id FROM minute_resolutions WHERE id=?',(key,)).fetchone()[0]
    editor=MinuteEditor(app,minute_id,trust_id=trust_id)
    from .schedules_ui import reveal_resolution
    reveal_resolution(editor,key)
    return editor


class LinkedExhibits(Form):
    def __init__(self,app,trust_id,kind,key,owner=None):
        owner=owner or app.grab_current()
        super().__init__(app,'Related Exhibits' if kind=='identity' else 'Linked Exhibits',owner=owner)
        self.trust_id=trust_id;self.kind=kind;self.key=key;self._picker=None;self._exhibit_editor=None
        self.save_button.pack_forget()
        for button in self.save_button.master.winfo_children():
            if isinstance(button,ttk.Button) and button.cget('text')=='Cancel':button.configure(text='Close')
        if kind=='identity':ttk.Label(self.body,text=app.registry.get(key)['name'],font=('Segoe UI',11,'bold')).pack(anchor='w')
        ttk.Label(self.body,text='Exhibits and links are saved here immediately; closing the original editor does not undo them. Application Don’t Save can discard the session. Unlink retains the file; edit inherited links at the primary Exhibit.',wraplength=600).pack(anchor='w')
        columns={'number':('Exhibit Number',110),'description':('Description',340),'source':('Association',130)}
        if kind=='identity':columns={'trust':('Trust',220),**columns}
        self.tree=table(self.body,columns);self.tree.configure(height=7)
        bar=ttk.Frame(self.body);bar.pack(fill='x')
        ttk.Button(bar,text='Link Existing Exhibit',command=self.choose).pack(side='left')
        self.unlink_button=ttk.Button(bar,text='Unlink',command=self.unlink);self.unlink_button.pack(side='left',padx=6)
        self.view_button=ttk.Button(bar,text='View Exhibit',command=self.view);self.view_button.pack(side='left')
        self.tree.bind('<<TreeviewSelect>>',lambda e:self.buttons());self.tree.bind('<Double-1>',lambda e:self.view())
        self.refresh()

    def save(self):self.destroy()

    def buttons(self):
        selected=self.tree.selection();row=self.rows.get(selected[0]) if selected else None
        direct=bool(row and any((link['target_kind'],link['target_id'])==(self.kind,self.key) for link in row['links']))
        self.unlink_button.configure(state='normal' if direct else 'disabled');self.view_button.configure(state='normal' if row else 'disabled')

    def feedback(self,text,success=False):
        self.status_label.configure(foreground='#19733b' if success else '#982b24');self.status.set(text)

    def refresh(self,select=None):
        selected=select or (self.tree.selection()[0] if self.tree.selection() else None)
        self.tree.delete(*self.tree.get_children())
        rows=self.app.registry.list_exhibits(identity_id=self.key) if self.kind=='identity' else self.app.registry.exhibits_for_record(self.trust_id,self.kind,self.key,self.kind=='minute')
        self.rows={row['id']:row for row in rows}
        for row in rows:
            direct=any((link['target_kind'],link['target_id'])==(self.kind,self.key) for link in row['links'])
            values=[row['number'],row['description'],'Linked' if direct else 'Inherited / related']
            if self.kind=='identity':values.insert(0,row['trust_name'])
            self.tree.insert('','end',iid=row['id'],values=values)
        if selected in self.rows:self.tree.selection_set(selected);self.tree.see(selected)
        self.buttons()

    def choose(self):
        if self._picker and self._picker.winfo_exists():self._picker.lift();return self._picker
        self._picker=ExhibitPicker(self);return self._picker

    def link_selected(self,row):
        related=self.app.registry.exhibit_related_records(row['trust_id'],row['id'])
        if not any((link['target_kind'],link['target_id'])==(self.kind,self.key) for link in related):
            self.app.registry.link_exhibit(row['trust_id'],row['id'],self.kind,self.key)
        self.refresh(row['id']);self.app.event_generate('<<RegistryReferencesChanged>>',when='tail');self.feedback('Exhibit linked.',success=True)

    def unlink(self):
        if not self.tree.selection():return
        key=self.tree.selection()[0];row=self.rows[key]
        if not any((l['target_kind'],l['target_id'])==(self.kind,self.key) for l in row['links']):self.feedback('This link comes from its primary Exhibit or a resolution. Manage it at that source.');return
        try:self.app.registry.unlink_exhibit(row['trust_id'],key,self.kind,self.key)
        except (OSError,ValueError,sqlite3.Error) as exc:self.feedback(public_error(exc));return
        self.refresh();self.app.event_generate('<<RegistryReferencesChanged>>',when='tail');self.feedback('Association removed. Exhibit and file retained.',success=True)

    def open_editor(self,row):
        if self._exhibit_editor and self._exhibit_editor.winfo_exists():self._exhibit_editor.lift();return self._exhibit_editor
        self._exhibit_editor=ExhibitEditor(self,row=row,owner=self);return self._exhibit_editor

    def view(self):
        if self.tree.selection():return self.open_editor(self.rows[self.tree.selection()[0]])


class ExhibitPicker(Form):
    def __init__(self,owner):
        super().__init__(owner.app,'Link Existing Exhibit',owner=owner);self.owner=owner;self.rows={}
        self.save_button.configure(text='Link')
        self.trust_choices=self.app.trust_captions()
        relevant={r['trust_id'] for r in self.app.registry.relationships(target_id=owner.key)} if owner.kind=='identity' else {owner.trust_id}
        labels=sorted(self.trust_choices,key=lambda label:(self.trust_choices[label] not in relevant,label.casefold()))
        if owner.kind=='identity':self.field('trust','Trust','All trusts',choices=('All trusts',*labels),readonly=True)
        else:ttk.Label(self.body,text=self.app.registry.get(owner.trust_id)['name']).pack(anchor='w')
        self.field('search','Search')
        self.tree=table(self.body,{'trust':('Trust',220),'number':('Exhibit Number',110),'description':('Description',380)});self.tree.configure(height=7)
        for variable in self.vars.values():variable.trace_add('write',lambda *a:self.refresh())
        self.refresh()

    def refresh(self):
        selected=self.tree.selection();self.tree.delete(*self.tree.get_children())
        trust=self.trust_choices.get(self.vars['trust'].get()) if 'trust' in self.vars else self.owner.trust_id
        rows=self.app.registry.list_exhibits(trust,self.vars['search'].get());self.rows={}
        for row in rows:
            if self.owner.kind=='identity' and any((link['target_kind'],link['target_id'])==('identity',self.owner.key) for link in row['related']):continue
            self.rows[row['id']]=row;self.tree.insert('','end',iid=row['id'],values=(row['trust_name'],row['number'],row['description']))
        if selected and selected[0] in self.rows:self.tree.selection_set(selected[0])

    def save(self):
        selected=self.tree.selection()
        if selected:
            try:self.owner.link_selected(self.rows[selected[0]])
            except (OSError,ValueError,sqlite3.Error) as exc:self.status.set(public_error(exc));return
            self.destroy()


def global_documents(app):
    # Retained call compatibility; all global searching uses the existing view.
    view=app.open_global_registry();view.category.set('Exhibit');return view
