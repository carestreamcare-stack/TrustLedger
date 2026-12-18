# SPDX-License-Identifier: MPL-2.0
"""Small relationship controls built on existing editors and authoritative IDs."""
import tkinter as tk
from tkinter import ttk
from contextlib import closing
from datetime import date
from .ui import Form,table,RecordEditor


class Choose(Form):
    def __init__(self,owner,title,rows,callback):
        super().__init__(getattr(owner,'app',owner),title,owner=owner);self.rows=dict(rows);self.callback=callback
        self.field('search','Search');self.tree=table(self.body,{'label':('Record',540)})
        self.vars['search'].trace_add('write',lambda *a:self.show());self.show();self.save_button.configure(text='Select')
        self.tree.bind('<Double-1>',lambda e:self.save())
    def show(self):
        self.tree.delete(*self.tree.get_children())
        for key,label in self.rows.items():
            if self.vars['search'].get().casefold() in label.casefold():self.tree.insert('','end',iid=key,values=(label,))
    def save(self):
        if self.tree.selection():
            key=self.tree.selection()[0]
            self.destroy()
            self.callback(key)


def asset_trust_context(editor,callback,title):
    """Resolve a creation context from the Asset draft, never sidebar selection."""
    registry=editor.app.registry
    associations=[dict(row) for row in editor.role_items]
    # Include unfinished date/trust edits without flushing or changing the draft
    # merely because a context picker is opened and subsequently cancelled.
    if editor.role_index is not None:
        associations[editor.role_index].update(trust_id=editor.trust_choices.get(editor.role_trust.get()),start_date=editor.role_start.get(),end_date=editor.role_end.get())
    trusts={r['id']:r for r in registry.trusts() if r['active']}
    recorded={r['trust_id'] for r in associations if r.get('trust_id') in trusts}
    identity=editor.identity or {'active':1}
    current={r['trust_id'] for r in associations if r.get('trust_id') in trusts and registry._current_relationship({'active':1,'effective_date':'',**r},identity,date.today().isoformat())}
    if len(current)==1:return callback(next(iter(current)))
    # Retained historical associations remain valid explicit link contexts under
    # the existing service. They never become an automatic current default.
    allowed=current or recorded or (set(trusts) if not associations else set())
    if not allowed:
        editor.status.set('No valid trust is available. Review the Asset’s trust associations before creating a related record.');return
    rows=[(key,trusts[key]['name']+(' — association not currently effective' if recorded and not current else '')) for key in sorted(allowed,key=lambda k:(trusts[k]['name'].casefold(),k))]
    return Choose(editor,title,rows,callback)


class DirectLinks(ttk.LabelFrame):
    def __init__(self,parent,editor,kind,*,readonly=False):
        self.editor=editor;self.app=editor.app;self.kind=kind;self.readonly=readonly
        super().__init__(parent,text='Related Records' if readonly else 'Related Minutes' if kind=='asset' else 'Related Assets',padding=6);self.pack(fill='both',expand=True,pady=6)
        self.tree=table(self,{'label':('Record',220),'type':('Record Type',110),'description':('Description / Subject',260),'relationship':('Relationship',240),'date':('Date',120)} if readonly else {'label':('Record',440)});self.tree.configure(height=12 if readonly else 3)
        self.tree.bind('<Double-1>',lambda e:self.open());self.tree.bind('<Return>',lambda e:self.open())
        bar=ttk.Frame(self)
        if not readonly:bar.pack(fill='x')
        for text,command in (() if readonly else (('Link Existing',self.choose),('Add New',self.new),('Open',self.open),('Unlink',self.unlink))):ttk.Button(bar,text=text,command=command).pack(side='left',padx=3)
        self.refresh()
        self.editor.bind('<FocusIn>',lambda event:self.refresh() if self.winfo_exists() and self.winfo_viewable() else None,add='+')
    def refresh(self):
        selected=self.tree.selection()
        key=self.editor.minute_id if self.kind=='minute' else self.editor.identity.get('id')
        baseline=getattr(self.editor,'direct_links_base',{})
        if key and set(self.editor.direct_links)==set(baseline):
            current=self.app.registry.direct_asset_minutes(self.kind,key,state=True)
            self.editor.direct_links_base=current;self.editor.direct_links=list(current)
        if self.readonly:return self.overview()
        self.tree.delete(*self.tree.get_children())
        for key in self.editor.direct_links:
            if self.kind=='asset':
                with closing(self.app.registry.connect()) as db:r=db.execute('SELECT trust_id FROM minutes WHERE id=?',(key,)).fetchone()
                if not r:continue
                row=self.app.registry.get_minute(r[0],key);label='Minute '+row['number']+(' (VOID)' if row['is_void'] else '')+' — '+row['subject']
            else:label=self.app.registry.get(key)['name']
            self.tree.insert('','end',iid=key,values=(label,))
        self.tree.selection_set([key for key in selected if self.tree.exists(key)])
    def overview(self):
        from .registry_columns import RegistryColumns,timestamp
        from .demo_minute_composer import token
        composer=getattr(self.editor,'composer',None);key=self.editor.minute_id
        overrides={('minute',key):composer.current()} if composer is not None and key else {}
        model=RegistryColumns(self.app.registry,self.editor.trust_id,compositions=overrides)
        refs=model.references(('minute',key)) if key else {}
        if composer is not None:
            for node in composer.current()['nodes']:
                members=[node] if node['type']=='reference' else composer.resolver.list_members(node) if node['type']=='list' else []
                for ref in members:
                    kind,target=ref['kind'],ref['id']
                    if kind=='participant':
                        row=next((r for r in self.editor.participants if token(r)==target),None)
                        if not row:continue
                        kind,target='identity',row['entity_id']
                    if kind=='relationship':
                        row=self.app.registry.get(target)
                        if not row:continue
                        kind,target='identity',row['target_id']
                    refs.setdefault((kind,target),set()).add('Referenced')
        for target in self.editor.direct_links:refs.setdefault(('identity',target),set()).add('Associated')
        for target in self.editor.pending_exhibits:refs.setdefault(('exhibit',target),set()).add('Associated')
        selected=self.tree.selection();self.tree.delete(*self.tree.get_children());self.overview_targets={}
        for index,(node,reasons) in enumerate(sorted(refs.items())):
            kind,target=node
            try:label=model.label(node)
            except KeyError:
                if composer is None:continue
                try:label=composer.resolver.resolve({'type':'reference','kind':kind,'id':target,'display':'Name'})
                except (ValueError,KeyError):continue
            if kind=='identity':row=self.app.registry.get(target) or {};category=row.get('kind','Entity').title()
            else:
                row=({'minute':model.minutes,'exhibit':model.exhibits,'schedule':model.schedules,'entry':model.entries,'resolution':model.resolutions}.get(kind,{}) or {}).get(target,{})
                category=kind.title()
                if kind=='minute' and target in model.minutes:row=self.app.registry.get_minute(model.minutes[target]['trust_id'],target)
            description=row.get('description') or row.get('subject') or row.get('title') or ''
            reason=', '.join(sorted({'Direct' if not r or r in ('Associated','Referenced','document reference','live document category') else r for r in reasons}))
            iid=str(index);self.overview_targets[iid]=node;self.tree.insert('','end',iid=iid,values=(label,category,description,reason,row.get('action_date') or timestamp(row.get('created_at'))));self.tree.set_reference(iid,kind,target)
        self.tree.selection_set([i for i in selected if self.tree.exists(i)])

    def add(self,key):
        if key not in self.editor.direct_links:self.editor.direct_links.append(key)
        self.refresh()
    def choose(self):
        if self.kind=='asset':self.editor.flush_role()
        trust=getattr(self.editor,'trust_id',None) or self.app.selected_trust
        if self.kind=='asset':
            allowed={r['trust_id'] for r in self.editor.role_items if r.get('trust_id')}
            rows=[(m['id'],'Minute '+m['number']+' — '+self.app.registry.get(t)['name']+' — '+m['subject']) for t in allowed for m in self.app.registry.minutes_for_trust(t)]
        else:rows=[(r['id'],r['name']) for r in self.app.registry.directory(kind='asset') if not self.app.registry.relationships(target_id=r['id']) or any(x['trust_id']==trust for x in self.app.registry.relationships(target_id=r['id']))]
        return Choose(self.editor,'Link Existing',rows,self.add)
    def new(self):
        if self.kind=='asset':
            def create(trust):
                from .minutes_ui import MinuteEditor
                child=MinuteEditor(self.app,owner=self.editor,trust_id=trust)
                watch_created(self.editor,child,self.add)
                return child
            return asset_trust_context(self.editor,create,'Select Trust for New Minute')
        trust=self.editor.trust_id
        self.app.select_trust(trust)
        child=RecordEditor(self.app,kind='asset',owner=self.editor)
        watch_created(self.editor,child,self.add)
        return child
    def unlink(self):
        for key in self.tree.selection():self.editor.direct_links.remove(key)
        self.refresh()
    def open(self):
        if self.readonly:
            if self.tree.selection():
                node=self.overview_targets[self.tree.selection()[0]]
                if node[0]=='resolution' and node[1].startswith('draft:'):return self.editor.composer.open_reference({'type':'reference','kind':node[0],'id':node[1],'display':'Text'})
                return open_target(self.app,node)
            return
        if self.tree.selection():open_target(self.app,('minute' if self.kind=='asset' else 'identity',self.tree.selection()[0]))


def watch_created(owner,child,callback):
    ttk.Label(child.body,text='This record is saved separately. Closing the original editor does not undo it. Its link is staged until the original record is saved.',wraplength=540).pack(fill='x',before=child.body.winfo_children()[0])
    child.created_callback=callback
    child.relationship_origin=owner
    child.related_return=True


class RelationshipManager(tk.Toplevel):
    def __init__(self,editor):
        super().__init__(editor);self.editor=editor;self.app=editor.app
        self.title('Manage Relationships');self.transient(editor);self.withdraw();self.geometry('760x650')
        self.body=ttk.Frame(self,padding=10);self.body.pack(fill='both',expand=True)
        self.tabs=ttk.Notebook(self.body);self.tabs.pack(fill='both',expand=True)
        self.trusts=ttk.Frame(self.tabs,padding=6);self.links=ttk.Frame(self.tabs,padding=6)
        self.tabs.add(self.trusts,text='Trust Associations');self.tabs.add(self.links,text='Related Records')
        ttk.Button(self.body,text='Done',command=self.done).pack(side='bottom',anchor='e')
        self.protocol('WM_DELETE_WINDOW',self.done)
    def show(self):
        if not hasattr(self,'direct'):
            self.direct=DirectLinks(self.links,self.editor,'asset')
            exhibits=ttk.LabelFrame(self.links,text='Related Exhibits',padding=6);exhibits.pack(fill='x',pady=8)
            ttk.Button(exhibits,text='Manage Exhibits' if self.editor.identity else 'Link Existing',command=self.editor.related_exhibits).pack(side='left')
            if not self.editor.identity:ttk.Button(exhibits,text='Add New',command=lambda:new_exhibit(self.editor)).pack(side='left',padx=4)
            from .schedules_ui import RelatedSchedules
            ttk.Button(self.links,text='View Related Schedules',command=lambda:RelatedSchedules(self.app,'identity',self.editor.identity['id'],owner=self) if self.editor.identity else self.editor.status.set('Save the Asset before viewing its Schedule relationships.')).pack(anchor='w')
            ttk.Label(self.links,text='Direct Minute links and Trust Associations are staged until Save Asset. Exhibit changes use their existing separate saves.',wraplength=660).pack(fill='x',pady=8)
        self.deiconify();self.lift();self.grab_set()
    def done(self):
        self.editor.flush_role();self.withdraw();self.editor.grab_set();self.editor.focus_set()


def new_exhibit(editor):
    from .exhibits_ui import ExhibitEditor
    def create(trust):
        child=ExhibitEditor(editor.app.exhibits_panel,owner=editor,trust_id=trust)
        def stage(key):
            if key not in editor.pending_exhibits:editor.pending_exhibits.append(key)
            editor.status.set('Exhibit saved separately; its link will be added when this record is saved.')
        watch_created(editor,child,stage)
        return child
    if getattr(editor,'kind',None)=='asset':return asset_trust_context(editor,create,'Select Trust for New Exhibit')
    return create(editor.trust_id)


def choose_staged_exhibit(editor):
    trust=getattr(editor,'trust_id',None) or editor.app.selected_trust
    def stage(key):
        if key not in editor.pending_exhibits:editor.pending_exhibits.append(key)
        editor.status.set('Exhibit link staged until this record is saved.')
    return Choose(editor,'Link Existing Exhibit',[(r['id'],r['number']+' — '+(r['original_name'] or r['description'])) for r in editor.app.registry.list_exhibits(trust)],stage)


def open_target(app,node):
    kind,key=node
    if kind in ('relationship','schedule'):
        from .schedules_ui import open_record
        if kind=='relationship':
            row=app.registry.get(key)
        else:
            try:row=app.registry.schedule(key)
            except (ValueError,TypeError):row=None
        if row:return open_record(app,row['trust_id'],kind,key)
        app.bell();return
    from .ui import existing_record_form,focus_window
    previous=existing_record_form(app,kind,key)
    if previous:
        if kind=='resolution':
            from .schedules_ui import reveal_resolution
            reveal_resolution(previous,key)
        return focus_window(previous,record_navigation=True)
    if kind=='entry':
        from .schedules_ui import ScheduleEntryEditor
        with closing(app.registry.connect()) as db:r=db.execute('SELECT schedule_id FROM schedule_entries WHERE id=?',(key,)).fetchone()
        if r:return ScheduleEntryEditor(app,r[0],key,owner=app.grab_current())
        app.bell();return
    if kind=='identity':
        row=app.registry.get(key)
        if row:return RecordEditor(app,row,relationships=True,owner=app.grab_current())
        app.bell();return
    with closing(app.registry.connect()) as db:
        table='minute_resolutions' if kind=='resolution' else 'minutes' if kind=='minute' else 'exhibits'
        row=db.execute('SELECT trust_id FROM '+table+' WHERE id=?',(key,)).fetchone()
    if row:
        from .schedules_ui import open_record
        return open_record(app,row[0],kind,key)


def cell_navigation(tree,event):
    column=tree.identify_column(event.x);key=tree.identify_row(event.y)
    if not key or tree.identify_region(event.x,event.y) not in ('cell','tree'):return
    displayed=list(tree['displaycolumns']);displayed=list(tree['columns']) if displayed==['#all'] else displayed
    index=int(column[1:])-1
    if index<0 or index>=len(displayed):return
    field=displayed[index]
    if field in ('trusts','relationships') and hasattr(tree,'reference_groups'):
        groups=tree.reference_groups(key);targets=[];captions=[]
        for group in groups:
            targets.append(('identity',group['trust']['id']));captions.append(group['trust']['name'])
            for row in group.get('relationships',[]):
                targets.append(('relationship',row['id']));captions.append(group['trust']['name']+' — '+row['label']+' ('+(row.get('start_date') or 'undated')+' → '+(row.get('end_date') or 'ongoing')+')')
        choices=dict(zip(targets,captions));targets=list(choices);captions=[choices[key] for key in targets];app=tree._root()
        if len(targets)==1:open_target(app,targets[0])
        elif targets:Choose(app,'Open Linked Trust or Relationship',[(str(i),captions[i]) for i in range(len(targets))],lambda i:open_target(app,targets[int(i)]))
        return 'break' if targets else None
    if not field.startswith('related_'):return
    from .registry_columns import RegistryColumns
    kind=tree.reference_kind(key) if callable(tree.reference_kind) else tree.reference_kind
    if kind is None:return
    model=RegistryColumns(tree.registry,tree.reference_scope());refs=model.references((kind,key))
    category=field[8:];targets=[]
    for node in refs:
        k,i=node
        if (category=='minutes' and k in ('minute','resolution') or category=='exhibits' and k=='exhibit' or category=='schedules' and k in ('entry','schedule') or category in ('assets','entities') and k=='identity' and (model.identities[i]['kind']=='asset')==(category=='assets')):targets.append(node)
    app=tree._root()
    if not targets:return
    if len(targets)==1:open_target(app,targets[0])
    elif targets:
        choices={str(i):n for i,n in enumerate(targets)}
        Choose(app,'Open Referenced Record',[(i,model.label(n)) for i,n in choices.items()],lambda i:open_target(app,choices[i]))
    return 'break'


def restore_return(owner,child):
    if type(owner).__name__=='ScheduleEntryEditor':
        kind='exhibit' if type(child).__name__=='ExhibitEditor' else 'minute' if type(child).__name__=='MinuteEditor' else 'identity'
        watch_created(owner,child,lambda key:owner.stage_created(kind,key));owner.child_editor=child
        child.transient(owner)
        def return_to_entry(event):
            if event.widget is child and owner.winfo_exists():owner.grab_set();owner.focus_set()
        child.bind('<Destroy>',return_to_entry,add='+')
        return
    def returned(key):
        child_kind='exhibit' if type(child).__name__=='ExhibitEditor' else 'minute' if type(child).__name__=='MinuteEditor' else 'identity'
        if type(owner).__name__=='ExhibitEditor':
            label='Minute '+owner.app.registry.get_minute(owner.trust_id,key)['number'] if child_kind=='minute' else owner.app.registry.get(key)['name']
            owner.add_pair(child_kind,key,label)
        elif child_kind=='exhibit':
            if key not in owner.pending_exhibits:owner.pending_exhibits.append(key)
        else:
            if key not in owner.direct_links:owner.direct_links.append(key)
            if hasattr(owner,'asset_links'):owner.asset_links.refresh()
    child.created_callback=returned;child.relationship_origin=owner;child.related_return=True
