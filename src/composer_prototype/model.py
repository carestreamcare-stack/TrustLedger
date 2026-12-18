# SPDX-License-Identifier: MPL-2.0
"""Shared portable composition model, independent of the SQLite schema."""
from contextlib import closing
from copy import deepcopy
from datetime import date
import html
import json
import os
from pathlib import Path
import re
import uuid

BUILD_ID='EDITOR-CONSOLIDATED-DEV-20261126-R1'
KINDS=('identity','relationship','minute','resolution','exhibit','schedule','participant')
UPDATING_KINDS=('Schedule','Certificate','Indenture','Declaration','Certificate / Indenture')
DOCUMENT_KINDS=UPDATING_KINDS+('Minute','Resolution')
PRESENTATIONS=('Inline','Bullets','Numbers','Lines')
DISPLAYS={'identity':('Name','Name and role','Description'),
          'relationship':('Name and role','Name'),
          'exhibit':('Identifier','Identifier and title'),
          'minute':('Identifier','Identifier and title'),
          'resolution':('Identifier','Identifier and title','Text','Number and text'),
          'schedule':('Identifier','Identifier and title'),
          'participant':('Name','Name and role','Signature')}


def text(value):return dict(type='text',text=value)


def reference(kind,key,display=None):
    return dict(type='reference',kind=kind,id=key,display=display or DISPLAYS[kind][0])


def record_list(members,query=None,updating=False,presentation='Inline',display='Name'):
    return dict(type='list',members=deepcopy(members),query=deepcopy(query),updating=updating,presentation=presentation,display=display)


def document(trust,title='',kind='Schedule',nodes=()):
    return validate(dict(format='trustledger-composer',version=1,trust_id=trust,title=title,kind=kind,nodes=list(nodes)))


def validate(doc):
    doc=deepcopy(doc)
    if doc.get('format')!='trustledger-composer' or doc.get('version')!=1:raise ValueError('Unsupported Composer draft format.')
    if doc.get('kind') not in DOCUMENT_KINDS:raise ValueError('Choose a supported document type.')
    if not isinstance(doc.get('trust_id'),str) or not isinstance(doc.get('title'),str) or not isinstance(doc.get('nodes'),list):raise ValueError('Invalid draft structure.')
    if 'minute_sections' in doc:
        bindings=doc['minute_sections']
        if doc['kind']!='Minute' or not isinstance(bindings,dict) or set(bindings)-{'attendee','signatory','resolution'}:raise ValueError('Invalid Minute binding settings.')
        for kind,node in bindings.items():
            if not isinstance(node,dict) or node.get('minute_section')!=kind:raise ValueError('Invalid Minute binding settings.')
            validate(dict(format='trustledger-composer',version=1,kind='Minute',trust_id=doc['trust_id'],title='',nodes=[node]))
    def ref(node):
        if node.get('kind') not in KINDS or not isinstance(node.get('id'),str) or not node['id']:raise ValueError('Invalid permanent record reference.')
        if node.get('display') not in DISPLAYS[node['kind']]:raise ValueError('Unsupported reference presentation.')
        if 'relationship_ids' in node and (node['kind']!='identity' or not isinstance(node['relationship_ids'],list) or any(not isinstance(key,str) or not key for key in node['relationship_ids'])):raise ValueError('Invalid appointment references.')
        if 'capacity_snapshot' in node and (node['kind']!='identity' or not isinstance(node['capacity_snapshot'],str)):raise ValueError('Invalid recorded capacity.')
        if 'description_snapshot' in node and (node['kind']!='identity' or not isinstance(node['description_snapshot'],str)):raise ValueError('Invalid recorded description.')
    for node in doc['nodes']:
        if node.get('type')=='text':
            if not isinstance(node.get('text'),str):raise ValueError('Invalid document text.')
        elif node.get('type')=='reference':ref(node)
        elif node.get('type')=='list':
            if 'source_label' in node and not isinstance(node['source_label'],str):raise ValueError('Invalid list source label.')
            if node.get('minute_section') is not None and (doc['kind']!='Minute' or node['minute_section'] not in ('attendee','signatory','resolution')):raise ValueError('Invalid Minute section binding.')
            if not isinstance(node.get('members'),list) or type(node.get('updating')) is not bool or node.get('presentation') not in PRESENTATIONS:raise ValueError('Invalid list.')
            for member in node['members']:ref(member)
            query=node.get('query')
            if query is not None and (not isinstance(query,dict) or query.get('group_type') not in ('role','asset_relationship','asset_category','record_type') or not isinstance(query.get('classification'),str)):raise ValueError('Unsupported classification query.')
            if not isinstance(node.get('static_members',[]),list) or not isinstance(node.get('additional_queries',[]),list):raise ValueError('Invalid category members.')
            for member in node.get('static_members',[]):ref(member)
            for extra in node.get('additional_queries',[]):
                if not isinstance(extra,dict) or extra.get('group_type') not in ('role','asset_relationship','asset_category','record_type') or not isinstance(extra.get('classification'),str):raise ValueError('Unsupported classification query.')
            if node.get('additional_queries') and not node['updating']:raise ValueError('Additional live categories require a linked list.')
            if 'category_sources' in node:
                if doc['kind']!='Minute' or not isinstance(node['category_sources'],list):raise ValueError('Invalid Minute category source.')
                for source in node['category_sources']:
                    if not isinstance(source,dict) or not isinstance(source.get('query'),dict) or source['query'].get('group_type') not in ('role','asset_relationship','asset_category','record_type') or not isinstance(source['query'].get('classification'),str):raise ValueError('Invalid Minute category query.')
                    if not isinstance(source.get('descriptions',{}),dict) or any(not isinstance(key,str) or not isinstance(value,str) for key,value in source.get('descriptions',{}).items()):raise ValueError('Invalid recorded descriptions.')
                    if any(not isinstance(source.get(field),list) or any(not isinstance(key,str) for key in source[field]) for field in ('member_ids','owned_ids')) or not isinstance(source.get('capacities'),dict) or any(not isinstance(key,str) or not isinstance(value,str) for key,value in source['capacities'].items()):raise ValueError('Invalid Minute category membership.')
            if not isinstance(node.get('member_order',[]),list) or any(not isinstance(key,str) for key in node.get('member_order',[])):raise ValueError('Invalid list presentation order.')
            if node['updating'] and (not query or doc['kind'] not in UPDATING_KINDS):raise ValueError('This document type requires fixed membership.')
            if node.get('display') not in ('Name','Name and role','Description','Identifier','Identifier and title','Text','Number and text','Signature'):raise ValueError('Unsupported list display.')
        else:raise ValueError('Unsupported composition object.')
    return doc


def write_draft(path,doc):
    """Validate before publication; failed writes never replace a valid draft."""
    payload=json.dumps(validate(doc),ensure_ascii=False,indent=2)
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    pending=path.with_name(path.name+'.'+uuid.uuid4().hex+'.pending')
    try:
        with pending.open('x',encoding='utf-8',newline='\n') as stream:
            stream.write(payload);stream.flush();os.fsync(stream.fileno())
        os.replace(pending,path)
    finally:pending.unlink(missing_ok=True)


def read_draft(path):return validate(json.loads(Path(path).read_text(encoding='utf-8')))


class Resolver:
    """Field values and classification membership are independent read operations."""
    def __init__(self,registry,trust):self.registry=registry;self.trust=trust

    def context_date(self):return date.today().isoformat()

    def members(self,query):
        from foundation_rebuild.trustee_roles import serving_trustee
        if query['group_type']=='record_type':
            from .library import rows,CATEGORIES
            if query['classification'] not in CATEGORIES:raise ValueError('Unsupported record category.')
            result=[]
            for row in rows(self,category=query['classification'],scope=query.get('scope','Trust-related records')):
                node=row['node']
                if node['kind']=='identity':
                    entity=self.registry.get(node['id'])
                    if not entity['active']:continue
                    if node['id']!=self.trust and query.get('scope')!='All existing records':
                        current=[key for key in node.get('relationship_ids',[]) if self.registry._current_relationship(self.registry.get(key),entity,self.context_date())]
                        if not current:continue
                        node={**node,'relationship_ids':current}
                result.append(node)
            return result
        relations=self.registry.relationships(trust_id=self.trust,rel_type='role' if query['group_type']=='role' else 'asset_relationship')
        if query['group_type']=='role' and query['classification'].casefold()=='trustee':
            relations=[r for r in relations if serving_trustee(r,self.registry.get(r['target_id']),self.context_date())]
        else:
            relations=[r for r in relations if self.registry._current_relationship(r,self.registry.get(r['target_id']),self.context_date()) and (not query['classification'] or (self.registry.get(r['target_id']).get('category','') if query['group_type']=='asset_category' else r['label']).casefold()==query['classification'].casefold())]
        grouped={}
        for row in relations:grouped.setdefault(row['target_id'],[]).append(row['id'])
        return [{**reference('identity',key),'relationship_ids':grouped[key]} for key in sorted(grouped,key=lambda key:(self.registry.get(key)['name'].casefold(),key))]

    def resolve(self,node):
        kind=node['kind'];key=node['id'];display=node['display']
        table={'identity':'identities','relationship':'relationships','minute':'minutes','resolution':'minute_resolutions','exhibit':'exhibits','schedule':'schedules','participant':'minute_participants'}[kind]
        with closing(self.registry.connect()) as db:
            raw=db.execute('SELECT * FROM '+table+' WHERE id=?',(key,)).fetchone()
            if not raw:return '[Missing '+kind+' reference: '+key+']'
            row=dict(raw)
            if kind=='participant':
                scope=db.execute('SELECT trust_id FROM minutes WHERE id=?',(row['minute_id'],)).fetchone()
                if not scope or scope[0]!=self.trust:return '[Unavailable participant reference: '+key+']'
                parent=self.registry.get_minute(self.trust,row['minute_id'])
                person=next(p for p in parent['participants'] if p['id']==key)
                if display=='Signature':
                    from foundation_rebuild.minute_export import signature_label
                    return '__________________________\n['+signature_label(person,self.registry.get(self.trust)['name'])+']'
                from foundation_rebuild.minutes import participant_description
                return person['name']+(' — '+participant_description(person) if display=='Name and role' and participant_description(person) else '')
            if kind not in ('identity',) and row['trust_id']!=self.trust:return '[Unavailable '+kind+' reference: '+key+']'
            # An ended relationship remains a real fixed reference. Never recalculate its membership.
            if kind=='identity':
                if display=='Name and role' and 'capacity_snapshot' in node:return row['name']+(' — '+node['capacity_snapshot'] if node['capacity_snapshot'] else '')
                if display=='Description':return node.get('description_snapshot',self.registry.get(key).get('description') or row['name'])
                if display=='Name and role':
                    if 'relationship_ids' in node:
                        roles=[]
                        for relationship_id in node['relationship_ids']:
                            rel=self.registry.get(relationship_id)
                            roles.append(rel['label'] if rel and rel.get('target_id')==key and rel.get('trust_id')==self.trust else '[Missing relationship reference: '+relationship_id+']')
                    else:roles=[r['label'] for r in self.registry.relationships(trust_id=self.trust,target_id=key,rel_type='role') if self.registry._current_relationship(r,row,date.today().isoformat())]
                    return row['name']+(' — '+', '.join(dict.fromkeys(roles)) if roles else '')
                return row['name']
            if kind=='relationship':
                identity=self.registry.get(row['target_id'])
                if not identity:return '[Missing relationship target: '+key+']'
                return identity['name']+(' — '+row['label'] if display=='Name and role' else '')
            if kind=='schedule':
                row=self.registry.schedule(key)
                if not row['identifier']:return '[Unavailable schedule reference: '+key+']'
                return 'Schedule '+row['identifier']+(' — '+row['title'] if display!='Identifier' and row['title'] else '')
            if kind=='resolution' and display in ('Text','Number and text'):
                parent=db.execute('SELECT is_void FROM minutes WHERE id=?',(row['minute_id'],)).fetchone()
                return (str(row['local_number'])+'. ' if display=='Number and text' else '')+('VOID — ' if row['is_void'] or parent and parent[0] else '')+row['text']+('\nExplanation: '+row['void_reason'] if row['is_void'] and row['void_reason'].strip() else '')
            label=self.registry._schedule_target(db,kind,key,self.trust)
            if display=='Identifier':return label.split(' — ',1)[0]
            if kind=='exhibit':return 'Exhibit '+self.registry._exhibit(db,self.trust,key)['number']+(' — '+row['description'] if row['description'] else '')
            return label

    def render_node(self,node):
        return self.parts(node)[0]

    def parts(self,node):
        """Resolved text and semantic member spans; one shared layout projection."""
        if node['type']=='text':return node['text'],[]
        if node['type']=='reference':
            label=self.resolve(node);return label,[(0,len(label),node)]
        members=self.list_members(node)
        if node['display']=='Signature' and all(m['kind']=='participant' for m in members):
            with closing(self.registry.connect()) as db:
                rows=[dict(row) for m in members if (row:=db.execute('SELECT * FROM minute_participants WHERE id=?',(m['id'],)).fetchone())]
            represented={row['represented_id'] for row in rows if row.get('represented_id')}
            omitted={row['id'] for row in rows if row['entity_id'] in represented}
            members=[m for m in members if m['id'] not in omitted]
        value='\n' if members and node.get('leading_break') else '';spans=[];mode=node['presentation']
        for i,member in enumerate(members,1):
            display=node['display']
            if member['kind'] in ('identity','participant'):display=display if display in DISPLAYS[member['kind']] else 'Name'
            elif member['kind']=='relationship':display='Name and role' if display in ('Name and role','Identifier and title') else 'Name'
            else:display=display if member['kind']=='resolution' and display in ('Text','Number and text') else 'Identifier' if display in ('Name','Identifier') else 'Identifier and title'
            member={**member,'display':display}
            if i>1:value+=', ' if mode=='Inline' else '\n'
            value+='• ' if mode=='Bullets' else str(i)+'. ' if mode=='Numbers' else ''
            start=len(value);value+=self.resolve(member);spans.append((start,len(value),member))
        return value,spans

    def display_choices(self,node):
        candidates=DISPLAYS[node['kind']] if node['type']=='reference' else (DISPLAYS[node['members'][0]['kind']] if node['members'] and len({m['kind'] for m in node['members']})==1 else ('Name','Name and role','Description'))
        if node.get('minute_section'):candidates=DISPLAYS['resolution' if node['minute_section']=='resolution' else 'participant']
        if node['type']=='list' and not self.list_members(node):return tuple(candidates)
        choices=[];seen=set()
        for choice in candidates:
            candidate={**node,'display':choice}
            value=self.render_node(candidate)
            if value not in seen:choices.append(choice);seen.add(value)
        return tuple(choices)

    def list_members(self,node):
        if not node['updating']:return node['members']
        values=[*self.members(node['query'])]
        for query in node.get('additional_queries',[]):values.extend(self.members(query))
        values.extend(node.get('static_members',[]))
        result={}
        for member in values:
            key=(member['kind'],member['id'])
            if key not in result:result[key]=deepcopy(member)
            elif 'relationship_ids' in member:result[key]['relationship_ids']=list(dict.fromkeys([*result[key].get('relationship_ids',[]),*member['relationship_ids']]))
        return list(result.values())

    def list_label(self,node):
        section=node.get('minute_section')
        if section:return {'attendee':'Attendees','signatory':'Signatories','resolution':'Resolutions'}[section]+' — This Minute'
        query=node.get('query')
        if query:
            name=node.get('source_label') or ({'trustee':'Current Trustees','beneficiary':'Current Beneficiaries'}.get(query['classification'].casefold(),'Current '+query['classification'].title()) if query['classification'] else 'Trust Assets')
            return name+' — '+self.registry.get(self.trust)['name']
        kinds={m['kind'] for m in node['members']}
        if kinds=={'participant'}:name='Participants'
        elif kinds=={'identity'}:
            types={self.registry.get(m['id'])['kind'] for m in node['members'] if self.registry.get(m['id'])}
            name='Assets' if types=={'asset'} else 'Entities'
        elif len(kinds)==1:name={'resolution':'Resolutions','exhibit':'Exhibits','schedule':'Schedules','minute':'Minutes'}.get(next(iter(kinds)),'Records')
        else:name='Signatories' if not kinds and node['display']=='Signature' else 'Resolutions' if not kinds and node['display'] in ('Text','Number and text') else 'Records'
        return 'Selected '+name+' — Fixed List'

    def editor_label(self,node):
        value=self.render_node(node)
        if value or node['type']!='list':return value
        label=self.list_label(node)
        return label+'\nNo '+label.split(' — ')[0].removeprefix('Selected ').lower()+' added. Use the Record Library to add records.'

    def colors(self,label,reference):
        from foundation_rebuild.document_colors import reference_spans
        from foundation_rebuild.completeness import RED
        if label.startswith(('[Missing ','[Unavailable ')):return [(0,len(label),RED)]
        key=reference['id']
        if reference['kind']=='participant':
            with closing(self.registry.connect()) as db:
                person=db.execute('SELECT entity_id FROM minute_participants WHERE id=?',(key,)).fetchone()
                if person:key=person[0]
            if reference['display']=='Signature' and person:
                name=self.registry.get(key)['name'];prefix='__________________________\n['
                if label.startswith(prefix+name):return [(a+len(prefix),b+len(prefix),color) for a,b,color in reference_spans(self.registry,dict(target_id=key,label=name))]
        return reference_spans(self.registry,dict(target_id=key,label=label))

    def rich_parts(self,node):
        value,members=self.parts(node);colors=[]
        for start,end,ref in members:colors.extend((start+a,start+b,color) for a,b,color in self.colors(value[start:end],ref))
        return value,members,colors

    def render(self,doc):return ''.join(self.render_node(node) for node in validate(doc)['nodes'])

    def library(self,search=''):
        result=[reference('identity',r['id']) for r in self.registry.directory()]
        with closing(self.registry.connect()) as db:
            for kind,table in (('relationship','relationships'),('minute','minutes'),('resolution','minute_resolutions'),('exhibit','exhibits'),('schedule','schedules')):
                result.extend(reference(kind,r[0],'Name and role' if kind=='relationship' else 'Identifier and title') for r in db.execute('SELECT id FROM '+table+' WHERE trust_id=? ORDER BY id',(self.trust,)))
        with closing(self.registry.connect()) as db:
            result.extend(reference('participant',r[0]) for r in db.execute('SELECT p.id FROM minute_participants p JOIN minutes m ON m.id=p.minute_id WHERE m.trust_id=?',(self.trust,)))
        return [node for node in result if search.casefold() in (self.resolve(node)+' '+node['kind']).casefold()]


def updating_membership(node,enabled,resolver,kind):
    node=deepcopy(node)
    if enabled and kind not in UPDATING_KINDS:raise ValueError('Minute and demonstration lists have fixed membership.')
    if not node.get('query'):raise ValueError('This list has no classification query.')
    if not enabled and node['updating']:
        node['members']=resolver.list_members(node);node.pop('static_members',None);node.pop('additional_queries',None)
    node['updating']=enabled
    return node


def export_html(path,doc,resolver):
    """One escaped, offline printable document; no reference chrome or metadata."""
    body=''
    for node in validate(doc)['nodes']:
        value,members,colors=resolver.rich_parts(node);at=0
        for start,end,color in sorted(colors):
            body+=html.escape(value[at:start])+'<span style="color:'+color+'">'+html.escape(value[start:end])+'</span>';at=end
        body+=html.escape(value[at:])
    Path(path).write_text('<!doctype html><html><head><meta charset="utf-8"><title>'+html.escape(doc['title'])+'</title><style>body{max-width:48rem;margin:3rem auto;font:12pt Georgia,serif;line-height:1.5;padding:0 1rem}article{white-space:pre-wrap;overflow-wrap:anywhere}@media print{body{margin:0;max-width:none;padding:0}@page{margin:1in}}</style></head><body><h1>'+html.escape(doc['title'])+'</h1><article>'+body+'</article></body></html>',encoding='utf-8')


def normalize_date(value):
    """Prototype boundary only; existing required/optional field semantics stay intact."""
    value=value.strip()
    if not value:return ''
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}',value):return date.fromisoformat(value).isoformat()
    match=re.fullmatch(r'(\d{1,2})/(\d{1,2})/(\d{4})',value)
    if match:
        month,day,year=map(int,match.groups())
        if month<=12 and day<=12 and month!=day:raise ValueError('Ambiguous date; use a month name or an ISO date.')
        if month>12 and day<=12:month,day=day,month
        return date(year,month,day).isoformat()
    months={name:i for i,name in enumerate(('january','february','march','april','may','june','july','august','september','october','november','december'),1)}
    months.update({name[:3]:number for name,number in list(months.items())})
    match=re.fullmatch(r'([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})',value)
    if match and match[1].casefold() in months:return date(int(match[3]),months[match[1].casefold()],int(match[2])).isoformat()
    raise ValueError('Use an unambiguous calendar date.')
