# SPDX-License-Identifier: MPL-2.0
"""User-facing projection and ordered pending selection; no registry writes."""
from contextlib import closing
import re
from . import model

CATEGORIES=('People','Organizations','Assets','Exhibits','Minutes','Resolutions','Trusts','Schedules','Attendees','Signatories')


def natural(value):return tuple((0,int(part)) if part.isdigit() else (1,part.casefold()) for part in re.split(r'(\d+)',value))


class _LibraryData:
    """Short-lived read projection; no open connection or stored record state."""
    def __init__(self,registry,trust):
        import json
        from foundation_rebuild.entity_contacts import FIELDS,ACTION
        from foundation_rebuild.schedules import letters
        self.registry=registry;self.trust=trust;self.projections={}
        with closing(registry.connect()) as db:
            db.execute('BEGIN')
            self.identities={r['id']:dict(r) for r in db.execute('SELECT * FROM identities ORDER BY name COLLATE NOCASE,id')}
            for table in {registry._profile(r['kind']) for r in self.identities.values()}:
                for raw in db.execute('SELECT * FROM '+table):
                    detail=dict(raw);key=detail.pop('identity_id')
                    if key in self.identities:self.identities[key].update(detail)
            contacts={}
            for row in db.execute('SELECT subject_id,after_json FROM audit_entries WHERE action=? ORDER BY recorded_at,rowid',(ACTION,)):
                contacts[row[0]]=json.loads(row[1]).get('contacts',{})
            for key,entity in self.identities.items():
                if entity['kind']!='asset':entity.update({field:contacts.get(key,{}).get(field,'') for field in FIELDS})
            self.relations=[dict(r) for r in db.execute('SELECT * FROM relationships ORDER BY recorded_at,id')]
            self.by_id={**self.identities,**{r['id']:r for r in self.relations}}
            self.documents=[]
            for kind,table,group in (('exhibit','exhibits','Exhibits'),('minute','minutes','Minutes'),('resolution','minute_resolutions','Resolutions'),('schedule','schedules','Schedules')):
                data=[dict(r) for r in db.execute('SELECT * FROM '+table+' WHERE trust_id=?'+(" AND active=1 AND deleted_at='' ORDER BY position,id" if kind=='schedule' else ''),(trust,))]
                for index,row in enumerate(data,1):
                    node=model.reference(kind,row['id'],'Identifier and title')
                    if kind=='schedule':label='Schedule '+letters(index)+(' — '+row['title'] if row['title'] else '')
                    elif kind=='exhibit':
                        from foundation_rebuild.exhibits import exhibit_number
                        label='Exhibit '+exhibit_number(row['primary_sequence'],row['support_sequence'])+(' — '+row['description'] if row['description'] else '')
                    else:label=registry._schedule_target(db,kind,row['id'],trust)
                    self.documents.append(dict(key=row['id'],category=group,label=label,node=node,search=' '.join(str(v) for v in row.values()),sort=label))

    def __getattr__(self,name):return getattr(self.registry,name)
    def get(self,key):return self.by_id.get(key)
    def directory(self,search='',kind=None,include_inactive=False):
        return [r for r in self.identities.values() if (include_inactive or r['active']) and (kind is None or r['kind']==kind) and search.casefold() in ' '.join(str(v) for v in r.values()).casefold()]
    def relationships(self,trust_id=None,target_id=None,rel_type=None,include_inactive=True):
        return [r for r in self.relations if (trust_id is None or r['trust_id']==trust_id) and (target_id is None or r['target_id']==target_id) and (rel_type is None or r['relationship_type']==rel_type) and (include_inactive or r['active'])]
    def group_classifications(self,group_type):
        from foundation_rebuild.backend import CATEGORIES as asset_categories
        return list(asset_categories) if group_type=='asset_category' else sorted({r['label'] for r in self.relations if r['relationship_type']==group_type},key=str.casefold)


def _read_resolver(resolver,data):
    from copy import copy
    result=copy(resolver);result.registry=data;return result


def rows(resolver,search='',category='All Record Types',scope='Trust-related records'):
    registry=resolver.registry
    if not isinstance(registry,_LibraryData):
        registry=_LibraryData(registry,resolver.trust);resolver=_read_resolver(resolver,registry)
    key=(resolver.trust,resolver.context_date(),scope)
    if key not in registry.projections:
        related={};result=[]
        for rel in registry.relationships(trust_id=resolver.trust):related.setdefault(rel['target_id'],[]).append(rel)
        for entity in registry.identities.values():
            relationships=related.get(entity['id'],[])
            if scope!='All existing records' and not relationships and entity['id']!=resolver.trust:continue
            group={'person':'People','organization':'Organizations','asset':'Assets','trust':'Trusts'}[entity['kind']]
            current=[r for r in relationships if registry._current_relationship(r,entity,resolver.context_date())];chosen=current or relationships
            node={**model.reference('identity',entity['id'],'Name and role' if chosen else 'Name'),'relationship_ids':[r['id'] for r in chosen]}
            capacity=', '.join(dict.fromkeys(r['label'] for r in chosen));label=entity['name']+(' — '+capacity if capacity else '')
            searchable=' '.join(str(v) for v in entity.values())+' '+' '.join(str(v) for r in relationships for v in r.values())
            result.append(dict(key=entity['id'],category=group,label=label,node=node,search=searchable,sort=entity['name']))
        result.extend(registry.documents)
        if hasattr(resolver,'context_rows'):result.extend(resolver.context_rows())
        registry.projections[key]=sorted(result,key=lambda r:(CATEGORIES.index(r['category']),natural(r['sort']),r['key']))
    needle=search.casefold()
    return [r for r in registry.projections[key] if (category=='All Record Types' or r['category']==category) and needle in (r['label']+' '+r['search']).casefold()]


class Selection:
    def __init__(self):self.keys=[];self.nodes={};self.labels={}
    def sync(self,visible,selected,range_selection=False):
        selected=set(selected);visible_keys={r['key'] for r in visible}
        self.keys=[key for key in self.keys if key not in visible_keys or key in selected]
        if range_selection:self.keys=[key for key in self.keys if key not in selected]
        for row in visible:
            key=row['key']
            if key in selected:
                if key not in self.keys:self.keys.append(key)
                self.nodes[key]=row['node'];self.labels[key]=row['label']
    def clear(self):self.keys=[];self.nodes={};self.labels={}






class UnifiedLibrary:
    """One existing Selection/model projection for document and structured lists."""
    def build_library(self):
        import tkinter as tk
        from tkinter import ttk
        self.selection=Selection();self.refreshing_library=False;self.selection_range=False;self.destination_node=None
        ttk.Label(self.library,text='Record Library',font=('TkDefaultFont',12,'bold')).pack(anchor='w')
        self.destination=tk.StringVar(value='Attendees' if hasattr(self,'section_node') else 'Document at cursor')
        controls=ttk.Frame(self.library);controls.pack(fill='x',pady=(3,2));controls.columnconfigure(1,weight=1)
        self.destination_control=ttk.Combobox(controls,textvariable=self.destination,state='readonly')
        self.destination_control.bind('<<ComboboxSelected>>',lambda e:self.destination_changed(restore=True))
        self.record_type=tk.StringVar(value='All Records');self.record_scope=tk.StringVar(value='Trust-related records');self.search=tk.StringVar()
        self.category_control=ttk.Combobox(controls,textvariable=self.record_type,state='readonly');self.search_entry=ttk.Entry(controls,textvariable=self.search)
        ttk.Label(controls,text='Add to:').grid(row=0,column=0,sticky='w',padx=(0,4));self.destination_control.grid(row=0,column=1,columnspan=3,sticky='ew',pady=1)
        ttk.Label(controls,text='Category:').grid(row=1,column=0,sticky='w',padx=(0,4));self.category_control.grid(row=1,column=1,sticky='ew',pady=1)
        ttk.Label(controls,text='Search:').grid(row=1,column=2,sticky='w',padx=(5,3));self.search_entry.grid(row=1,column=3,sticky='ew',pady=1)
        controls.columnconfigure(3,weight=1);self.category_control.configure(width=12);self.search_entry.configure(width=12)
        footer=ttk.Frame(self.library);footer.pack(side='bottom',fill='x')
        self.records_area=ttk.Frame(self.library);self.records_area.pack(fill='both',expand=True,pady=3)
        self.records=ttk.Treeview(self.records_area,columns=('member','name','capacity'),show='headings',selectmode='extended',height=1)
        from tkinter import font as tkfont
        style=ttk.Style(self.records);style.configure('ComposerLibrary.Treeview',rowheight=tkfont.Font(self.records,font=style.lookup('Treeview','font') or 'TkDefaultFont').metrics('linespace')+6);self.records.configure(style='ComposerLibrary.Treeview')
        self.records.heading('member',text='✓');self.records.column('member',width=28,minwidth=28,stretch=False,anchor='center')
        self.records.heading('name',text='Name / Record');self.records.heading('capacity',text='Role / Capacity')
        self.records.column('name',width=190);self.records.column('capacity',width=150)
        scroll=ttk.Scrollbar(self.records_area,command=self.records.yview);scroll.pack(side='right',fill='y');self.records.configure(yscrollcommand=scroll.set);self.records.pack(fill='both',expand=True)
        self.records.bind('<<TreeviewSelect>>',self.selection_changed);self.records.bind('<Double-1>',self.insert_from_library);self.records.bind('<Return>',self.insert_from_library)
        self.records.bind('<ButtonPress-1>',self.selection_gesture,add='+');self.records.bind('<KeyPress>',self.selection_gesture,add='+');self.records.bind('<Button-3>',self.record_context)
        self.selection_row=ttk.Frame(footer);self.library_footer=footer
        self.selection_label=tk.StringVar();ttk.Label(self.selection_row,textvariable=self.selection_label,wraplength=350).pack(side='left',fill='x',expand=True)
        self.clear_button=ttk.Button(self.selection_row,text='Clear',width=5,command=self.clear_selection)
        buttons=ttk.Frame(footer);buttons.pack(fill='x',pady=1);self.library_buttons=buttons
        self.category_button=ttk.Button(buttons,text='Add Entire Category',command=self.insert_list);self.category_button.pack(side='left',fill='x',expand=True)
        self.insert_button=ttk.Button(buttons,text='Add Selected',command=self.insert_record);self.insert_button.pack(side='left',padx=(4,2))
        self.remove_selected_button=ttk.Button(buttons,text='Remove Selected',command=self.remove_selected);self.remove_selected_button.pack(side='left',padx=(0,2))
        formats=ttk.Frame(footer);formats.pack(fill='x')
        self.presentation=tk.StringVar(value='Lines');self.display_as=tk.StringVar(value='Name and role')
        ttk.Label(formats,text='Layout').grid(row=0,column=0,sticky='w');ttk.Label(formats,text='Display As').grid(row=0,column=2,sticky='w',padx=(5,3))
        self.presentation_control=ttk.Combobox(formats,textvariable=self.presentation,values=model.PRESENTATIONS,state='readonly',width=10);self.presentation_control.grid(row=0,column=1,sticky='ew',padx=(3,0))
        self.display_control=ttk.Combobox(formats,textvariable=self.display_as,state='readonly',width=18);self.display_control.grid(row=0,column=3,sticky='ew')
        for i in (1,3):formats.columnconfigure(i,weight=1)
        for control in (self.presentation_control,self.display_control):control.bind('<<ComboboxSelected>>',lambda e:self.library_format())
        bottom=ttk.Frame(footer);bottom.pack(fill='x',pady=2)
        menu=self.new_record_button=ttk.Menubutton(bottom,text='+ New Record');menu.pack(side='left');items=tk.Menu(menu,tearoff=False);menu.configure(menu=items);self.new_menu=items
        kinds=[('person','Person'),('organization','Organization'),('asset','Asset'),('exhibit','Exhibit'),('minute','Minute')]
        if hasattr(self,'resolution_new'):kinds.insert(0,('resolution','Resolution'))
        for kind,label in kinds:items.add_command(label=label,command=lambda k=kind:self.new_record(k))
        self.refresh_category_button=ttk.Button(bottom,text='Review Category Refresh',command=self.review_category_refresh)
        self.membership_label=tk.StringVar();ttk.Label(bottom,textvariable=self.membership_label,wraplength=260).pack(side='right',fill='x',expand=True,padx=(5,0))
        self.review_frame=ttk.Frame(self.library);self.review_text=tk.Text(self.review_frame,height=8,wrap='word',takefocus=False);self.review_text.pack(fill='both',expand=True)
        actions=ttk.Frame(self.review_frame);actions.pack(fill='x');ttk.Button(actions,text='Cancel',command=self.cancel_review).pack(side='right')
        self.review_apply=ttk.Button(actions,text='Apply Refresh');self.review_apply.pack(side='right',padx=4)
        from foundation_rebuild.ui import OrganizationHint
        from foundation_rebuild.help_content import HINTS
        self.library_hints=[OrganizationHint(widget,HINTS[key]) for widget,key in (
            (self.destination_control,'destination'),(self.insert_button,'selected'),
            (self.new_record_button,'new'),(self.category_button,'minute_category' if self.doc['kind']=='Minute' else 'schedule_category'),
            (self.refresh_category_button,'refresh'))]
        self._search_pending=None
        self.search.trace_add('write',self.search_changed)
        for variable in (self.record_type,self.record_scope):variable.trace_add('write',lambda *a:self.refresh_library())
        self.bind('<Destroy>',self.cancel_library_search,add='+')
        self.destination_changed()

    def destination_choices(self):
        return (('Attendees','Resolutions','Signatories') if hasattr(self,'section_node') else ())+('Document at cursor','New custom list')+(('Selected custom list',) if self.destination_node and not self.destination_node.get('minute_section') else ())

    def destination_changed(self,restore=False):
        self.cancel_review()
        self.destination_control.configure(values=self.destination_choices())
        section={'Attendees':'attendee','Signatories':'signatory','Resolutions':'resolution'}.get(self.destination.get())
        if section and hasattr(self,'section_node'):
            node=self.ensure_section(section) if restore else self.section_node(section)
            if node is not None:
                self.presentation.set(node['presentation']);self.display_as.set(node['display'])
            self.record_type.set('Resolutions' if section=='resolution' else 'People')
        self.refresh_library();self.update_format_choices()

    def category_resolver(self):
        # Category eligibility is current; Minute rendering/capacity history is not.
        resolver=model.Resolver(self.registry,self.trust_id)
        if hasattr(self.resolver,'context_rows'):resolver.context_rows=self.resolver.context_rows
        return resolver

    def category_queries(self,registry=None):
        registry=registry or self.registry
        result={'All Records':None,**{name:{'group_type':'record_type','classification':name} for name in CATEGORIES}}
        result['Organizations']['scope']='All existing records'
        result['Trustees']={'group_type':'role','classification':'trustee'}
        for group in ('role','asset_relationship','asset_category'):
            for value in registry.group_classifications(group):
                label={'trustee':'Trustees','co-trustee':'Co-Trustees','co trustee':'Co-Trustees','beneficiary':'Beneficiaries'}.get(value.casefold(),value.title())
                if group!='role':label=('Assets — ' if group=='asset_category' else 'Asset association — ')+value
                if label=='Trustees':continue
                if label in result and isinstance(result[label],dict):label=group.replace('_',' ').title()+' — '+value
                result[label]={'group_type':group,'classification':value}
        return result

    def cancel_library_search(self,event=None):
        if event is not None and event.widget is not self:return
        if getattr(self,'_search_pending',None) is not None:
            self.after_cancel(self._search_pending);self._search_pending=None

    def search_changed(self,*args):
        if getattr(self,'_preparing_library',False):return
        self.cancel_review()
        self.cancel_library_search();self._search_pending=self.after(140,self.run_library_search)

    def run_library_search(self):
        self.cancel_library_search()
        if not getattr(self,'_closing',False):self.refresh_library()

    def library_revision(self):
        from datetime import date
        path=self.registry.path
        if not path.is_file():raise ValueError('The dataset is unavailable; no database was initialized.')
        def stamp(p):
            try:r=p.stat();return (r.st_ino,r.st_size,r.st_mtime_ns,r.st_ctime_ns)
            except FileNotFoundError:return None
        editor=getattr(self,'editor',None)
        context=repr((editor.participants,editor.resolutions,editor.is_void)) if editor else ''
        return (id(self.registry),str(path.resolve()),self.trust_id,date.today().isoformat(),self.resolver.context_date(),context,tuple(stamp(path.with_name(path.name+suffix)) for suffix in ('','-wal','-journal')))

    def refresh_library(self):
        from copy import deepcopy
        if getattr(self,'_preparing_library',False):return
        self.cancel_review()
        self.cancel_library_search();self._preparing_library=True
        try:
            revision=self.library_revision();fresh=revision!=getattr(self,'_library_revision',None)
            if fresh:
                self._library_data=_LibraryData(self.registry,self.trust_id);self._prepared_categories={}
                self._library_revision=revision
                self.categories=self.category_queries(self._library_data);self.category_control.configure(values=tuple(self.categories))
            category=self.record_type.get();query=self.categories.get(category)
            changed=category!=getattr(self,'last_category',None)
            if changed:
                self.last_category=category
                if self.search.get():self.search.set('')
            cache_key=(category,self.record_scope.get(),self.destination.get()=='Resolutions')
            if cache_key not in self._prepared_categories:
                resolver=_read_resolver(self.resolver,self._library_data)
                projected=rows(resolver,'',query[1] if isinstance(query,tuple) else 'All Record Types','All existing records' if category in ('All Records','All Record Types') or isinstance(query,dict) and query.get('scope')=='All existing records' else self.record_scope.get())
                if isinstance(query,dict):
                    current=model.Resolver(self._library_data,self.trust_id)
                    if hasattr(resolver,'context_rows'):current.context_rows=resolver.context_rows
                    allowed={(n['kind'],n['id']):n for n in current.members(query)}
                    projected=[{**r,'node':deepcopy(allowed[(r['node']['kind'],r['node']['id'])])} for r in projected if (r['node']['kind'],r['node']['id']) in allowed]
                if self.doc['kind']=='Minute' and self.destination.get()=='Resolutions' and hasattr(self,'editor'):
                    allowed={r.get('id') or r.get('_draft_key') for r in self.editor.resolutions};projected=[r for r in projected if r['node']['kind']=='resolution' and r['key'] in allowed]
                for row in projected:
                    row['needle']=(row['label']+' '+row['search']).casefold()
                    entity=self._library_data.get(row['node']['id']) if row['node']['kind']=='identity' else None
                    capacity=', '.join(dict.fromkeys(self._library_data.get(key)['label'] for key in row['node'].get('relationship_ids',[]))) if entity else ''
                    row['values']=('',entity['name'],capacity) if entity else ('',row['label'],'')
                self._prepared_categories[cache_key]=projected
            prepared=self._prepared_categories[cache_key]
            if fresh or changed or cache_key!=getattr(self,'_classification_key',None):self.classification_members=[deepcopy(r['node']) for r in prepared]
            self._classification_key=cache_key;needle=self.search.get().casefold();projected=[r for r in prepared if needle in r['needle']]
            self.current_category_query=query if isinstance(query,dict) else None
            if projected!=getattr(self,'library_rows',None):
                self.refreshing_library=True
                try:
                    self.library_rows=projected;self.library_nodes=[r['node'] for r in projected]
                    old=self.records.get_children();wanted={r['key'] for r in projected};removed=[key for key in old if key not in wanted]
                    if removed:self.records.delete(*removed)
                    for row in projected:
                        key=row['key'];values=row['values']
                        if not self.records.exists(key):self.records.insert('','end',iid=key,values=values)
                        elif tuple(self.records.item(key,'values'))[1:]!=values[1:]:self.records.item(key,values=values)
                    if self.records.get_children()!=tuple(r['key'] for r in projected):
                        for index,row in enumerate(projected):self.records.move(row['key'],'',index)
                    selected=[r['key'] for r in projected if r['key'] in self.selection.keys]
                    if tuple(selected)!=self.records.selection():self.records.selection_set(selected)
                finally:self.refreshing_library=False
            self.selection_summary(refresh=False);self.category_button.configure(text='Add Entire Category ('+str(len(prepared))+')',state='normal' if prepared and category not in ('All Records','All Record Types') else 'disabled')
            if fresh:self.update_format_choices(refresh=False)
            self.refresh_membership()
        finally:self._preparing_library=False


    def selection_summary(self,refresh=True):
        names=[self.selection.labels[k] for k in self.selection.keys];self.selection_label.set(str(len(names))+' selected')
        if names:self.selection_row.pack(fill='x',before=self.library_buttons);self.clear_button.pack(side='right')
        else:self.selection_row.pack_forget();self.clear_button.pack_forget()
        self.insert_button.configure(text='Add Selected',state='normal' if names else 'disabled')
        if refresh:self.refresh_membership()

    def selection_status(self,node):
        if node['type']!='list':
            self.destination_node=None;self.destination.set('Document at cursor');self.destination_control.configure(values=self.destination_choices());self.update_format_choices();return
        from copy import deepcopy
        self.destination_node=deepcopy(node);self.text.mark_set('library_destination',self.text.index('insert'));self.text.mark_gravity('library_destination','left')
        label={'attendee':'Attendees','signatory':'Signatories','resolution':'Resolutions'}.get(node.get('minute_section'),'Selected custom list')
        previous=self.destination.get()
        self.destination.set(label);self.destination_control.configure(values=self.destination_choices());self.presentation.set(node['presentation']);self.display_as.set(node['display'])
        if label=='Resolutions' and previous!=label:self.record_type.set('Resolutions')
        elif label in ('Attendees','Signatories') and previous=='Resolutions':self.record_type.set('People')
        self.status.set(self.resolver.list_label(node));self.update_format_choices()

    def target_list(self):
        section={'Attendees':'attendee','Signatories':'signatory','Resolutions':'resolution'}.get(self.destination.get())
        if section and hasattr(self,'section_node'):return self.section_node(section)
        if self.destination.get()=='Selected custom list':
            try:
                nodes=self.text.nodes('library_destination','library_destination+1c')
                if nodes and nodes[0]['type']=='list':return nodes[0]
            except Exception as exc:
                import tkinter as tk
                if not isinstance(exc,tk.TclError):raise
        return None

    def update_format_choices(self,refresh=True):
        node=self.target_list();choices=tuple(dict.fromkeys([node['display'],*self.resolver.display_choices(node)])) if node else ('Name','Name and role','Description','Identifier','Identifier and title')
        self.display_control.configure(values=choices)
        if self.display_as.get() not in choices:self.display_as.set(choices[0])
        source=bool(node and self.doc['kind']=='Minute' and (node.get('category_sources') or node.get('query')))
        if source:self.refresh_category_button.pack(side='left',padx=3)
        else:self.refresh_category_button.pack_forget()
        state='Minute snapshot' if node and node.get('minute_section') else 'Live category · current Registry' if node and node.get('updating') else 'Fixed membership'
        self.membership_label.set(state)
        if refresh:self.refresh_membership()

    def destination_members(self,reference):
        node=self.target_list()
        if node is None:return []
        section=node.get('minute_section')
        if section and hasattr(self,'editor'):
            source=self.editor.resolutions if section=='resolution' else [p for p in self.editor.participants if p['kind']==section]
            from foundation_rebuild.demo_minute_composer import token
            if reference['kind']=='participant' and section!='resolution':
                original=next((p for p in self.editor.participants if token(p)==reference['id']),None)
                if original and original['kind']!=section:reference=model.reference('identity',original['entity_id'])
            if reference['kind']=='identity' and section!='resolution':return [model.reference('participant',token(p)) for p in source if p['entity_id']==reference['id']]
            return [model.reference('resolution' if section=='resolution' else 'participant',token(p)) for p in source if token(p)==reference['id']]
        return [m for m in self.resolver.list_members(node) if (m['kind'],m['id'])==(reference['kind'],reference['id'])]

    def removable_members(self,reference):
        node=self.target_list();members=self.destination_members(reference)
        if node is None:return []
        if node.get('minute_section')=='resolution':
            from foundation_rebuild.demo_minute_composer import token
            members=[m for m in members if not next(r for r in self.editor.resolutions if token(r)==m['id']).get('is_void')]
        if node.get('updating'):members=[m for m in members if any((r['kind'],r['id'])==(m['kind'],m['id']) for r in node.get('static_members',[]))]
        return members

    def refresh_membership(self):
        if not hasattr(self,'remove_selected_button'):return
        if not getattr(self,'_preparing_library',False) and self.library_revision()!=getattr(self,'_library_revision',None):
            self.refresh_library();return
        node=self.target_list();member_keys=set();removable=set();identities={};participants={}
        if node:
            section=node.get('minute_section')
            if section and hasattr(self,'editor'):
                from foundation_rebuild.demo_minute_composer import token
                source=self.editor.resolutions if section=='resolution' else [p for p in self.editor.participants if p['kind']==section]
                for p in source:
                    pair=('resolution' if section=='resolution' else 'participant',token(p));member_keys.add(pair)
                    if section!='resolution':identities.setdefault(p['entity_id'],set()).add(pair)
                    if section!='resolution' or not p.get('is_void'):removable.add(pair)
                participants={token(p):p for p in self.editor.participants}
            else:
                resolver=_read_resolver(self.resolver,self._library_data) if hasattr(self,'_library_data') else self.resolver
                member_keys={(m['kind'],m['id']) for m in resolver.list_members(node)}
                removable={(m['kind'],m['id']) for m in node.get('static_members',[])}&member_keys if node.get('updating') else member_keys
        def matches(ref):
            pair=(ref['kind'],ref['id'])
            if ref['kind']=='identity' and identities:return identities.get(ref['id'],set())
            if ref['kind']=='participant' and ref['id'] in participants and participants[ref['id']]['kind']!=node.get('minute_section'):return identities.get(participants[ref['id']]['entity_id'],set())
            return {pair}&member_keys
        for row in getattr(self,'library_rows',[]):
            value='✓' if matches(row['node']) else ''
            if self.records.exists(row['key']) and self.records.set(row['key'],'member')!=value:self.records.set(row['key'],'member',value)
        enabled=any(matches(self.selection.nodes[k])&removable for k in self.selection.keys)
        self.remove_selected_button.configure(state='normal' if enabled else 'disabled')

    def remove_selected(self):
        self.selection_changed();node=self.target_list()
        if node is None:return
        refs=[];seen=set()
        for key in self.selection.keys:
            for ref in self.removable_members(self.selection.nodes[key]):
                pair=(ref['kind'],ref['id'])
                if pair not in seen:seen.add(pair);refs.append(ref)
        if not refs:return
        # Route every removal through the same guarded contextual actions. Collapse
        # their existing history commits into a single batch Undo operation.
        self.text.break_typing();before=self.text.state();history=list(self.text.history)
        section=node.get('minute_section')
        for ref in refs:
            current=self.target_list()
            if current is None:break
            index=next((self.text.index(name) for name in self.text.window_names() if section and self.text.objects[name].get('minute_section')==section),'library_destination')
            self.remove_clicked_member(index,ref)
        self.text.history=history;self.text.commit(before)
        self.refresh_library();self.history_buttons()

    def replace_target(self,node):
        section=node.get('minute_section')
        index=next((self.text.index(name) for name in self.text.window_names() if section and self.text.objects[name].get('minute_section')==section),'library_destination')
        index=self.text.index(index);self.text.mark_set('insert',index)
        self.text.replace_object(index,[node]);self.destination_node=node
        name=next((name for name in self.text.window_names() if self.text.index(name)==index),None)
        if name:self.text.choose(self.text.nametowidget(name))
        self.update_format_choices()

    def library_format(self):
        node=self.target_list()
        if node:self.replace_target({**node,'presentation':self.presentation.get(),'display':self.display_as.get()})

    def insert_from_library(self,event=None):
        if event is not None and getattr(event,'keysym','') in ('Return','KP_Enter'):self.selection_changed();self.insert_record();return 'break'
        self.selection_changed()
        key=self.records.identify_row(event.y) if event is not None and hasattr(event,'y') and event.y else self.records.focus()
        row=next((r for r in self.library_rows if r['key']==key),None)
        if row:
            if self.add_to_destination([row['node']]) is not False:self.clear_selection()
        else:self.insert_record()
        return 'break'

    def insert_record(self):
        self.selection_changed();nodes=self.selected_records()
        if not nodes:self.show_library.set(True);self.toggle_if_hidden();self.records.focus_set();return
        if self.add_to_destination(nodes) is not False:self.clear_selection()

    def refresh_classification(self):self.refresh_library()

    def insert_list(self):
        self.refresh_library()
        if self.classification_members and self.add_to_destination(self.classification_members,self.current_category_query,self.record_type.get()) is not False:self.clear_selection()

    def add_to_destination(self,nodes,query=None,label=None):
        from copy import deepcopy
        nodes=[ref for a,b,ref in self.resolver.parts(model.record_list(nodes,presentation='Lines',display=self.display_as.get()))[1]]
        if query and self.doc['kind']=='Minute':nodes=self.snapshot_capacities(nodes)
        node=self.target_list()
        if node:
            node=deepcopy(node)
            previous={m['id'] for m in node['members']}
            if query and self.doc['kind'] in model.UPDATING_KINDS:
                if not node.get('updating'):node['static_members']=deepcopy(node['members']);node.update(query=deepcopy(query),updating=True,source_label=label)
                elif query!=node['query'] and query not in node.get('additional_queries',[]):node.setdefault('additional_queries',[]).append(deepcopy(query))
            else:
                field='static_members' if node.get('updating') else 'members'
                for member in nodes:
                    if not any((r['kind'],r['id'])==(member['kind'],member['id']) for r in node.get(field,[])):node.setdefault(field,[]).append(deepcopy(member))
            if self.doc['kind']!='Minute' and not node.get('updating') and not query:
                node['query']=None;node.pop('source_label',None)
            if self.doc['kind']=='Minute':self.note_category(node,nodes,query,label,previous)
            self.replace_target(node);return True
        if query or len(nodes)>1 or self.destination.get()=='New custom list':
            node=model.record_list(nodes,query,bool(query and self.doc['kind'] in model.UPDATING_KINDS),self.presentation.get(),self.display_as.get())
            if label:node['source_label']=label
            if query and self.doc['kind']=='Minute':self.note_category(node,nodes,query,label,set())
            start=self.text.index('insert')
            self.text.insert_nodes([node],replace_selection=False)
            self.text.mark_set('library_destination',start);self.text.mark_gravity('library_destination','left');self.destination_node=deepcopy(node);self.destination.set('Selected custom list');self.destination_control.configure(values=self.destination_choices());self.update_format_choices()
        else:self.text.insert_nodes(nodes,replace_selection=False)
        return True

    def snapshot_capacities(self,nodes):
        from copy import deepcopy
        result=deepcopy(nodes)
        for node in result:
            if node['kind']=='identity':
                from foundation_rebuild.minutes import participant_capacities,ROLE_LABELS
                roles=participant_capacities(self.registry,self.trust_id,node['id'],self.resolver.context_date())
                node['capacity_snapshot']=', '.join(ROLE_LABELS.get(role,role) for role in roles)
                node['description_snapshot']=self.resolver.resolve({**node,'display':'Description'})
        return result

    def note_category(self,node,members,query,label,previous):
        from copy import deepcopy
        keys=[m['id'] for m in members]
        if query:
            sources=node.setdefault('category_sources',[]);source=next((s for s in sources if s['query']==query),None)
            if source is None:source=dict(query=deepcopy(query),label=label,member_ids=[],owned_ids=[],capacities={});sources.append(source)
            source['member_ids']=list(dict.fromkeys([*source['member_ids'],*keys]));source['owned_ids']=list(dict.fromkeys([*source['owned_ids'],*(key for key in keys if key not in previous)]))
            for member in members:
                source['capacities'].setdefault(member['id'],member.get('capacity_snapshot',''))
                if 'description_snapshot' in member:source.setdefault('descriptions',{}).setdefault(member['id'],member['description_snapshot'])
        elif node.get('category_sources'):node['independent_ids']=list(dict.fromkeys([*node.get('independent_ids',[]),*keys]))

    def review_category_refresh(self):
        from copy import deepcopy
        node=self.target_list()
        if not node:return
        if node.get('minute_section'):return self.refresh_minute_categories()
        sources=deepcopy(node.get('category_sources',[]))
        if not sources and node.get('query'):sources=[dict(query=deepcopy(node['query']),member_ids=[],owned_ids=[],capacities={})]
        if not sources:return
        existing={m['id']:m for m in node['members']};desired={};owned=set();lines=[]
        for source in sources:
            members=self.snapshot_capacities(self.category_resolver().members(source['query']));source['member_ids']=[m['id'] for m in members];desired.update({m['id']:m for m in members});owned.update(source['owned_ids'])
        independent=set(node.get('independent_ids',[]))|set(existing)-owned;removes=(owned-set(desired)-independent)&set(existing);adds=set(desired)-set(existing);updates={};description_updates={}
        for key in tuple(removes):
            baselines=[source['capacities'][key] for source in sources if key in source['capacities']]
            if existing[key].get('capacity_snapshot') not in baselines:
                removes.remove(key);lines.append('Keep manually recorded capacity: '+self.resolver.resolve(existing[key]))
        for key in (set(desired)&set(existing))-independent:
            old=existing[key].get('capacity_snapshot');new=desired[key].get('capacity_snapshot');baselines=[s['capacities'][key] for s in sources if key in s['capacities']]
            if old!=new and (old is None or old in baselines):updates[key]=new
            elif old!=new:lines.append('Keep manually recorded capacity: '+self.resolver.resolve(existing[key]))
            old=existing[key].get('description_snapshot');new=desired[key].get('description_snapshot');baselines=[s['descriptions'][key] for s in sources if key in s.get('descriptions',{})]
            if old!=new and (old is None or old in baselines):description_updates[key]=new
            elif old!=new:lines.append('Keep manually recorded description: '+self.resolver.resolve(existing[key]))
        for action,keys in [('Add',adds),('Remove category reference',removes),('Update recorded capacity',updates),('Update recorded description',description_updates)]:
            for key in sorted(keys):lines.append(action+': '+self.resolver.resolve(desired.get(key,existing.get(key))))
        if not lines:lines=['No membership, capacity or description changes.']
        def apply():
            changed=deepcopy(node);changed['members']=[m for m in changed['members'] if m['id'] not in removes]
            for member in changed['members']:
                if member['id'] in updates:
                    if updates[member['id']] is not None:member['capacity_snapshot']=updates[member['id']]
                if member['id'] in description_updates and description_updates[member['id']] is not None:member['description_snapshot']=description_updates[member['id']]
            changed['members'].extend(deepcopy(desired[key]) for key in desired if key in adds)
            for source in sources:
                source['owned_ids']=[key for key in source['member_ids'] if key in owned or key in adds]
                for key in source['member_ids']:
                    if key in adds or key in updates:source['capacities'][key]=desired[key].get('capacity_snapshot','')
                    if (key in adds or key in description_updates) and 'description_snapshot' in desired[key]:source.setdefault('descriptions',{})[key]=desired[key]['description_snapshot']
            changed['category_sources']=sources;self.replace_target(changed)
        self.review_changes(lines,apply)

    def list_dialog(self,node,callback,editing=False):
        # Editing uses the same visible library; no second member picker.
        self.selection_status(node);self.show_library.set(True);self.toggle_if_hidden();return self.library

    def review_changes(self,lines,apply):
        self.records_area.pack_forget();self.review_frame.pack(fill='both',expand=True)
        self.review_text.configure(state='normal');self.review_text.delete('1.0','end');self.review_text.insert('1.0','Review changes to this Minute only:\n\n'+'\n'.join(lines));self.review_text.configure(state='disabled')
        from copy import deepcopy
        def state():
            value=self.text.state()
            return deepcopy((value[0],value[2:],self.target_list(),self.resolver.context_date(),self.section_draft() if hasattr(self,'section_draft') else None))
        before=state()
        def commit():
            if state()!=before:
                self.cancel_review();self.status.set('The draft or destination changed. Review the category changes again.');return
            apply();self.cancel_review()
        self.review_apply.configure(command=commit)

    def cancel_review(self):
        self.review_apply.configure(command=lambda:None)
        self.review_frame.pack_forget();self.records_area.pack(fill='both',expand=True,pady=3)

    def member_open(self,index,reference):
        nodes=self.text.nodes(index,index+'+1c')
        if nodes and nodes[0].get('minute_section') and hasattr(self,'edit_minute_member'):return self.edit_minute_member(nodes[0]['minute_section'],reference)
        return self.open_reference(reference)

    def member_actions(self,index,reference):
        import tkinter as tk
        from copy import deepcopy
        node=self.text.nodes(index,index+'+1c')[0]
        if node.get('minute_section') and hasattr(self,'minute_member_actions'):return self.minute_member_actions(index,node,reference)
        menu=tk.Menu(self,tearoff=False);menu.add_command(label='Open Record',command=lambda:self.open_reference(reference))
        members=self.resolver.list_members(node);position=next((i for i,m in enumerate(members) if (m['kind'],m['id'])==(reference['kind'],reference['id'])),None)
        editable=not node.get('updating') or any((m['kind'],m['id'])==(reference['kind'],reference['id']) for m in node.get('static_members',[]))
        def modify(action):
            changed=deepcopy(node);field='static_members' if node.get('updating') else 'members';values=changed[field]
            i=next(i for i,m in enumerate(values) if (m['kind'],m['id'])==(reference['kind'],reference['id']))
            if action=='remove':values.pop(i)
            elif 0<=i+action<len(values):values.insert(i+action,values.pop(i))
            self.text.replace_object(index,[changed])
        menu.add_command(label='Move Up',state='normal' if editable and position else 'disabled',command=lambda:modify(-1))
        menu.add_command(label='Move Down',state='normal' if editable and position is not None and position<len(members)-1 else 'disabled',command=lambda:modify(1))
        menu.add_command(label='Remove from List',state='normal' if editable else 'disabled',command=lambda:modify('remove'))
        if node.get('updating'):
            def fixed():
                changed={**node,'members':deepcopy(members),'updating':False};changed.pop('static_members',None);changed.pop('additional_queries',None);self.text.replace_object(index,[changed])
            menu.add_command(label='Keep Membership Fixed',command=fixed)
        return menu

    def remove_clicked_member(self,index,reference):
        menu=self.member_actions(index,reference)
        for i in range((menu.index('end') or 0)+1):
            if menu.type(i)=='command' and menu.entrycget(i,'label').startswith('Remove'):
                if menu.entrycget(i,'state')!='disabled':menu.invoke(i)
                break
        menu.destroy()

    def member_menu(self,index,reference,event):
        menu=self.member_actions(index,reference)
        try:menu.tk_popup(event.x_root,event.y_root)
        finally:menu.grab_release()
        return 'break'
