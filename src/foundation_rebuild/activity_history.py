# SPDX-License-Identifier: MPL-2.0
"""Read-only projection of existing audits, including history in removal snapshots."""
from contextlib import closing
from datetime import date,datetime,timezone
import json,sqlite3,uuid
from pathlib import Path
from .exhibits import exhibit_number
from .minutes import minute_number,ROLE_LABELS

SOURCES={'audit_entries':'Registry history','deletion_log':'Registry deletion history',
         'exhibit_history':'Exhibit history','record_removals':'Document deletion history',
         'minute_history':'Minutes history','schedule_history':'Schedule history','history':'Legacy history'}
KINDS={'person':'Person','organization':'Organization','trust':'Trust','asset':'Asset',
       'role':'Role','asset_relationship':'Asset association','tax_identifier':'Tax reference',
       'exhibit':'Exhibit','minute':'Minute','resolution':'Resolution','participation':'Minute participant',
       'schedule':'Schedule','schedule_entry':'Schedule entry'}
HIDDEN={'identifier_value','ein','ssn','itin','tax_id','tin','ein_ref'}
TECHNICAL={'id','record_uuid','subject_id','recorded_at','created_at','modified_at','file_identity','sha256','legacy_number','source_table','primary_sequence','support_sequence','primary_link_id','removal_context'}
LABELS={'active':'Active','is_void':'VOID','parent_id':'Primary Exhibit','target_id':'Entity / asset',
        'trust_id':'Trust','identity_id':'Entity','entity_id':'Participant','minute_id':'Minute',
        'schedule_id':'Schedule','primary_link_id':'Primary reference','label':'Relationship / title',
        'before_json':'Previous values','after_json':'Updated values','file_mode':'File storage',
        'primary_sequence':'Primary sequence','support_sequence':'Supporting sequence','local_number':'Resolution number'}


def snapshot(value):
    if isinstance(value,dict):return value
    if isinstance(value,list):return {'recorded_values':value}
    if not value:return None
    try:
        parsed=json.loads(value)
        return parsed if isinstance(parsed,dict) else {'recorded_values':parsed}
    except (ValueError,TypeError):return {'saved_details':'Recorded details could not be read; the original history remains preserved.'}


def meaningful(value):
    if isinstance(value,dict):return {k:meaningful(v) for k,v in value.items() if k!='modified_at'}
    if isinstance(value,list):return [meaningful(v) for v in value]
    return value


def changed_children(before,after,key):
    old={r['id']:r for r in (before or {}).get(key,[]) if isinstance(r,dict) and 'id' in r}
    new={r['id']:r for r in (after or {}).get(key,[]) if isinstance(r,dict) and 'id' in r}
    return [(old.get(k),new.get(k)) for k in dict.fromkeys([*old,*new]) if meaningful(old.get(k))!=meaningful(new.get(k))]


def classify(row,fallback='Record'):
    if not isinstance(row,dict):return fallback
    if 'identifier_type' in row:return 'Tax reference'
    if row.get('kind') in KINDS:return KINDS[row['kind']]
    if row.get('relationship_type') in KINDS:return KINDS[row['relationship_type']]
    if 'parent_id' in row and 'primary_sequence' in row:return 'Exhibit'
    if 'action_date' in row and 'sequence' in row:return 'Minute'
    if 'minute_id' in row and 'text' in row:return 'Resolution'
    if 'entity_id' in row and 'minute_id' in row:return 'Minute participant'
    if 'schedule_id' in row and 'position' in row:return 'Schedule entry'
    if 'trust_id' in row and 'title' in row:return 'Schedule'
    return fallback


def action_label(raw,before,after,deleted=False):
    if deleted:return 'Deleted'
    text=raw.casefold();before=before or {};after=after or {}
    if 'legacy change' in text:return 'Recorded change'
    if 'migrat' in text or 'imported v0' in text:return 'Migrated'
    if 'reconnect' in text:return 'Reconnected'
    if 'renamed' in text:return 'Renamed'
    if 'refresh' in text:return 'Refreshed'
    if 'restor' in text:return 'Restored'
    if 'association removed' in text:return 'Unlinked'
    if 'resolution removed' in text:return 'Edited'  # The surviving parent Minute changed; its deletion log identifies the resolution.
    if 'removed' in text or 'deleted' in text:return 'Deleted'
    if 'initial ' in text or 'created' in text or ' added' in text:return 'Created'
    if before and before.get('active',1) and after.get('active',1)==0:return 'Archived'
    if before and before.get('active',1)==0 and after.get('active',1):return 'Restored'
    if before and after.get('is_void') and not before.get('is_void'):return 'Voided'
    if before and before.get('is_void') and not after.get('is_void'):return 'Restored'
    if 'void ' in text:return 'Voided'
    if 'end recorded' in text or (before and 'end_date' in after and after.get('end_date')!=before.get('end_date') and after.get('end_date')):return 'Ended'
    if before or any(word in text for word in ('updated','edited','changed','selected','corrected','promoted')):return 'Edited'
    return 'Recorded change'


def time_values(value):
    try:
        stamp=datetime.fromisoformat(value.replace('Z','+00:00'))
        sort=stamp.astimezone(timezone.utc).isoformat() if stamp.tzinfo else stamp.isoformat()
        display=stamp.astimezone().strftime('%Y-%m-%d %H:%M:%S') if stamp.tzinfo else stamp.strftime('%Y-%m-%d %H:%M:%S')
        return sort,display
    except (ValueError,TypeError):return '',str(value) or 'Time not recorded'


class ActivityHistory:
    def __init__(self,database):
        self.database=Path(database).resolve();self.records={};self.rows=[];self.trusts={}
        self.reload()

    def remember(self,value,key=None,kind=None,replace=False):
        if isinstance(value,list):
            for item in value:self.remember(item)
        elif isinstance(value,dict):
            identity=key or value.get('id');category=kind or classify(value)
            if identity and category!='Record' and (replace or identity not in self.records):
                self.records[identity]=dict(value,_type=category)
            for item in value.values():
                if isinstance(item,(dict,list)):self.remember(item)

    def reload(self):
        self.records={};self.rows=[];events={};self.trusts={}
        with closing(sqlite3.connect(self.database.as_uri()+'?mode=ro',uri=True)) as db:
            db.row_factory=sqlite3.Row;db.execute('PRAGMA query_only=ON');db.execute('BEGIN')
            tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table,kind in (('identities',None),('relationships',None),('tax_identifiers','Tax reference'),('minutes','Minute'),('minute_resolutions','Resolution'),('exhibits','Exhibit'),('schedules','Schedule'),('schedule_entries','Schedule entry')):
                if table in tables:
                    for raw in db.execute('SELECT * FROM '+table):self.remember(dict(raw),kind=kind,replace=True)

            def add(table,row,retained=False):
                token=(table,str(row['id']))
                if token not in events:events[token]=dict(row,_source=table,_retained=retained)

            for table in SOURCES:
                if table=='history' or table not in tables:continue
                for raw in db.execute('SELECT * FROM '+table):add(table,dict(raw))
            for event in list(events.values()):
                if event['_source']=='deletion_log':
                    value=snapshot(event['snapshot_json']);self.remember(value,event['record_uuid'],KINDS.get(event['record_type'],'Record'))
                elif event['_source']=='record_removals':
                    value=snapshot(event['snapshot_json']) or {};self.remember(value)
                    record=value.get('record',{})
                    if record.get('id')==event['id']:self.remember(record,event['id'],KINDS.get(event['record_type'],'Record'))
                    for field in ('history','minute_history'):
                        for saved in value.get(field,[]):
                            if 'minute_id' in saved:add('minute_history',saved,True)
                            elif 'exhibit_id' in saved:add('exhibit_history',saved,True)
                else:
                    self.remember(snapshot(event.get('before_json')));self.remember(snapshot(event.get('after_json')))
            # Retained snapshots can contain the only names of removed child records.
            for event in events.values():
                self.remember(snapshot(event.get('before_json')));self.remember(snapshot(event.get('after_json')))
            if {'history','legacy_record_map'}.issubset(tables):
                mapped={}
                for link in db.execute('SELECT * FROM legacy_record_map'):
                    mapped.setdefault((link['source_table'],link['source_id']),[]).append(link['target_id'])
                for raw in db.execute('SELECT * FROM history'):
                    old=dict(raw);subjects=mapped.get((old.get('record_type'),old.get('record_id')),[])
                    old.update(subject_id=next((k for k in subjects if self.records.get(k,{}).get('_type') in ('Trust','Person','Organization','Asset')),subjects[0] if subjects else ''),recorded_at=old.get('timestamp',''),action='Legacy change')
                    add('history',old)
        self.trusts={k:r.get('name') or 'Trust (name not recorded)' for k,r in self.records.items() if r.get('_type')=='Trust'}
        self.associations={}
        for row in self.records.values():
            if row.get('target_id') and row.get('trust_id'):self.associations.setdefault(row['target_id'],set()).add(row['trust_id'])
        for event in events.values():self.rows.append(self.project(event))
        self.rows.sort(key=lambda r:(r['sort_time'],r['key']),reverse=True)

    def name(self,key):
        row=self.records.get(key,{})
        return row.get('name') or self.record_name(row) if row else 'Referenced record (name not recorded)'

    def record_name(self,row):
        if row.get('name'):return row['name']
        kind=classify(row,row.get('_type','Record'))
        if kind=='Exhibit':return 'Exhibit '+exhibit_number(row['primary_sequence'],row.get('support_sequence',0))+' — '+row.get('description','')
        if kind=='Minute':
            number=minute_number(row) if 'sequence' in row else row.get('number','')
            return 'Minute '+str(number)+(' — '+row['subject'] if row.get('subject') else '')
        if kind=='Resolution':
            parent=self.records.get(row.get('minute_id'),{})
            number=minute_number(parent) if 'sequence' in parent else parent.get('number','')
            return 'Resolution '+str(row.get('local_number',row.get('number','')))+(' (Minute '+str(number)+')' if number else '')+' — '+row.get('text','')[:100]
        if kind in ('Role','Asset association'):return self.name(row.get('target_id'))+' — '+ROLE_LABELS.get(row.get('label'),row.get('label','Relationship'))
        if kind=='Tax reference':return self.name(row.get('identity_id'))+' — '+row.get('identifier_type','Tax reference')
        if kind=='Schedule':return row.get('title') or ('Schedule '+row['legacy_identifier'] if row.get('legacy_identifier') else 'Untitled Schedule (position '+str(row.get('position',0)+1)+')')
        if kind=='Schedule entry':return row.get('description') or row.get('notes','')[:100] or 'Schedule entry (position '+str(row.get('position',0)+1)+')'
        return kind+' (name not recorded)'

    def project(self,event):
        source=event['_source'];deleted=source in ('deletion_log','record_removals')
        key=event.get('record_uuid') if source=='deletion_log' else event['id'] if source=='record_removals' else next((event[k] for k in ('subject_id','exhibit_id','minute_id') if k in event),'')
        before=snapshot(event.get('before_json'));after=snapshot(event.get('after_json'))
        if deleted:
            saved=snapshot(event.get('snapshot_json')) or {}
            before=saved.get('record',saved);after=None
            if before.get('id')!=key:before=self.records.get(key,before)
        row=after or before or self.records.get(key,{})
        kind=KINDS.get(event.get('record_type')) or classify(row,self.records.get(key,{}).get('_type','Record'))
        if source=='audit_entries' and 'tax' in event['action'].casefold():kind='Tax reference'
        types={kind};resolutions=[];record_id=row.get('id',key) if kind=='Tax reference' else key
        if isinstance(after,dict):
            resolutions=changed_children(before,after,'resolutions')
            if resolutions:types.add('Resolution')
            if changed_children(before,after,'participants'):types.add('Minute participant')
        label=self.record_name({**self.records.get(key,{}),**row})
        if kind=='Tax reference' and not row.get('identity_id'):label=self.name(key)+' — Tax reference'
        raw=event.get('action','Deleted');action=action_label(raw,before,after,deleted)
        # A resolution-only save is one existing Minute audit, not a new duplicate.
        if resolutions and before and after:
            changed={k for k in set(before)|set(after) if k not in ('modified_at','resolutions') and before.get(k)!=after.get(k)}
            if not changed and len(resolutions)==1:
                old,new=resolutions[0];kind='Resolution';types.add(kind);label=self.record_name(new or old)
                record_id=(new or old).get('id',key)
                action='Created' if old is None else 'Deleted' if new is None else action_label(raw,old,new)
        trust=event.get('trust_id') or row.get('trust_id')
        if not trust and row.get('schedule_id'):trust=self.records.get(row['schedule_id'],{}).get('trust_id')
        if not trust and row.get('minute_id'):trust=self.records.get(row['minute_id'],{}).get('trust_id')
        trusts={trust} if trust else {key} if kind=='Trust' else set(self.associations.get(row.get('identity_id') or key,set()))
        context=', '.join(sorted(self.trusts.get(t,'Trust (name not recorded)') for t in trusts))
        if not context:
            owner=self.records.get(row.get('identity_id') or key,{})
            context=row.get('name','') if kind=='Organization' else owner.get('name','Global Registry') if owner.get('_type')=='Organization' else 'Global Registry'
        reason=event.get('reason') or ''
        if reason=='No explanation provided':reason=''
        if not reason and action=='Voided':
            reason=(resolutions[0][1] or {}).get('void_reason','') if len(resolutions)==1 else (after or {}).get('void_reason','')
        reason=str(reason or '')
        stamp=event.get('recorded_at') or event.get('deleted_at') or event.get('removed_at','')
        sort,display=time_values(stamp)
        try:filter_day=date.fromisoformat(display[:10]).isoformat()
        except ValueError:filter_day=None
        result=dict(key=source+':'+str(event['id']),record_id=record_id,record_type=kind,record_types=types,
                    record_name=label,trust_ids=trusts,context=context,action=action,explanation=reason,
                    timestamp=stamp,sort_time=sort,display_time=display,filter_day=filter_day,before=before,after=after,event=event)
        if deleted and source=='record_removals':
            result['removal_details']={k:v for k,v in saved.items() if k in ('links','children','managed_file_action','records')}
        result['search_text']=' '.join((context,kind,label,action,reason,self.details(result))).casefold()
        return result

    def query(self,search='',trust_id=None,record_type='All',action='All',start='',end=''):
        for value in (start,end):
            if value:
                try:
                    if len(value)!=10:raise ValueError()
                    date.fromisoformat(value)
                except ValueError:raise ValueError('Use YYYY-MM-DD for date filters, or leave them blank.') from None
        if start and end and start>end:raise ValueError('The From date must not be after the To date.')
        words=search.casefold().split()
        return [r for r in self.rows if (not trust_id or trust_id in r['trust_ids']) and
                (record_type=='All' or record_type in r['record_types']) and (action=='All' or action==r['action']) and
                (not (start or end) or r['filter_day'] is not None) and
                (not start or r['filter_day']>=start) and (not end or r['filter_day']<=end) and
                all(word in r['search_text'] for word in words)]

    def details(self,event,technical=False):
        def render(value,key=''):
            if key.casefold() in HIDDEN:return '[redacted]'
            if isinstance(value,dict):
                lines=[]
                for field,item in value.items():
                    if field.startswith('_') or field in ('before_json','after_json','snapshot_json'):continue
                    if not technical and field in TECHNICAL:continue
                    label=LABELS.get(field,field.replace('_',' ').capitalize())
                    text=render(item,field)
                    if text:lines.append(label+': '+text)
                return '\n'.join(lines)
            if isinstance(value,list):return '\n\n'.join(render(item,key) for item in value)
            if value is None or value=='':return 'Not recorded'
            if isinstance(value,str) and (key=='id' or key.endswith(('_id','_uuid'))):
                try:uuid.UUID(value)
                except ValueError:pass
                else:return self.name(value)+(' ['+value+']' if technical else '')
            if key in ('active','is_void'):return 'Yes' if value else 'No'
            if key in ('kind','record_type','relationship_type'):return KINDS.get(value,{'attendee':'Attendee','signatory':'Signatory'}.get(value,str(value)))
            if key=='position' and isinstance(value,int) and not technical:return str(value+1)
            if key=='file_mode':return {'shared':'Shared trust folder','identity':'Former individual folder','manual':'Manual entry — no managed file','legacy':'Legacy file location'}.get(value,str(value))
            return str(value)
        before,after=event['before'],event['after'];lines=[event['display_time']+' · '+event['action'],event['record_type']+': '+event['record_name'],event['context']]
        if event['explanation']:lines+=['Explanation: '+event['explanation']]
        if before is not None:lines+=['\nPrevious recorded values',render(before)]
        if after is not None:lines+=['\nUpdated recorded values' if before is not None else '\nRecorded values',render(after)]
        if event.get('removal_details'):lines+=['\nRemoval details',render(event['removal_details'])]
        if technical:
            saved=event['event'];lines+=['\nTechnical details','Record identifier: '+(str(event['record_id']) if event['record_id'] else 'Not recorded'),
                'History identifier: '+str(saved['id']),'History source: '+SOURCES[saved['_source']],
                'Recorded timestamp: '+event['timestamp'],'Recorded action: '+saved.get('action','Deleted')]
            if saved.get('actor_note'):lines+=['Operator information: '+saved['actor_note']]
            subject=next((saved[k] for k in ('subject_id','minute_id','exhibit_id') if k in saved),None)
            if subject and subject!=event['record_id']:lines+=['Audit subject identifier: '+str(subject)]
            if saved.get('_retained'):lines+=['This original history entry is retained in a deletion snapshot.']
        return '\n'.join(lines)
