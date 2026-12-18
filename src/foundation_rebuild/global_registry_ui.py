# SPDX-License-Identifier: MPL-2.0
"""Existing identities and documents in one UUID-based Registry view."""
import tkinter as tk
import sqlite3
from contextlib import closing
from tkinter import ttk
from .ui import RecordEditor, ROLE_LABELS, ASSOCIATIONS, display, table, relationship_state, STATUS_COLORS


def labels(relations,dates=False):
    values=[]
    for row in relations:
        value=display(row['label'],ASSOCIATIONS if row['relationship_type']=='asset_relationship' else ROLE_LABELS)
        if dates:
            start=row.get('start_date') or row.get('effective_date') or ''
            end=row.get('end_date') or ''
            value+=' ('+(start or 'start date unrecorded')+' – '+(end or 'ongoing')+')'
        state=relationship_state([row])
        if state=='missing' and not dates: value+=' (start date unrecorded)'
        if state=='advisory': value+=' (not currently effective)'
        if not row['active']: value+=' (Archived)'
        if value.casefold() not in {v.casefold() for v in values}: values.append(value)
    return ', '.join(values)


class GlobalRegistryView(tk.Toplevel):
    def __init__(self,app):
        super().__init__(app); self.app=app; self.rows={}; self.filtered_trust=None; self.refreshing=False; self.sort=('kind',False)
        self.title('Global Registry'); self.transient(app)
        self.geometry(f'{min(1050,self.winfo_screenwidth()-60)}x{min(740,self.winfo_screenheight()-100)}')
        self.minsize(650,440)
        from .table_display import registry_preferences
        saved=registry_preferences(app.registry).get('_global_registry',{})
        self.layout_state=dict(saved) if isinstance(saved,dict) else {}
        self.layout_state.pop('visible',None)  # Visibility is local to this opening.
        self.split_job=None;self.dragging_split=False
        self.layout=ttk.Panedwindow(self,orient='horizontal');self.layout.pack(fill='both',expand=True)
        self.body=ttk.Frame(self.layout,padding=12);self.layout.add(self.body,weight=1)
        self.preview_host=ttk.Frame(self.layout);self.attachment_preview=None;self.document_preview=None
        self.preview_notice=ttk.Label(self.preview_host,text='Select a Schedule, Minute or Exhibit to preview.',wraplength=240,padding=12)
        self.layout.bind('<Configure>',lambda e:self.queue_split() if e.widget is self.layout else None,add='+')
        self.preview_host.bind('<Map>',lambda e:self.queue_split() if e.widget is self.preview_host else None,add='+')
        self.layout.bind('<ButtonPress-1>',lambda e:setattr(self,'dragging_split',str(self.layout.identify(e.x,e.y))=='0'),add='+')
        self.layout.bind('<ButtonRelease-1>',self.remember_split,add='+')
        self.bind('<Destroy>',self.dispose_split,add='+')
        ttk.Label(self.body,text='Global Registry',font=('Segoe UI',14,'bold')).pack(anchor='w')
        from .workspace import WrapToolbar,fit_panel_labels
        fit_panel_labels(self.body)
        filters=WrapToolbar(self.body); filters.pack(fill='x',pady=8)
        self.search=tk.StringVar(); self.category=tk.StringVar(value='All'); self.trust_filter=tk.StringVar(value='All trusts'); self.archived=tk.BooleanVar()
        ttk.Label(filters,text='Search').pack(side='left')
        ttk.Entry(filters,textvariable=self.search).pack(side='left',fill='x',expand=True,padx=5)
        ttk.Label(filters,text='Category').pack(side='left')
        ttk.Combobox(filters,textvariable=self.category,values=('All','Person','Organization','Trust','Asset','Schedule','Schedule Entry','Minute','Exhibit'),state='readonly',width=13).pack(side='left',padx=5)
        trust_group=ttk.Frame(filters);trust_group.pack(side='left');trust_group.columnconfigure(1,weight=1)
        ttk.Label(trust_group,text='Trust').grid(row=0,column=0,padx=(0,5))
        self.trust_control=ttk.Combobox(trust_group,textvariable=self.trust_filter,state='readonly',width=25); self.trust_control.grid(row=0,column=1,sticky='ew')
        self.preview_visible=tk.BooleanVar(value=False)
        self.preview_button=ttk.Checkbutton(trust_group,text='Preview',variable=self.preview_visible,command=self.toggle_preview);self.preview_button.grid(row=0,column=2,padx=(6,0))
        ttk.Checkbutton(self.body,text='Show Archived',variable=self.archived,command=self.refresh).pack(anchor='w')
        from .entity_contacts import FIELDS
        columns={'name':('Name',230),'kind':('Category',110),'relationships':('Trust / Relationships / Subject',540),'dates':('Dates',350),**{k:(caption,180) for k,caption in FIELDS.items()}}
        from .registry_columns import columns as reference_columns,configure
        columns.update({'date_added':('Date Added',170),**reference_columns('related_exhibits','related_minutes','related_schedules')})
        self.tree=table(self.body,columns,view_key='Global Registry');
        self.tree.reference_groups=lambda key:self.rows[key]['trusts']
        configure(self.tree,lambda key:self.rows[key].get('record_kind','identity') if self.rows[key].get('record_kind')!='schedule' else None,lambda:self.trust_choices.get(self.trust_filter.get()))
        self.tree.configure(height=6)
        for column in ('name','kind','relationships'): self.tree.heading(column,command=lambda c=column:self.sort_by(c))
        self.tree.bind('<<TreeviewSelect>>',lambda event:self.show_details())
        self.tree.bind('<Double-1>',lambda event:self.edit())
        self.tree.bind('<Return>',lambda event:self.edit())
        self.tree.bind('<Configure>',lambda e:self.tree.see(self.tree.selection()[0]) if self.tree.selection() else None,add='+')
        actions=WrapToolbar(self.body); actions.pack(fill='x')
        new=ttk.Menubutton(actions,text='New Entity');new.pack(side='left',padx=(0,6))
        menu=tk.Menu(new,tearoff=False);new.configure(menu=menu)
        for kind,caption in (('person','New Person'),('organization','New Organization')):
            menu.add_command(label=caption,command=lambda k=kind:RecordEditor(app,kind=k,relationships=True,owner=self))
        self.edit_button=ttk.Button(actions,text='Edit Record',command=self.edit); self.edit_button.pack(side='left')
        self.open_button=ttk.Button(actions,text='Open Trust',command=self.open_trust); self.open_button.pack(side='left',padx=6)
        self.count=tk.StringVar(); ttk.Label(actions,textvariable=self.count).pack(side='right')
        self.selected_name=tk.StringVar(value='Select a record to see its relationships.')
        ttk.Label(self.body,textvariable=self.selected_name,font=('Segoe UI',11,'bold')).pack(anchor='w',pady=(12,0))
        self.warning=tk.StringVar(); ttk.Label(self.body,textvariable=self.warning,foreground='#996300',wraplength=850).pack(anchor='w',fill='x')
        details=ttk.Frame(self.body);details.pack(fill='x')
        self.detail_text=tk.Text(details,height=4,wrap='word',state='disabled',font=('Segoe UI',10),relief='flat',padx=4,pady=4)
        scroll=ttk.Scrollbar(details,command=self.detail_text.yview);scroll.pack(side='right',fill='y');self.detail_text.pack(fill='x',expand=True);self.detail_text.configure(yscrollcommand=scroll.set)
        self.associated_box=ttk.LabelFrame(self.body,text='Associated identities and assets',padding=6)
        self.associated=table(self.associated_box,{'name':('Name',230),'kind':('Category',110),'roles':('Recorded relationships',500)}); self.associated.configure(height=4)
        for tree in (self.tree,self.associated):
            for tag,color in STATUS_COLORS.items(): tree.tag_configure(tag,foreground=color)
        self.associated.bind('<Double-1>',lambda event:self.view_associated())
        self.bind('<Escape>',lambda event:self.destroy())
        for variable in (self.search,self.category,self.trust_filter): variable.trace_add('write',lambda *args:self.refresh())
        self.body.bind('<Configure>',self.fit_left,add='+')
        self.refresh()

    def selected(self):
        keys=self.tree.selection(); return self.rows.get(keys[0]) if keys else None

    def fit_left(self,event):
        if event.widget is self.body:
            height=3 if event.height<560 else 6
            if int(self.tree.cget('height'))!=height:self.tree.configure(height=height)

    def dispose_split(self,event):
        if event.widget is self and self.split_job is not None:self.after_cancel(self.split_job);self.split_job=None

    def queue_split(self):
        if self.split_job is None:self.split_attempts=0;self.split_job=self.after_idle(self.fit_split)

    def fit_split(self):
        self.split_job=None
        if len(self.layout.panes())!=2 or self.dragging_split:return
        total=self.layout.winfo_width()
        if total<100:return
        desired=self.layout_state.get('preview_width',400)
        if not isinstance(desired,(int,float)) or isinstance(desired,bool) or not 100<=desired<=10000:desired=400
        left_min=min(350,total*.55);right_min=min(260,total*.35)
        self.split_target=round(total-max(right_min,min(desired,total-left_min-6)))
        self.layout.sashpos(0,self.split_target)
        self.split_job=self.after_idle(self.verify_split)

    def verify_split(self):
        self.split_job=None
        if len(self.layout.panes())!=2 or self.dragging_split:return
        if abs(self.layout.sashpos(0)-self.split_target)>1 and self.split_attempts<4:
            self.split_attempts+=1;self.split_job=self.after_idle(self.fit_split)

    def set_preview_pane(self,visible):
        present=str(self.preview_host) in self.layout.panes()
        if visible and not present:self.layout.add(self.preview_host,weight=0);self.queue_split()
        elif not visible and present:self.layout.forget(self.preview_host)

    def save_layout(self):
        from .table_display import registry_preferences,preference_path
        from .session_recovery import atomic_json
        settings=registry_preferences(self.app.registry);settings['_global_registry']=self.layout_state
        path=preference_path(self.app.registry);path.parent.mkdir(parents=True,exist_ok=True);atomic_json(path,settings)

    def remember_split(self,event=None):
        if self.dragging_split and len(self.layout.panes())==2:
            self.layout_state['preview_width']=self.layout.winfo_width()-self.layout.sashpos(0);self.save_layout()
        self.dragging_split=False
        self.queue_split()

    def toggle_preview(self):
        self.show_preview()

    def refresh(self):
        if self.refreshing: return
        self.refreshing=True
        try:
            selected=self.tree.selection(); captions={}
            for trust in self.app.registry.directory(kind='trust',include_inactive=self.archived.get()):
                caption=trust['name']; index=2
                while caption in captions or caption=='All trusts': caption=trust['name']+' ('+str(index)+')'; index+=1
                captions[caption]=trust['id']
            self.trust_choices=captions; self.trust_control.configure(values=['All trusts',*captions])
            if self.trust_filter.get() not in captions: self.trust_filter.set('All trusts')
            trust_id=captions.get(self.trust_filter.get())
            wanted=trust_id if trust_id!=self.filtered_trust else selected[0] if selected else None
            self.filtered_trust=trust_id
            rows=self.app.registry.global_entries(self.search.get(),self.category.get(),trust_id,self.archived.get(),include_documents=True)
            category_order={'person':0,'organization':1,'trust':2,'asset':3,'schedule':4,'schedule entry':5,'minute':6,'exhibit':7}
            def sort_key(row):
                identity=row['identity']; summary=self.summary(row)
                value=category_order[identity['kind']] if self.sort[0]=='kind' else summary.casefold() if self.sort[0]=='relationships' else identity['name'].casefold()
                return value,identity['name'].casefold(),identity['id']
            rows.sort(key=sort_key,reverse=self.sort[1])
            self.rows={r['identity']['id']:r for r in rows}; self.tree.delete(*self.tree.get_children())
            from .registry_columns import RegistryColumns
            references=RegistryColumns(self.app.registry,trust_id)
            for key,row in self.rows.items():
                summary=self.summary(row)
                from .entity_contacts import FIELDS
                kind=row.get('record_kind','identity');entity=row['identity'] if kind!='identity' else self.app.registry.get(key)
                dates=row.get('dates','; '.join(g['trust']['name']+': '+labels(g['relationships'],True) for g in row['trusts']))
                if kind!='identity' and dates:dates=('Action date: ' if kind=='minute' else 'Entry date (entered): ' if kind=='entry' else 'Date added: ')+dates
                from .registry_columns import timestamp
                projected=references.values(kind,key)
                cells=dict(name=entity['name'],kind=entity['kind'].title(),relationships=summary,dates=dates,**{k:entity.get(k,'') for k in FIELDS},**projected)
                self.tree.insert('','end',iid=key,values=[cells.get(c,'') for c in self.tree['columns']],tags=() if entity['kind']=='asset' else (relationship_state([r for g in row['trusts'] for r in g['relationships']]),))
            if wanted and self.tree.exists(wanted): self.tree.selection_set(wanted)
            self.count.set(str(len(rows))+' records'); self.show_details()
        finally: self.refreshing=False

    def sort_by(self,column):
        self.sort=(column,not self.sort[1] if self.sort[0]==column else False)
        self.refresh()

    @staticmethod
    def summary(row):
        return row.get('summary','; '.join(g['trust']['name']+': '+labels(g['relationships']) for g in row['trusts']))

    def show_details(self):
        row=self.selected(); self.associated.delete(*self.associated.get_children())
        self.edit_button.configure(state='normal' if row else 'disabled')
        kind=row.get('record_kind') if row else None
        self.preview_button.configure(state='normal' if self.preview_available() else 'disabled')
        trust=bool(row and row['identity']['kind']=='trust'); self.open_button.configure(state='normal' if trust else 'disabled')
        self.selected_name.set(row['identity']['name']+' — '+row['identity']['kind'].title() if row else 'Select a record to see its relationships.')
        self.warning.set('')
        if row and row['identity']['kind']=='asset':
            messages=self.app.registry.asset_warnings(row['identity']['id'])
            if messages: self.warning.set('Potential Ownership Conflict\n'+'\n'.join(messages))
        if row:
            from .completeness import explanation,status
            kind=row.get('record_kind','identity')
            result=status(self.app.registry,kind,row['identity']['id'],self.trust_choices.get(self.trust_filter.get())) if kind!='identity' else None
            reason=result[1] if result else explanation(self.app.registry,row['identity']['id'],self.trust_choices.get(self.trust_filter.get()))
            if reason:self.warning.set('\n'.join(value for value in (self.warning.get(),reason) if value))
        self.associated_box.pack_forget()
        self.detail_text.configure(state='normal');self.detail_text.delete('1.0','end')
        if row:
            record=row.get('record') or self.app.registry.get(row['identity']['id'])
            description=record.get('description') or record.get('subject') or record.get('title') or record.get('notes','')
            lines=[description] if description else []
            for group in row['trusts']:
                text=group['trust']['name']+': '+(labels(group['relationships'],True) if not row.get('record_kind') else 'Belongs to this trust')
                for relation in group['relationships']:
                    if relation.get('acquisition_date'):text+='; Acquisition Date: '+relation['acquisition_date']
                    if relation.get('notes'):text+='; '+relation['notes']
                lines.append(text)
            self.detail_text.insert('1.0','\n'.join(lines))
        self.detail_text.configure(state='disabled');self.show_preview()
        if not row: return
        if trust:
            self.associated_box.pack(fill='both',expand=True)
            for record in row['associated']:
                identity=record['identity']
                self.associated.insert('','end',iid=identity['id'],values=(identity['name'],identity['kind'].title(),labels(record['associations'],True)),tags=(relationship_state(record['associations']),))

    def preview_available(self):
        return any(row.get('record_kind') in ('minute','schedule','exhibit') for row in self.rows.values())

    def show_preview(self):
        row=self.selected();kind=row.get('record_kind') if row else None
        self.preview_notice.pack_forget()
        if self.attachment_preview:self.attachment_preview.clear();self.attachment_preview.pack_forget()
        if self.document_preview:self.document_preview.clear('Select a supported record.');self.document_preview.pack_forget()
        # Reserve the split for a result set containing previewable records.
        # Adding it on the first click would wrap filters, move the table and
        # make the second click of a double-click hit another widget.
        visible=self.preview_visible.get() and self.preview_available()
        self.set_preview_pane(visible)
        if not visible:return
        self.queue_split()
        if kind not in ('minute','schedule','exhibit'):
            self.preview_notice.configure(text='No preview for this record.' if row else 'Select a Schedule, Minute or Exhibit to preview.')
            self.preview_notice.pack(fill='x');return
        try:
            registry=self.app.registry;key=row['identity']['id'];record=row['record'];trust_id=record['trust_id']
            if kind=='exhibit':
                from .document_preview import DocumentPreview
                from .record_refinement import managed_exhibit_path,claimed_by_another
                from .exhibits import checksum
                if self.attachment_preview is None:
                    self.attachment_preview=DocumentPreview(self.preview_host)
                    self.attachment_preview.bind('<Map>',lambda e:self.queue_split() if e.widget is self.attachment_preview else None,add='+')
                preview=self.attachment_preview;preview.pack(fill='both',expand=True)
                record=registry.get_exhibit(trust_id,key)
                if record.get('file_mode')=='manual':
                    preview.set_integrity('No File Attached')
                    preview.details.set('No File Attached: Exhibit has no associated document.');return
                # Locate/read only. Viewing must not record an external rename or
                # refresh a machine-local identity in the authoritative dataset.
                path=managed_exhibit_path(registry.exhibit_root(),record)
                with closing(registry.connect()) as db:
                    if claimed_by_another(db,record,path):raise ValueError('Link Unavailable: file belongs to another Exhibit.')
                integrity='File Missing — managed file unavailable' if not path.is_file() else 'Verified' if checksum(path)==record['sha256'] else 'Modified outside TrustLedger — original checksum differs'
                preview.show_file(path,record['number']+' — '+record['description'],integrity=integrity)
            else:
                from .generated_preview import GeneratedPreview,minute_blocks
                if self.document_preview is None:
                    self.document_preview=GeneratedPreview(self.preview_host,'Saved document')
                    self.document_preview.bind('<Map>',lambda e:self.queue_split() if e.widget is self.document_preview else None,add='+')
                self.document_preview.pack(fill='both',expand=True)
                if kind=='minute':
                    from .minute_export import MinuteExport
                    blocks=minute_blocks(MinuteExport(registry,trust_id,key).document_data())
                else:
                    from .schedule_report import schedule_report,report_blocks
                    report=schedule_report(registry,trust_id,schedule_id=key)
                    blocks=[dict(kind='heading',text=report['trust_name']),dict(text='Relationships evaluated as of '+report['as_of']),*report_blocks(report)]
                self.document_preview.show_blocks(blocks)
        except (OSError,ValueError,sqlite3.Error) as exc:
            if kind=='exhibit' and self.attachment_preview:
                self.attachment_preview.set_integrity('Link Unavailable');self.attachment_preview.details.set(str(exc))
            elif self.document_preview:self.document_preview.clear('Preview unavailable: '+str(exc))

    def select_identity(self,key):
        if not self.tree.exists(key):
            self.search.set(''); self.category.set('All'); self.refresh()
        if self.tree.exists(key): self.tree.selection_set(key); self.tree.see(key); self.show_details()

    def view_associated(self):
        keys=self.associated.selection()
        if keys: self.select_identity(keys[0])

    def edit(self):
        row=self.selected()
        if row:
            kind=row.get('record_kind')
            if kind:
                key=row['identity']['id'];trust_id=row['record']['trust_id']
                if kind=='entry':
                    from .ui import existing_form,focus_window
                    from .schedules_ui import ScheduleEntryEditor
                    previous=existing_form(self.app,'ScheduleEntryEditor',lambda w:getattr(w,'key',None)==key)
                    if previous:return focus_window(previous,record_navigation=True)
                    self.app.select_trust(trust_id)
                    editor=ScheduleEntryEditor(self.app,row['record']['schedule_id'],key,owner=self)
                    editor.bind('<Destroy>',lambda e:self.refresh() if e.widget is editor and self.winfo_exists() else None,add='+')
                    return editor
                if kind=='schedule':
                    self.app.select_trust(trust_id)
                    self.app.notebook.select(self.app.documents);self.app.document_tabs.select(self.app.schedules_page)
                    panel=self.app.schedules_panel
                    panel.choice.set(next(label for label,definition in panel.definitions.items() if definition['id']==key));panel.show()
                    return panel.edit() if panel.composer_mode else panel.definition(True)
                from .schedules_ui import open_record
                return open_record(self.app,trust_id,kind,key)
            from .ui import existing_record_form,focus_window
            previous=existing_record_form(self.app,'identity',row['identity']['id'])
            if previous:return focus_window(previous,record_navigation=True)
            editor=RecordEditor(self.app,row['identity'],relationships=True); editor.transient(self)
            return editor

    def open_trust(self):
        row=self.selected()
        if row and row['identity']['kind']=='trust':
            self.withdraw(); self.app.select_trust(row['identity']['id']); self.app.lift()
