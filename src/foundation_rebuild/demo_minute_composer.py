# SPDX-License-Identifier: MPL-2.0
"""Marked-development Minute body adapter over existing records and Composer."""
from contextlib import closing
from copy import deepcopy
import hashlib,json,os,re,uuid
import tkinter as tk
from tkinter import ttk
from composer_prototype import model as c
from composer_prototype.editor import ComposerWindow
from .runtime_paths import development_composer_enabled,safe_local_path


def document_path(registry,key):
    uuid.UUID(key)
    return safe_local_path(registry.path.parent/(registry.path.stem+'-files')/'compositions'/('minute-'+key+'.json'))


def token(row):
    if row.get('id'):return row['id']
    if not row.get('_draft_key'):row['_draft_key']='draft:'+uuid.uuid4().hex
    return row['_draft_key']


def starting(registry,trust,minute=None,participants=None,resolutions=None):
    from .minutes import minute_notes
    minute=minute or {};participants=participants if participants is not None else minute.get('participants',[]);resolutions=resolutions if resolutions is not None else minute.get('resolutions',[])
    nodes=[]
    for kind,title in [('attendee','Attendees')]:
        nodes += [c.text(title+'\n'),c.record_list([c.reference('participant',token(p),'Name and role') for p in participants if p['kind']==kind],presentation='Lines',display='Name and role')]
    nodes += [c.text('\n\nBusiness discussed\n'+minute_notes(minute)+'\n\nResolutions\n'),c.record_list([c.reference('resolution',token(r),'Number and text') for r in resolutions],presentation='Lines',display='Number and text')]
    if minute.get('id'):
        exhibits=registry.exhibits_for_record(trust,'minute',minute['id'])
        for resolution in resolutions:
            if resolution.get('id'):exhibits+=registry.exhibits_for_record(trust,'resolution',resolution['id'])
        seen=set();members=[]
        for row in exhibits:
            if row['id'] not in seen:seen.add(row['id']);members.append(c.reference('exhibit',row['id'],'Identifier and title'))
        if members:nodes += [c.text('\n\nSupporting Exhibits\n'),c.record_list(members,presentation='Lines',display='Identifier and title')]
    nodes += [c.text('\n\nSignatories\n'),c.record_list([c.reference('participant',token(p),'Signature') for p in participants if p['kind']=='signatory'],presentation='Lines',display='Signature')]
    sections=iter(('attendee','resolution','signatory'))
    for node in nodes:
        if node['type']=='list' and node['display'] in ('Name and role','Number and text','Signature'):node['minute_section']=next(sections)
    return {**c.document(trust,minute.get('subject',''),kind='Minute',nodes=nodes),'minute_id':minute.get('id')}


def load(registry,trust,key):
    minute=registry.get_minute(trust,key);path=document_path(registry,key)
    if not path.exists():
        with closing(registry.connect()) as db:
            expected=db.execute("SELECT 1 FROM minute_history WHERE minute_id=? AND action='Minute document updated'",(key,)).fetchone()
        if expected:raise ValueError('Minute document is missing. Restore its managed file from backup; records were preserved.')
        return None
    try:doc=c.read_draft(path)
    except (OSError,ValueError,TypeError,KeyError) as exc:raise ValueError('Minute document is damaged. Restore its managed file from backup; records were preserved.') from exc
    if doc.get('minute_id')!=key or doc['trust_id']!=trust or doc['kind']!='Minute':raise ValueError('Minute document context does not match its record.')
    return doc


def body_blocks(doc,resolver):
    text='';spans=[];semantic=[]
    for node in doc['nodes']:
        value,members,colors=resolver.rich_parts(node);spans.extend((a+len(text),b+len(text),color) for a,b,color in colors)
        for a,b,ref in members:
            kind='signature' if ref['kind']=='participant' and ref['display']=='Signature' else 'resolution' if ref['kind']=='resolution' and ref['display']=='Number and text' else 'list' if node['type']=='list' and node['presentation'] in ('Numbers','Bullets') else 'section'
            semantic.append((a+len(text),b+len(text),kind,ref['id']))
        if node['type']=='list' and node['presentation'] in ('Numbers','Bullets'):semantic.append((len(text),len(text)+len(value),'list',None))
        text+=value
    if not text:return []
    blocks=[];offset=0
    for line in text.split('\n'):
        meaning=next(((kind,key) for a,b,kind,key in semantic if a<=offset<b or offset<a<offset+len(line) and re.fullmatch(r'(?:• |\d+\. )',text[offset:a])),('section',None))
        block=dict(text=line,spans=[(max(a,offset)-offset,min(b,offset+len(line))-offset,color) for a,b,color in spans if a<offset+len(line) and b>offset],kind=meaning[0])
        if meaning[0]=='signature' and blocks and blocks[-1].get('_source')==meaning:
            previous=blocks[-1];base=len(previous['text'])+1;previous['text']+='\n'+line;previous['spans'].extend((a+base,b+base,color) for a,b,color in block['spans'])
        else:block['_source']=meaning;blocks.append(block)
        offset+=len(line)+1
    for block in blocks:block.pop('_source',None)
    return blocks


def publish(registry,db,trust,key,packet,after,compensation):
    """Called within save_minute's existing transaction; compensate on failure."""
    if not development_composer_enabled(registry):raise ValueError('Minute Composer requires marked source development data.')
    doc=c.validate(packet['doc'])
    if doc['trust_id']!=trust or doc['kind']!='Minute' or doc.get('minute_id') not in (None,key):raise ValueError('Minute document context changed.')
    mapping=reference_mapping(packet['participants'],packet['resolutions'],after)
    for node in doc['nodes']:
        for ref in [node] if node['type']=='reference' else node.get('members',[]):
            if ref['id'].startswith('draft:'):
                if ref['id'] not in mapping:raise ValueError('A printed reference points to a removed unsaved participant or Resolution. Remove that reference before saving.')
                ref['id']=mapping[ref['id']]
    for node in [*doc['nodes'],*doc.get('minute_sections',{}).values()]:
        if 'member_order' in node:node['member_order']=[mapping.get(value,value) for value in node['member_order']]
    doc['minute_id']=key
    path=document_path(registry,key);previous=path.read_bytes() if path.exists() else None
    payload=json.dumps(doc,ensure_ascii=False,indent=2).encode('utf-8')
    if previous==payload:return
    def write(data):
        path.parent.mkdir(parents=True,exist_ok=True);pending=path.with_name(path.name+'.'+uuid.uuid4().hex+'.pending')
        try:
            with pending.open('xb') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
            os.replace(pending,path)
        finally:pending.unlink(missing_ok=True)
    def restore():
        if previous is None:path.unlink(missing_ok=True)
        else:write(previous)
    compensation.callback(restore);write(payload)
    registry._minute_history(db,key,{'sha256':hashlib.sha256(previous).hexdigest()} if previous else None,{'sha256':hashlib.sha256(payload).hexdigest(),'document':path.relative_to(registry.path.parent).as_posix()},'Minute document updated')
    from .backend import now
    db.execute('UPDATE minutes SET modified_at=? WHERE id=?',(now(),key))


def reference_mapping(participants,resolutions,after):
    mapping={}
    for p in participants:
        saved=next((r for r in after['participants'] if (r['entity_id'],r['kind'],r.get('represented_id'))==(p['entity_id'],p['kind'],p.get('represented_id'))),None)
        if saved:mapping[token(p)]=saved['id']
    old={r['id'] for r in resolutions if r.get('id')}
    new=[r for r in after['resolutions'] if r['id'] not in old]
    mapping.update((token(p),r['id']) for p,r in zip((p for p in resolutions if not p.get('id')),new))
    return mapping


def rebase(value,mapping):
    if isinstance(value,str):return mapping.get(value,value)
    if isinstance(value,list):return [rebase(v,mapping) for v in value]
    if isinstance(value,tuple):return tuple(rebase(v,mapping) for v in value)
    if isinstance(value,dict):return {mapping.get(k,k):rebase(v,mapping) for k,v in value.items()}
    return value


class MinuteResolver(c.Resolver):
    def __init__(self,editor):super().__init__(editor.app.registry,editor.trust_id);self.editor=editor
    def context_date(self):return self.editor.vars['action_date'].get()
    def list_members(self,node):
        section=node.get('minute_section')
        if not section:return super().list_members(node)
        rows=self.editor.resolutions if section=='resolution' else [p for p in self.editor.participants if p['kind']==section]
        if section=='signatory' and node['display']=='Signature':
            from .minutes import signing_parties
            rows=signing_parties(self.editor.participants)
        members=[c.reference('resolution' if section=='resolution' else 'participant',token(p),'Number and text' if section=='resolution' else 'Signature' if section=='signatory' else 'Name and role') for p in rows]
        order=node.get('member_order',[])
        return sorted(members,key=lambda m:order.index(m['id']) if m['id'] in order else len(order)+members.index(m)) if order else members
    def context_rows(self):
        result=[]
        for p in self.editor.participants:
            node=c.reference('participant',token(p),'Name and role');label=self.resolve(node)
            result.append(dict(key=node['id'],category='Attendees' if p['kind']=='attendee' else 'Signatories',node=node,label=label,search=label,sort=label))
        for p in self.editor.resolutions:
            if p.get('id'):continue
            node=c.reference('resolution',token(p),'Text');label=self.resolve(node)
            result.append(dict(key=node['id'],category='Resolutions',node=node,label=label,search=label,sort=label))
        return result
    def resolve(self,node):
        if node['kind']=='participant':
            person=next((p for p in self.editor.participants if token(p)==node['id']),None)
            if person:
                person={**person,'name':self.registry.get(person['entity_id'])['name']}
                from .minutes import participant_description
                from .minute_export import signature_label
                if node['display']=='Signature':return '__________________________\n['+signature_label(person,self.registry.get(self.trust)['name'])+']'
                desc=participant_description(person)
                return person['name']+(' — '+desc if node['display']=='Name and role' and desc else '')
        if node['kind']=='resolution':
            row=next((p for p in self.editor.resolutions if token(p)==node['id']),None)
            if row and node['display'] in ('Text','Number and text'):
                number=self.editor.resolution_numbers()[self.editor.resolutions.index(row)]
                return (str(number)+'. ' if node['display']=='Number and text' else '')+ ('VOID — ' if row.get('is_void') or self.editor.is_void else '')+row['text']+('\nExplanation: '+row['void_reason'] if row.get('is_void') and row.get('void_reason','').strip() else '')
        if node['id'].startswith('draft:'):return '[Missing '+node['kind']+' reference: '+node['id']+']'
        return super().resolve(node)


class MinuteComposer(ComposerWindow,tk.Pack):
    def __init__(self,editor,parent,doc):
        self.editor=editor
        path=document_path(editor.app.registry,editor.minute_id) if editor.minute_id else editor.app.registry.path.parent/'generated-previews'/('minute-draft-'+uuid.uuid4().hex+'.json')
        path.parent.mkdir(parents=True,exist_ok=True)
        super().__init__(editor.app,doc,path,embedded_parent=parent)
        self.resolver=MinuteResolver(editor);self.text.resolver=self.resolver
        self.pack(fill='both',expand=True);self.text.refresh_references();self.refresh_library()
        ttk.Button(self.winfo_children()[0],text='Export Draft (DOCX)',command=editor.export_composition).pack(side='left',padx=3)
        ttk.Button(self.winfo_children()[0],text='Save & Export Minute (DOCX)',command=editor.export_saved).pack(side='left',padx=3)
        self.build_sections()
    def build_sections(self):
        self.section_choice=tk.StringVar(value='attendee');self.selected_member=None
        self.section_bindings=deepcopy(self.doc.get('minute_sections',{}));self.remember_sections(self.text.nodes())
        self.text.capture_context=lambda:deepcopy(dict(participants=self.editor.participants,resolutions=self.editor.resolutions,section_bindings=self.section_bindings))
        self.text.restore_context=self.restore_records;self.text.after_restore=self.restore_selection
        self.text.prepare_insert=self.prepare_sections;self.text.normalize_nodes=self.remember_sections
        self.editor.composer_structure_changed=False
        self.destination.set('Attendees');self.destination_changed()

    def remember_sections(self,nodes,before=()):
        for node in [*before,*nodes]:
            kind=node.get('minute_section')
            if kind:self.section_bindings[kind]={**deepcopy(node),'members':[]}
        return nodes

    def ensure_section(self,kind):
        node=self.section_node(kind)
        if node is not None:return node
        node=deepcopy(self.section_bindings.get(kind) or c.record_list([],presentation='Lines',display='Number and text' if kind=='resolution' else 'Signature' if kind=='signatory' else 'Name and role'))
        node['minute_section']=kind
        self.text.insert_nodes([node],replace_selection=False)
        return self.section_node(kind)


    def section_node(self,kind):
        return next((self.text.objects[name] for name in self.text.window_names() if self.text.objects[name].get('minute_section')==kind),None)

    def prepare_sections(self,nodes,replace_selection):
        present=[n.get('minute_section') for n in self.text.nodes() if n.get('minute_section')]
        if replace_selection and self.text.tag_ranges('sel'):
            for node in self.text.nodes('sel.first','sel.last'):
                if node.get('minute_section') in present:present.remove(node['minute_section'])
        for node in nodes:
            kind=node.get('minute_section')
            if kind and kind in present:self.status.set('This Minute list is already present.');return None
            if kind:present.append(kind)
        return nodes

    def restore_records(self,value):
        self.editor.participants=deepcopy(value['participants']);self.editor.resolutions=deepcopy(value['resolutions'])
        self.section_bindings=deepcopy(value.get('section_bindings',self.section_bindings))
        self.editor.refresh_people();self.editor.refresh_resolutions()

    def structured_change(self,callback):
        self.text.break_typing();before=self.text.state();callback();self.text.refresh_references();self.text.commit(before);self.refresh_library()

    def records_saved(self):
        """Keep document Undo across Save; never resurrect/delete persisted rows by Undo."""
        records=deepcopy(dict(participants=self.editor.participants,resolutions=self.editor.resolutions,section_bindings=self.section_bindings))
        bindings={kind:deepcopy(self.section_node(kind) or self.section_bindings.get(kind,{})) for kind in ('attendee','signatory','resolution')}
        def normalize(states):
            result=[];following=self.text.nodes()
            for state in reversed(states):
                nodes=deepcopy(state[0])
                for node in nodes:
                    if node.get('minute_section'):
                        node['members']=self.resolver.list_members(node)
                        for field in ('category_sources','independent_ids'):
                            if field in bindings[node['minute_section']]:node[field]=deepcopy(bindings[node['minute_section']][field])
                            else:node.pop(field,None)
                if nodes!=following:result.append((nodes,state[1],deepcopy(records)));following=nodes
            return list(reversed(result))
        self.text.history=normalize(self.text.history);self.text.future=normalize(self.text.future);self.history_buttons()

    def show_section(self):self.text.refresh_references()

    def selection_status(self,node):
        super().selection_status(node)
        if node.get('minute_section'):self.section_choice.set(node['minute_section'])

    def edit_minute_section(self,section):
        self.section_choice.set(section);self.destination.set({'attendee':'Attendees','signatory':'Signatories','resolution':'Resolutions'}[section]);self.destination_changed(restore=True)
        self.show_library.set(True);self.toggle_if_hidden()
        name=next((name for name in self.text.window_names() if self.text.objects[name].get('minute_section')==section),None)
        if name:self.text.see(self.text.index(name))
        return self.library

    def manage_participants(self,kind='attendee',entity_id=None):
        return self.edit_minute_section(kind)

    def suggest_capacity(self,key):
        from .minutes import participant_capacities,ROLE_LABELS
        from .ui import display
        return ', '.join(display(role,ROLE_LABELS) for role in participant_capacities(self.registry,self.trust_id,key,self.editor.vars['action_date'].get()))

    def participant_keys(self,nodes,kind):
        keys=[]
        for node in nodes:
            key=node['id']
            if node['kind']=='participant':
                row=next((p for p in self.editor.participants if token(p)==key),None);key=row['entity_id'] if row else None
            elif node['kind']!='identity':continue
            entity=self.registry.get(key) if key else None
            if entity and entity['kind'] in (('person','organization') if kind=='signatory' else ('person','organization','trust')) and key not in keys:keys.append(key)
        return keys

    def add_to_destination(self,nodes,query=None,label=None):
        kind={'Attendees':'attendee','Signatories':'signatory','Resolutions':'resolution'}.get(self.destination.get())
        if kind is None:return super().add_to_destination(nodes,query,label)
        if kind=='resolution':
            own={token(row) for row in self.editor.resolutions}
            if any(node['kind']=='resolution' and node['id'] in own for node in nodes):
                self.ensure_section(kind);self.status.set('This section uses the Minute’s existing Resolutions.');return True
            self.status.set('Use New Record → Resolution to create a Resolution for this Minute.');return False
        from datetime import date
        try:
            value=self.editor.vars['action_date'].get()
            if date.fromisoformat(value).isoformat()!=value:raise ValueError()
        except ValueError:self.status.set('Enter the Minute’s Date of Action before adding participants.');return False
        keys=self.participant_keys(nodes,kind)
        if not keys:self.status.set('Choose people or organizations as signatories; attendees may also be trusts.');return False
        self.ensure_section(kind)
        def apply():
            target=self.section_node(kind);existing={p['entity_id'] for p in self.editor.participants if p['kind']==kind};added=[]
            for key in keys:
                if key not in existing:
                    self.editor.participants.append(dict(entity_id=key,kind=kind,name=self.registry.get(key)['name'],capacity=self.suggest_capacity(key)));added.append(key)
            if query:
                sources=target.setdefault('category_sources',[]);source=next((s for s in sources if s['query']==query),None)
                if source is None:source=dict(query=deepcopy(query),label=label,member_ids=[],owned_ids=[],capacities={});sources.append(source)
                source['member_ids']=list(dict.fromkeys([*source['member_ids'],*keys]));source['owned_ids']=list(dict.fromkeys([*source['owned_ids'],*added]))
                for key in keys:
                    row=next(p for p in self.editor.participants if p['kind']==kind and p['entity_id']==key);source['capacities'].setdefault(key,row['capacity'])
            else:target['independent_ids']=list(dict.fromkeys([*target.get('independent_ids',[]),*keys]))
            self.editor.refresh_people()
        self.structured_change(apply);self.status.set('Participants staged for this Minute.');return True

    def edit_minute_member(self,kind,reference):
        rows=self.editor.resolutions if kind=='resolution' else self.editor.participants
        index=next((i for i,row in enumerate(rows) if token(row)==reference['id']),None)
        if index is None:return
        if kind=='resolution':return self.editor.open_resolutions(index)
        row=rows[index];relationships=self.registry.relationships(trust_id=self.trust_id,target_id=row['entity_id'])
        applicable=[r for r in relationships if self.registry._current_relationship(r,self.registry.get(row['entity_id']),self.editor.vars['action_date'].get())]
        child=super().open_reference({**c.reference('identity',row['entity_id']),'relationship_ids':[r['id'] for r in applicable or relationships]})
        if child and hasattr(child,'role_items'):
            candidates=[i for i,r in enumerate(child.role_items) if r.get('trust_id')==self.trust_id]
            if candidates:
                i=next((i for i in candidates if child.role_items[i]['id'] in [r['id'] for r in applicable]),candidates[0]);child.role_tree.selection_set(str(i));child.load_role(i);child.canvas.yview_moveto(0)
        return child

    def edit_participant(self,reference):
        row=next((p for p in self.editor.participants if token(p)==reference['id']),None)
        if row:return self.edit_minute_member(row['kind'],reference)

    def review_participant(self,reference):
        from datetime import date
        value=self.editor.vars['action_date'].get()
        try:
            if date.fromisoformat(value).isoformat()!=value:raise ValueError()
        except ValueError:self.status.set('Enter the Minute’s Date of Action before reviewing relationships.');return
        from .minutes import relationship_title,relationship_text
        row=next((p for p in self.editor.participants if token(p)==reference['id']),None)
        if row is None:return
        old,_,description=relationship_title(row);new=self.suggest_capacity(row['entity_id'])
        self.show_library.set(True);self.toggle_if_hidden()
        def apply():
            self.structured_change(lambda:row.update(capacity=relationship_text(new,description)))
        self.review_changes([self.registry.get(row['entity_id'])['name'], 'Recorded: '+old,'From Registry on '+self.editor.vars['action_date'].get()+': '+(new or '(none)'), 'Description and signing representation remain unchanged.'],apply)

    def resolution_new(self):
        child=getattr(self.editor,'resolutions_window',None)
        if child is not None and child.winfo_exists() and child.record_key:
            i=child.row_index(self.editor.resolutions)
            if i is not None and not self.editor.resolutions[i].get('id'):
                from .ui import focus_window
                return focus_window(child)
        return self.editor.open_resolutions(add=True)

    def section_draft(self):return None  # Child editor drafts use the existing recovery journal.

    def restore_section_draft(self,value):
        # Preserve unfinished drafts from the previous inline interface.
        if value is None:return
        if 'participant' in value:
            part=value['participant'];index=next((i for i,row in enumerate(self.editor.participants) if token(row)==part['key']),None)
            from .minutes_ui import ParticipantEditor
            child=self.editor.minute_child(ParticipantEditor,index) if index is not None else None
            if child is None:raise ValueError('Participant draft no longer has its source record.')
            child.registered.set(part['capacity']);child.vars['extra_description'].set(part['description'])
            child.represented.set(part['represented']);child.vars['represented_capacity'].set(part['represented_capacity'])
        else:
            key=value.get('key');index=value.get('index');row=next((r for r in self.editor.resolutions if token(r)==key),None)
            if key is None and index is not None and 0<=index<len(self.editor.resolutions):row=self.editor.resolutions[index];key=token(row)
            if row is None and (key is not None or index is not None):raise ValueError('Resolution draft no longer has its source record.')
            child=self.edit_minute_member('resolution',c.reference('resolution',key)) if row else self.resolution_new()
            child.texts['text'].delete('1.0','end');child.texts['text'].insert('1.0',value['text'])

    def minute_member_actions(self,index,node,reference):
        menu=tk.Menu(self,tearoff=False);kind=node['minute_section'];self.selected_member=deepcopy(reference);self.section_choice.set(kind)
        menu.add_command(label='Open Resolution Editor' if kind=='resolution' else 'Edit Entity / Relationships…',command=lambda:self.edit_minute_member(kind,reference))
        if kind!='resolution':
            row=next(p for p in self.editor.participants if token(p)==reference['id'])

            menu.add_command(label='Review Relationships from Registry…',command=lambda:self.review_participant(reference))
            if kind=='signatory' and self.registry.get(row['entity_id'])['kind']=='person':
                if row.get('represented_id'):menu.add_command(label='Also sign independently',state='disabled' if any(p['kind']=='signatory' and p['entity_id']==row['entity_id'] and not p.get('represented_id') for p in self.editor.participants) else 'normal',command=lambda:self.add_independent_signer(reference))

        members=self.resolver.list_members(node);position=next(i for i,m in enumerate(members) if m['id']==reference['id'])
        for direction,caption in ((-1,'Move Up'),(1,'Move Down')):menu.add_command(label=caption,state='normal' if 0<=position+direction<len(members) else 'disabled',command=lambda d=direction:self.move_minute_member(kind,reference,d))
        menu.add_separator()
        row=next(r for r in (self.editor.resolutions if kind=='resolution' else self.editor.participants) if token(r)==reference['id'])
        label=('Restore Resolution' if row.get('is_void') else 'Remove from List (VOID Resolution)…') if kind=='resolution' and row.get('id') else 'Remove from Attendees' if kind=='attendee' else 'Remove from Signatories' if kind=='signatory' else 'Remove from List'
        menu.add_command(label=label,command=lambda:self.remove_minute_member(kind,reference));return menu

    def move_minute_member(self,kind,reference,direction):
        if kind=='resolution':
            node=self.section_node(kind);order=[m['id'] for m in self.resolver.list_members(node)];i=order.index(reference['id']);target=i+direction
            if 0<=target<len(order):
                order.insert(target,order.pop(i));self.structured_change(lambda:node.update(member_order=order))
        else:
            slots=[i for i,p in enumerate(self.editor.participants) if p['kind']==kind];i=next(i for i,slot in enumerate(slots) if token(self.editor.participants[slot])==reference['id']);target=i+direction
            if 0<=target<len(slots):
                def apply():
                    a,b=slots[i],slots[target];self.editor.participants[a],self.editor.participants[b]=self.editor.participants[b],self.editor.participants[a];self.editor.refresh_people()
                self.structured_change(apply)

    def remove_minute_member(self,kind,reference):
        row=next((r for r in (self.editor.resolutions if kind=='resolution' else self.editor.participants) if token(r)==reference['id']),None)
        if row is None:return
        if kind=='resolution' and row.get('id'):
            return self.structured_change(lambda:self.editor.void_resolution(self.editor.resolutions.index(row)))
        def apply():
            if kind=='resolution':self.editor.resolutions.remove(row);self.editor.refresh_resolutions()
            else:self.editor.participants.remove(row);self.editor.refresh_people()
        self.structured_change(apply)

    def set_representation(self,reference,organization):
        row=next((p for p in self.editor.participants if token(p)==reference['id']),None)
        if not row or row['kind']!='signatory' or self.registry.get(row['entity_id'])['kind']!='person':return
        if row.get('represented_id')==organization:return
        if any(p is not row and p['kind']=='signatory' and p['entity_id']==row['entity_id'] and p.get('represented_id')==organization for p in self.editor.participants):
            self.status.set('This person already signs in that capacity.');return
        org=self.registry.get(organization) if organization else None
        if organization and (not org or org['kind']!='organization'):return
        self.structured_change(lambda:row.update(represented_id=organization,represented_name=org['name'] if org else '',represented_capacity=''))

    def add_independent_signer(self,reference):
        row=next((p for p in self.editor.participants if token(p)==reference['id']),None)
        if not row or any(p['kind']=='signatory' and p['entity_id']==row['entity_id'] and not p.get('represented_id') for p in self.editor.participants):return
        def apply():
            new={k:v for k,v in row.items() if k not in ('id','_draft_key','created_at','represented_id','represented_name','represented_capacity')}
            self.editor.participants.append(new)
        self.structured_change(apply)

    def refresh_minute_categories(self):
        kind={'Attendees':'attendee','Signatories':'signatory'}.get(self.destination.get())
        if not kind:return
        node=self.section_node(kind);sources=deepcopy(node.get('category_sources',[]))
        if not sources:return
        rows=[p for p in self.editor.participants if p['kind']==kind]
        current={p['entity_id']:p for p in rows};desired=set();owned=set();lines=[];capacities={};new_sources=[]
        for source in sources:
            keys=self.participant_keys(self.category_resolver().members(source['query']),kind)
            desired.update(keys);owned.update(source['owned_ids']);source['member_ids']=keys;new_sources.append(source)
            for key in keys:capacities[key]=self.suggest_capacity(key)
        independent=set(node.get('independent_ids',[]))|set(current)-owned
        independent.update(key for key in current if sum(p['entity_id']==key for p in rows)>1 or any(p['entity_id']==key and p.get('represented_id') for p in rows))
        removes=((owned-set(desired))-independent)&set(current);adds=set(desired)-set(current);updates={}
        for key in list(removes):
            previous=[s['capacities'][key] for s in sources if key in s['capacities']]
            if previous and any(p['capacity'] not in previous for p in rows if p['entity_id']==key):removes.remove(key);lines.append('Keep manually edited entry outside category: '+self.registry.get(key)['name'])
        for key in (desired&set(current))-independent:
            previous=[s['capacities'][key] for s in sources if key in s['capacities']]
            if previous and current[key]['capacity'] in previous and current[key]['capacity']!=capacities[key]:updates[key]=capacities[key]
            elif current[key]['capacity']!=capacities[key]:lines.append('Keep manually edited capacity: '+self.registry.get(key)['name'])
        for action,keys in [('Add',adds),('Remove category entry',removes),('Update capacity',updates)]:
            for key in sorted(keys,key=lambda k:self.registry.get(k)['name']):lines.append(action+': '+self.registry.get(key)['name']+(' → '+capacities[key] if key in updates or key in adds else ''))
        if not lines:lines=['No membership or capacity changes.']
        def apply():
            def change():
                self.editor.participants=[p for p in self.editor.participants if not(p['kind']==kind and p['entity_id'] in removes)]
                for key,value in updates.items():current[key]['capacity']=value
                for key in sorted(adds,key=lambda k:self.registry.get(k)['name']):self.editor.participants.append(dict(entity_id=key,kind=kind,name=self.registry.get(key)['name'],capacity=capacities[key]))
                for source in new_sources:
                    source['owned_ids']=[key for key in source['member_ids'] if key in owned or key in adds]
                    for key in source['member_ids']:
                        if key in adds or key in updates:source['capacities'][key]=capacities[key]
                node['category_sources']=new_sources;self.editor.refresh_people()
            self.structured_change(change)
        self.review_changes(lines,apply)

    def changed(self):
        if not getattr(self,'_closing',False):self.editor.status.set('Changes staged. Save Minute to keep them.');self.editor.status_label.configure(foreground='#996300')
        if not getattr(self,'_closing',False) and getattr(self,'pending',None) is None:self.pending=self.after_idle(self.checkpoint)
    def checkpoint(self):
        self.pending=None
        if hasattr(self.app,'session') and not self.app.session.closed:
            from .editor_recovery import journal
            journal(self.app)
    def save(self):return self.editor.save()
    def current(self):
        nodes=deepcopy(self.text.nodes());self.remember_sections(nodes)
        for node in nodes:
            if node.get('minute_section'):node['members']=self.resolver.list_members(node)
        document={**self.doc,'title':self.editor.vars['subject'].get(),'nodes':nodes}
        visible={n.get('minute_section') for n in nodes};missing={kind:deepcopy(value) for kind,value in self.section_bindings.items() if kind not in visible}
        if missing:document['minute_sections']=missing
        else:document.pop('minute_sections',None)
        return c.validate(document)

    def preview_document(self):
        doc=self.current();values=self.editor.values();number=self.editor.number_label.get()
        heading=self.registry.get(self.trust_id)['name']+'\n'+number+'\n'
        if self.editor.is_void:heading+='VOID — This numbered Minute is retired.\n'
        heading+='\n'.join(label+': '+values.get(key,'') for key,label in [('action_date','Date of Action'),('time','Time'),('location','Location'),('subject','Subject')] if values.get(key,''))
        return {**doc,'nodes':[c.text(heading+'\n\n'),*doc['nodes']]}

    def printable_document(self):
        doc=self.preview_document()
        return {**doc,'title':doc['title']+' — uncommitted draft','nodes':[c.text('DRAFT — Uncommitted document version\n\n'),*doc['nodes']]}
    def new_record(self,kind):
        if kind=='resolution':return self.resolution_new()
        if kind in ('attendee','signatory'):return self.edit_minute_section(kind)
        return super().new_record(kind)

    def edit_source(self,node):
        for kind,rows in [('participant',self.editor.participants),('resolution',self.editor.resolutions)]:
            if node['kind']==kind:
                row=next((r for r in rows if token(r)==node['id']),None)
                if row:return self.edit_minute_member(row['kind'] if kind=='participant' else 'resolution',node)
        return super().edit_source(node)

    def open_reference(self,node):
        if node['kind'] in ('participant','resolution') and any(token(row)==node['id'] for row in (self.editor.participants if node['kind']=='participant' else self.editor.resolutions)):
            return self.edit_source(node)
        return super().open_reference(node)
