# SPDX-License-Identifier: MPL-2.0
"""Read-only registry projections of existing IDs, links and creation metadata.

No relationship inference from text and no stored/denormalized reference values.
"""
from collections import defaultdict
from contextlib import closing
from datetime import datetime,date,timezone
import re
from .exhibits import exhibit_number
from .minutes import minute_number


REFERENCE_COLUMNS={
    'related_minutes':('Related Minutes / Resolutions',210),
    'related_exhibits':('Related Exhibits',180),
    'related_schedules':('Related Schedules',170),
    'related_assets':('Related Assets',200),
    'related_entities':('Related Entities',200),
}


def columns(*keys):return {key:REFERENCE_COLUMNS[key] for key in keys}


def timestamp(value):
    """Keep unknown timestamps unknown; never substitute an event date."""
    if not value:return ''
    try:
        stamp=datetime.fromisoformat(value.replace('Z','+00:00'))
        if stamp.tzinfo is None:stamp=stamp.replace(tzinfo=timezone.utc)
        return stamp.astimezone().isoformat(sep=' ',timespec='seconds')
    except (TypeError,ValueError):return ''


class RegistryColumns:
    def __init__(self,registry,trust_id=None,*,compositions=None):
        self.registry=registry;self.trust_id=trust_id;self.edges=defaultdict(dict);self.compositions=compositions or {}
        with closing(registry.connect()) as db:
            self.identities={r['id']:dict(r) for r in db.execute('SELECT id,kind,name,recorded_at FROM identities')}
            self.relationships={r['id']:dict(r) for r in db.execute('SELECT id,trust_id,target_id,label,acquisition_date FROM relationships')}
            self.minutes={r['id']:dict(r) for r in db.execute('SELECT id,trust_id,sequence,abbreviation,action_date,created_at,is_void FROM minutes')}
            self.resolutions={r['id']:dict(r) for r in db.execute('SELECT id,minute_id,local_number,is_void FROM minute_resolutions')}
            self.exhibits={r['id']:dict(r) for r in db.execute('SELECT id,trust_id,parent_id,primary_sequence,support_sequence,original_name,description,created_at FROM exhibits')}
            self.schedules={r['id']:dict(r) for r in db.execute("SELECT * FROM schedules WHERE active=1 AND deleted_at=''")}
            self.participants={r['id']:dict(r) for r in db.execute('SELECT id,minute_id,entity_id,represented_id FROM minute_participants')}
            self.entries={r['id']:dict(r) for r in db.execute('SELECT id,schedule_id,active,deleted_at,created_at,notes FROM schedule_entries')}
            self.saved_schedule_links=defaultdict(list)
            for row in db.execute('SELECT * FROM schedule_links'):self.saved_schedule_links[row['entry_id']].append(dict(row))
            self.assets={r['identity_id']:dict(r) for r in db.execute('SELECT * FROM asset_profiles')}
            self.legacy={r[0] for r in db.execute('SELECT target_id FROM legacy_record_map')}
            self.creation_audit={}
            for row in db.execute("SELECT subject_id,recorded_at FROM audit_entries WHERE before_json IS NULL AND action='Initial entry' ORDER BY recorded_at"):
                self.creation_audit.setdefault(row['subject_id'],row['recorded_at'])
            for row in db.execute('SELECT exhibit_id,identity_id,minute_id,resolution_id FROM exhibit_links'):
                exhibit=self.exhibits[row['exhibit_id']]
                if trust_id and exhibit['trust_id']!=trust_id:continue
                kind=next(k for k in ('identity','minute','resolution') if row[k+'_id'])
                self.link(('exhibit',row['exhibit_id']),(kind,row[kind+'_id']))
            for exhibit in self.exhibits.values():
                if exhibit['parent_id'] and (not trust_id or exhibit['trust_id']==trust_id):
                    parent=('exhibit',exhibit['parent_id'])
                    for target in list(self.edges[parent]):
                        if target[0] in ('identity','minute','resolution'):
                            self.link(('exhibit',exhibit['id']),target,'via primary '+self.label(parent))
            for row in db.execute('SELECT a.minute_id,a.asset_id,m.trust_id FROM minute_assets a JOIN minutes m ON m.id=a.minute_id'):
                if not trust_id or row['trust_id']==trust_id:self.link(('minute',row['minute_id']),('identity',row['asset_id']))
            for row in db.execute('SELECT minute_id,entity_id,kind,represented_id FROM minute_participants'):
                if trust_id and self.minutes[row['minute_id']]['trust_id']!=trust_id:continue
                self.link(('minute',row['minute_id']),('identity',row['entity_id']),row['kind'])
                if row['represented_id']:self.link(('minute',row['minute_id']),('identity',row['represented_id']),'represented')
        self.schedule_labels={};self.entry_trust={};self.schedule_identifiers={}
        trusts=[trust_id] if trust_id else [r['id'] for r in self.identities.values() if r['kind']=='trust']
        for trust in trusts:
            for definition in registry.schedules(trust):
                self.schedule_identifiers[definition['id']]=definition['identifier']
                current=registry.schedule_view(definition['id'])
                visible={row['id'] for row in current}
                for row in current:
                    self.entry_trust[row['id']]=trust
                    self.schedule_labels[row['id']]='Schedule '+definition['identifier']+(' — '+self.identities[trust]['name'] if not trust_id else '')
                    for item in row['links']:
                        reason='' if 'id' in item else 'group member'
                        kind,key=item['kind'],item['target_id']
                        if kind=='relationship':
                            key=self.relationships[key]['target_id'];kind='identity'
                            reason='group member' if reason else 'via relationship'
                        self.link(('entry',row['id']),(kind,key),reason)
                for entry in self.entries.values():
                    if entry['schedule_id']!=definition['id'] or not entry['active'] or entry['deleted_at'] or entry['id'] in visible:continue
                    self.entry_trust[entry['id']]=trust
                    self.schedule_labels[entry['id']]='Schedule '+definition['identifier']+(' — '+self.identities[trust]['name'] if not trust_id else '')
                    for link in self.saved_schedule_links[entry['id']]:
                        kind=next(k for k in ('identity','relationship','minute','resolution','exhibit') if link[k+'_id'])
                        key=link[kind+'_id'];reason='not in current output'
                        if kind=='relationship':key=self.relationships[key]['target_id'];kind='identity';reason='via relationship; '+reason
                        self.link(('entry',entry['id']),(kind,key),reason)

        self.composition_errors=[];self.composition_sources=set();self.document_references()


    def document_references(self):
        """Project the existing saved typed objects; never manufacture SQL links."""
        from composer_prototype import model
        from composer_prototype.library import _LibraryData
        from .demo_minute_composer import document_path as minute_path
        from .demo_schedule_composer import document_path as schedule_path
        resolvers={}
        sources=[('minute',row,minute_path) for row in self.minutes.values()]+[('schedule',row,schedule_path) for row in self.schedules.values()]
        for kind,row,path_for in sources:
            trust=row['trust_id'];source=(kind,row['id'])
            if self.trust_id and trust!=self.trust_id:continue
            try:
                path=path_for(self.registry,row['id'])
                if source in self.compositions:doc=model.validate(self.compositions[source])
                elif path.exists():doc=model.read_draft(path)
                else:continue
                if doc['trust_id']!=trust or doc['kind']!=kind.title() or doc.get(kind+'_id')!=row['id']:raise ValueError('Composer parent context does not match.')
                targets=[]
                for node in doc['nodes']:
                    if node['type']=='text':continue
                    if node['type']=='reference':targets.append((node,'document reference'));continue
                    if node['updating']:
                        if kind!='schedule':raise ValueError('A saved Minute cannot have live membership.')
                        if trust not in resolvers:resolvers[trust]=model.Resolver(_LibraryData(self.registry,trust),trust)
                        static={(r['kind'],r['id']) for r in node.get('static_members',[])}
                        targets.extend((ref,'document reference' if (ref['kind'],ref['id']) in static else 'live document category') for ref in resolvers[trust].list_members(node))
                    else:targets.extend((ref,'document reference') for ref in node['members'])
                # Validate/project first, then publish this document's edges.
                links=[]
                for ref,reason in targets:
                    k,key=ref['kind'],ref['id'];target=(k,key)
                    if k=='participant':
                        participant=self.participants.get(key)
                        if not participant or self.minutes.get(participant['minute_id'],{}).get('trust_id')!=trust:continue
                        links.append((('identity',participant['entity_id']),reason))
                        if participant['represented_id']:links.append((('identity',participant['represented_id']),reason))
                        continue
                    if k=='relationship':
                        relationship=self.relationships.get(key)
                        if not relationship or relationship['trust_id']!=trust:continue
                        target=('identity',relationship['target_id'])
                    elif k=='identity':
                        if key not in self.identities:continue
                    elif k in ('minute','exhibit','schedule'):
                        records={'minute':self.minutes,'exhibit':self.exhibits,'schedule':self.schedules}[k]
                        if key not in records or records[key]['trust_id']!=trust:continue
                    elif k=='resolution':
                        resolution=self.resolutions.get(key)
                        if not resolution or self.minutes[resolution['minute_id']]['trust_id']!=trust:continue
                    else:continue
                    if target!=source:links.append((target,reason))
                for target,reason in links:self.link(source,target,reason)
                self.composition_sources.add(source)
            except (OSError,ValueError,TypeError,KeyError,AttributeError) as exc:
                self.composition_errors.append((source,str(exc)))

    def link(self,a,b,reason=''):
        self.edges[a].setdefault(b,set()).add(reason);self.edges[b].setdefault(a,set()).add(reason)

    def label(self,node):
        kind,key=node
        if kind=='identity':return self.identities[key]['name']
        if kind=='minute':
            row=self.minutes[key]
            return 'Minute '+minute_number(row)+(' (VOID)' if row['is_void'] else '')+(' — '+self.identities[row['trust_id']]['name'] if not self.trust_id else '')
        if kind=='resolution':
            row=self.resolutions[key]
            return self.label(('minute',row['minute_id']))+' / Resolution '+str(row['local_number'])+(' (VOID)' if row['is_void'] else '')
        if kind=='exhibit':
            row=self.exhibits[key]
            return 'Exhibit '+exhibit_number(row['primary_sequence'],row['support_sequence'])+' — '+(row['original_name'] or row['description'])+(' — '+self.identities[row['trust_id']]['name'] if not self.trust_id else '')
        if kind=='schedule':
            row=self.schedules[key]
            return 'Schedule '+self.schedule_identifiers[key]+(' — '+self.identities[row['trust_id']]['name'] if not self.trust_id else '')
        return self.schedule_labels[key]

    def references(self,node):
        result={target:set(reasons) for target,reasons in self.edges[node].items()}
        def add(target,reason):result.setdefault(target,set()).add(reason)
        kind,key=node
        if kind=='exhibit' and self.exhibits[key]['parent_id']:
            parent=('exhibit',self.exhibits[key]['parent_id'])
            for target in self.edges[parent]:
                if target[0] in ('identity','minute','resolution'):add(target,'via primary '+self.label(parent))
        if kind=='minute':
            for resolution in self.resolutions.values():
                if resolution['minute_id']==key:
                    for target in self.edges[('resolution',resolution['id'])]:
                        if target!=node:add(target,'via Resolution '+str(resolution['local_number']))
        # One explicit, labelled intermediary only. Shared trusts, prose and
        # co-membership of a Schedule are never treated as direct relationships.
        for exhibit,reasons in list(result.items()):
            shared_exhibit=exhibit[0]=='exhibit'
            shared_asset=exhibit[0]=='identity' and self.identities[exhibit[1]]['kind']=='asset'
            if not(shared_exhibit or shared_asset):continue
            for target in self.edges[exhibit]:
                if target!=node and (shared_exhibit and target[0]!='exhibit' or shared_asset and kind in ('minute','schedule','entry') and target[0] in ('minute','schedule','entry')):add(target,'via '+self.label(exhibit))
        if kind=='entry':
            trust=self.entry_trust[key];day=date.today().isoformat()
            result={target:reasons for target,reasons in result.items() if target[0]!='entry' and self.registry._qualifies(trust,target[0],target[1],day)}
        if kind=='minute':result={t:r for t,r in result.items() if not(t[0]=='identity' and self.identities[t[1]]['kind']=='asset' and not r & {'','document reference','live document category'})}
        if kind=='identity' and self.identities[key]['kind']=='asset':result={t:r for t,r in result.items() if t[0] not in ('minute','resolution') or r & {'','document reference','live document category'}}
        return result

    def values(self,kind,key):
        node=(kind,key);refs=self.references(node)
        def cell(category):
            labels=[]
            for target,reasons in refs.items():
                target_kind=target[0]
                matches=(target_kind in ('minute','resolution') if category=='minutes' else target_kind in ('entry','schedule') if category=='schedules' else target_kind=='exhibit' if category=='exhibits' else target_kind=='identity' and (self.identities[target[1]]['kind']=='asset')==(category=='assets'))
                if not matches:continue
                direct=reasons & {'attendee','signatory','represented'}
                preferred=direct or ({'via relationship'} if 'via relationship' in reasons else {'group member'} if 'group member' in reasons else {min(reasons)})
                suffix='' if '' in reasons else ' ('+', '.join(sorted(preferred))+')'
                labels.append(self.label(target)+suffix)
            def natural(text):return tuple((0,int(p)) if p.isdigit() else (1,p.casefold()) for p in re.split(r'(\d+)',text))
            return '; '.join(sorted(set(labels) if category=='schedules' else labels,key=natural))
        result={'related_'+category:cell(category) for category in ('minutes','exhibits','schedules','assets','entities')}
        if kind=='identity':
            row=self.identities[key]
            result['date_added']=timestamp(self.creation_audit.get(key,'')) if key in self.legacy else timestamp(row['recorded_at']) or timestamp(self.creation_audit.get(key,''))
            asset=self.assets.get(key,{})
            result['description']=asset.get('description','')
            rels=[r for r in self.relationships.values() if r['target_id']==key and (not self.trust_id or r['trust_id']==self.trust_id)]
            result['trusts']='; '.join(sorted({self.identities[r['trust_id']]['name'] for r in rels},key=str.casefold))
            result['acquisition_dates']='; '.join(sorted({r['acquisition_date'] for r in rels if r['acquisition_date']}))
        else:
            rows={'minute':self.minutes,'exhibit':self.exhibits,'entry':self.entries,'schedule':self.schedules}[kind]
            result['date_added']=timestamp(rows[key]['created_at'])
            if kind=='entry':result['notes']=rows[key]['notes']
            if kind=='exhibit':
                result['filename']=rows[key]['original_name']
                dates=set()
                for target,reasons in refs.items():
                    minute=target[1] if target[0]=='minute' else self.resolutions[target[1]]['minute_id'] if target[0]=='resolution' else None
                    if minute:
                        value=self.minutes[minute]['action_date']
                        if value:dates.add(value+(' ('+', '.join(sorted(reasons))+')' if '' not in reasons else ''))
                result['linked_action_dates']='; '.join(sorted(dates))
        return result

    def creation_time(self,kind,key):
        if kind=='identity':
            return self.creation_audit.get(key,'') if key in self.legacy else self.identities[key]['recorded_at'] or self.creation_audit.get(key,'')
        return {'minute':self.minutes,'exhibit':self.exhibits,'entry':self.entries,'schedule':self.schedules}[kind][key]['created_at']


def configure(tree,kind,scope):
    navigation_tag='TrustLedgerReferences'+str(id(tree))
    tree.bindtags((navigation_tag,*tree.bindtags()))
    def navigate(event):
        from .relationships_ui import cell_navigation
        return cell_navigation(tree,event)
    tree.bind_class(navigation_tag,'<Double-1>',navigate)
    tree.bind('<Destroy>',lambda e:tree.unbind_class(navigation_tag,'<Double-1>') if e.widget is tree else None,add='+')
    tree.reference_kind=kind;tree.reference_scope=scope
    app=tree._root()
    if not getattr(app,'reference_refresh_bound',False):
        app.bind('<<RegistryReferencesChanged>>',lambda e:schedule_notify(app),add='+');app.reference_refresh_bound=True
        app.bind('<Destroy>',lambda e:cancel_notify(app) if e.widget is app else None,add='+')
    # Only these projection fields are updated; descriptions/identifiers retain
    # the normal registry's selection, filtering and edit behavior.
    tree.reference_fields=set(tree['columns']) & {'date_added','filename','linked_action_dates','trusts','acquisition_dates','related_minutes','related_exhibits','related_schedules','related_assets','related_entities','notes'}
    def refresh(event=None):
        session=getattr(tree.registry,'session',None)
        if session is not None and (session.closed or session.suspended):return
        if tree.get_children():
            model=RegistryColumns(tree.registry,scope())
            tree.creation_sort={}
            def rows(parent=''):
                for key in tree.get_children(parent):
                    record_kind=kind(key) if callable(kind) else kind
                    if record_kind is None:continue
                    tree.creation_sort[key]=model.creation_time(record_kind,key)
                    values=model.values(record_kind,key)
                    for field in tree.reference_fields:
                        if tree.set(key,field)!=values.get(field,''):tree.set(key,field,values.get(field,''))
                    rows(key)
            rows();tree.changed()
    tree.refresh_references=refresh
    tree.bind('<Map>',refresh,add='+');tree.bind('<FocusIn>',refresh,add='+')


def notify(app):
    def scan(widget):
        if hasattr(widget,'refresh_references') and widget.winfo_viewable():widget.refresh_references()
        for child in widget.winfo_children():scan(child)
    scan(app)


def schedule_notify(app):
    if getattr(app,'reference_refresh_job',None) is None:
        def run():
            app.reference_refresh_job=None;notify(app)
        app.reference_refresh_job=app.after_idle(run)


def cancel_notify(app):
    job=getattr(app,'reference_refresh_job',None)
    if job is not None:app.after_cancel(job);app.reference_refresh_job=None
