# SPDX-License-Identifier: MPL-2.0
"""Modular, current-state Schedule containers and entries over existing source records."""
from contextlib import closing
from datetime import date
import hashlib
import json
from .backend import uid, now, CATEGORIES
from .minutes import minute_number

TARGETS={'identity':'identities','relationship':'relationships','minute':'minutes','resolution':'minute_resolutions','exhibit':'exhibits'}
RECORD_CATEGORIES={'identity':'Entity','relationship':'Relationship','minute':'Minute','resolution':'Resolution','exhibit':'Exhibit'}
INTERNAL_NOTES_ACTION='Schedule Description confirmed; Notes retained as internal comments'


def concise(text,limit=180):
    text=' '.join(text.split())
    return text if len(text)<=limit else text[:limit-1]+'…'

def ordered_links(rows):
    # Stable sort preserves selection order within each presentation category.
    return sorted(rows,key=lambda r:0 if r['kind'] in ('minute','resolution') else 2 if r['kind']=='exhibit' else 1)

def entry_notes(entry):
    narrative=entry.get('description','');notes=entry.get('notes','')
    return narrative if not notes or narrative==notes else notes if not narrative else narrative+'\n\n'+notes

GROUP_TYPES={'role':'Trust role','asset_relationship':'Asset association','asset_category':'Asset category'}


def letters(value):
    result=''
    while value:value,remainder=divmod(value-1,26);result=chr(65+remainder)+result
    return result


def _schema(db):
    for sql in (
        '''CREATE TABLE schedules(id TEXT PRIMARY KEY NOT NULL,
           trust_id TEXT NOT NULL REFERENCES records(id) ON DELETE RESTRICT,
           position INTEGER NOT NULL, title TEXT NOT NULL DEFAULT '',
           active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)), deleted_at TEXT NOT NULL DEFAULT '',
           created_at TEXT NOT NULL, modified_at TEXT NOT NULL,
           legacy_identifier TEXT, legacy_source TEXT, legacy_description TEXT, UNIQUE(trust_id,position))''',
        '''CREATE TABLE schedule_entries(id TEXT PRIMARY KEY NOT NULL,
           schedule_id TEXT NOT NULL REFERENCES schedules(id) ON DELETE RESTRICT, position INTEGER NOT NULL,
           description TEXT NOT NULL DEFAULT '', entry_date TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
           entry_kind TEXT NOT NULL DEFAULT 'record' CHECK(entry_kind IN ('record','group')),
           group_type TEXT NOT NULL DEFAULT '', classification TEXT NOT NULL DEFAULT '',
           primary_link_id TEXT REFERENCES schedule_links(id) ON DELETE RESTRICT,
           active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)), deleted_at TEXT NOT NULL DEFAULT '',
           created_at TEXT NOT NULL, modified_at TEXT NOT NULL, UNIQUE(schedule_id,position))''',
        '''CREATE TABLE schedule_links(id TEXT PRIMARY KEY NOT NULL,
           entry_id TEXT NOT NULL REFERENCES schedule_entries(id) ON DELETE RESTRICT,
           identity_id TEXT REFERENCES identities(id) ON DELETE RESTRICT,
           relationship_id TEXT REFERENCES relationships(id) ON DELETE RESTRICT,
           minute_id TEXT REFERENCES minutes(id) ON DELETE RESTRICT,
           resolution_id TEXT REFERENCES minute_resolutions(id) ON DELETE RESTRICT,
           exhibit_id TEXT REFERENCES exhibits(id) ON DELETE RESTRICT, created_at TEXT NOT NULL,
           CHECK((identity_id IS NOT NULL)+(relationship_id IS NOT NULL)+(minute_id IS NOT NULL)+
                 (resolution_id IS NOT NULL)+(exhibit_id IS NOT NULL)=1))''',
        '''CREATE TABLE schedule_history(id TEXT PRIMARY KEY NOT NULL, subject_id TEXT NOT NULL,
           recorded_at TEXT NOT NULL, action TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', before_json TEXT, after_json TEXT NOT NULL)''',
        'CREATE INDEX ix_schedule_history ON schedule_history(subject_id)',
        'CREATE INDEX ix_schedule_links_entry ON schedule_links(entry_id)',
        '''CREATE TRIGGER schedule_trust_type BEFORE INSERT ON schedules
           WHEN (SELECT kind FROM identities WHERE id=NEW.trust_id) IS NOT 'trust'
           BEGIN SELECT RAISE(ABORT,'Schedules belong to trusts'); END''',
        '''CREATE TRIGGER schedule_id_permanent BEFORE UPDATE ON schedules
           WHEN NEW.id!=OLD.id OR NEW.trust_id!=OLD.trust_id
           BEGIN SELECT RAISE(ABORT,'Schedule identities are permanent'); END''',
        '''CREATE TRIGGER schedule_entry_id_permanent BEFORE UPDATE ON schedule_entries
           WHEN NEW.id!=OLD.id OR NEW.schedule_id!=OLD.schedule_id
           BEGIN SELECT RAISE(ABORT,'Entry identities are permanent'); END''',
        '''CREATE TRIGGER schedule_primary_owner BEFORE UPDATE OF primary_link_id ON schedule_entries
           WHEN NEW.primary_link_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM schedule_links WHERE id=NEW.primary_link_id AND entry_id=NEW.id)
           BEGIN SELECT RAISE(ABORT,'Primary subject must be linked to this entry'); END''',
        '''CREATE TRIGGER schedule_history_subject BEFORE INSERT ON schedule_history
           WHEN NOT EXISTS(SELECT 1 FROM schedules WHERE id=NEW.subject_id)
            AND NOT EXISTS(SELECT 1 FROM schedule_entries WHERE id=NEW.subject_id)
           BEGIN SELECT RAISE(ABORT,'Schedule history needs an existing subject'); END'''):
        db.execute(sql)
    for table in ('schedules','schedule_entries','schedule_history'):
        db.execute(f"CREATE TRIGGER {table}_retain BEFORE DELETE ON {table} BEGIN SELECT RAISE(ABORT,'Retain recovery evidence'); END")
    db.execute("CREATE TRIGGER schedule_history_immutable BEFORE UPDATE ON schedule_history BEGIN SELECT RAISE(ABORT,'History is permanent'); END")
    for kind in TARGETS:db.execute(f'CREATE UNIQUE INDEX uq_schedule_link_{kind} ON schedule_links(entry_id,{kind}_id) WHERE {kind}_id IS NOT NULL')


def schedules_schema(db):
    """One backed-up transactional replacement of obsolete Schedule constraints."""
    exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schedules'").fetchone()
    if not exists:_schema(db);return
    if 'position' in {r[1] for r in db.execute('PRAGMA table_info(schedules)')}:return
    tables=('schedules','schedule_entries','schedule_links','schedule_history')
    old={table:[dict(r) for r in db.execute('SELECT * FROM '+table)] for table in tables}
    db.execute('PRAGMA defer_foreign_keys=ON')
    for table in ('schedule_links','schedule_history','schedule_entries','schedules'):db.execute('DROP TABLE '+table)
    _schema(db)
    def insert(table,row):db.execute('INSERT INTO '+table+'('+','.join(row)+') VALUES('+','.join('?' for _ in row)+')',tuple(row.values()))
    counts={}
    for row in sorted(old['schedules'],key=lambda r:(r['trust_id'],r['display_order'],r['id'])):
        trust=row['trust_id'];position=counts.get(trust,0);counts[trust]=position+1
        insert('schedules',dict(id=row['id'],trust_id=trust,position=position,title=row['title'],active=row['active'],deleted_at=row.get('deleted_at',''),created_at=row['created_at'],modified_at=row['modified_at'],legacy_identifier=row['identifier'],legacy_source=row['source'],legacy_description=row['description']))
    counts={}
    for row in sorted(old['schedule_entries'],key=lambda r:(r['schedule_id'],r['created_at'],r['id'])):
        parent=row['schedule_id'];position=counts.get(parent,0);counts[parent]=position+1
        insert('schedule_entries',dict(id=row['id'],schedule_id=parent,position=position,description=row['description'],entry_date=row['entry_date'],notes=row['notes'],active=row['active'],created_at=row['created_at'],modified_at=row['modified_at']))
    for row in old['schedule_links']:insert('schedule_links',row)
    for row in old['schedule_history']:insert('schedule_history',row)
    for row in old['schedules']:
        if row['description']:
            key=uid();stamp=now();position=counts.get(row['id'],0);counts[row['id']]=position+1
            insert('schedule_entries',dict(id=key,schedule_id=row['id'],position=position,description=row['description'],active=row['active'],created_at=stamp,modified_at=stamp))
            ScheduleOperations._schedule_audit(db,key,None,dict(db.execute('SELECT * FROM schedule_entries WHERE id=?',(key,)).fetchone()),'Legacy Schedule description retained as narrative entry')
        if row['source'] not in ('Assets','Roles'):continue
        # Only migration interprets legacy engines. No letter-specific engine survives.
        key=uid();stamp=now();kind='asset_relationship' if row['source']=='Assets' else 'role'
        insert('schedule_entries',dict(id=key,schedule_id=row['id'],position=counts.get(row['id'],0),description='Current trust assets' if kind=='asset_relationship' else 'Current trust roles',entry_kind='group',group_type=kind,classification='',active=row['active'],created_at=stamp,modified_at=stamp))
        ScheduleOperations._schedule_audit(db,key,None,dict(db.execute('SELECT * FROM schedule_entries WHERE id=?',(key,)).fetchone()),'Legacy automatic view converted to explicit current group')
    for row in old['schedules']:
        ScheduleOperations._schedule_audit(db,row['id'],row,dict(db.execute('SELECT * FROM schedules WHERE id=?',(row['id'],)).fetchone()),'Schedule container migrated; UUID and content retained')


class ScheduleOperations:
    @staticmethod
    def _schedule_audit(db,key,before,after,action):
        def content(value):
            if isinstance(value,dict):return {k:content(v) for k,v in value.items() if k!='modified_at'}
            if isinstance(value,list):return [content(v) for v in value]
            return value
        if before is not None and content(before)==content(after):return
        db.execute('INSERT INTO schedule_history VALUES(?,?,?,?,?,?,?)',(uid(),key,now(),action,'',json.dumps(before,ensure_ascii=False) if before is not None else None,json.dumps(after,ensure_ascii=False)))

    def _insert_identity(self,db,kind,values,action='Initial entry',reason='',disambiguation=''):
        key=super()._insert_identity(db,kind,values,action,reason,disambiguation=disambiguation)
        if kind=='trust' and db.execute("SELECT 1 FROM sqlite_master WHERE name='schedules'").fetchone():
            for position in range(4):self._add_schedule(db,key,'',position)
        return key

    def _add_schedule(self,db,trust,title,position):
        key=uid();stamp=now()
        db.execute('INSERT INTO schedules(id,trust_id,position,title,created_at,modified_at) VALUES(?,?,?,?,?,?)',(key,trust,position,title,stamp,stamp))
        self._schedule_audit(db,key,None,dict(db.execute('SELECT * FROM schedules WHERE id=?',(key,)).fetchone()),'Initial Schedule entry')
        return key

    def add_schedule(self,trust_id,title=''):
        with closing(self.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            position=db.execute('SELECT COALESCE(MAX(position),-1)+1 FROM schedules WHERE trust_id=?',(trust_id,)).fetchone()[0]
            return self._add_schedule(db,trust_id,title.strip(),position)

    def schedules(self,trust_id):
        with closing(self.connect()) as db:
            rows=[dict(r) for r in db.execute("SELECT * FROM schedules WHERE trust_id=? AND active=1 AND deleted_at='' ORDER BY position,id",(trust_id,))]
        for index,row in enumerate(rows,1):row['identifier']=letters(index)
        return rows

    def schedule(self,key):
        with closing(self.connect()) as db:
            raw=db.execute('SELECT * FROM schedules WHERE id=?',(key,)).fetchone()
            if not raw:raise ValueError('Schedule not found.')
            row=dict(raw)
        row['identifier']=next((r['identifier'] for r in self.schedules(row['trust_id']) if r['id']==key),'')
        return row

    def save_schedule(self,trust_id,values,key):
        with closing(self.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE');self._save_schedule(db,trust_id,values,key)
        return key

    def _save_schedule(self,db,trust_id,values,key):
        """Existing title/history rules, reusable inside a combined document save."""
        before=db.execute("SELECT * FROM schedules WHERE id=? AND trust_id=? AND active=1 AND deleted_at=''",(key,trust_id)).fetchone()
        if not before:raise ValueError('Schedule is not in the current view.')
        title=values.get('title',before['title']).strip()
        if title!=before['title']:
            db.execute('UPDATE schedules SET title=?,modified_at=? WHERE id=?',(title,now(),key))
            self._schedule_audit(db,key,dict(before),dict(db.execute('SELECT * FROM schedules WHERE id=?',(key,)).fetchone()),'Schedule title updated')

    def history(self,record_id):
        events=super().history(record_id)
        with closing(self.connect()) as db:events.extend(dict(r) for r in db.execute('SELECT * FROM schedule_history WHERE subject_id=? ORDER BY recorded_at,rowid',(record_id,)))
        return sorted(events,key=lambda r:r['recorded_at'])

    def book_history(self,trust_id):
        events=super().book_history(trust_id)
        with closing(self.connect()) as db:events.extend(dict(r) for r in db.execute('SELECT h.* FROM schedule_history h WHERE h.subject_id IN (SELECT id FROM schedules WHERE trust_id=? UNION SELECT e.id FROM schedule_entries e JOIN schedules s ON s.id=e.schedule_id WHERE s.trust_id=?)',(trust_id,trust_id)))
        return sorted(events,key=lambda r:(r['recorded_at'],str(r['id'])))

    def schedule_entry(self,key):
        with closing(self.connect()) as db:
            row=db.execute('SELECT * FROM schedule_entries WHERE id=?',(key,)).fetchone()
            if not row:raise ValueError('Schedule entry not found.')
            return dict(row)

    @staticmethod
    def _schedule_notes_internal(db,key):
        return bool(db.execute('SELECT 1 FROM schedule_history WHERE subject_id=? AND action=? LIMIT 1',(key,INTERNAL_NOTES_ACTION)).fetchone())

    def schedule_notes_internal(self,key):
        with closing(self.connect()) as db:return self._schedule_notes_internal(db,key)

    def _schedule_target(self,db,kind,key,trust_id,day=None):
        if kind not in TARGETS:raise ValueError('Unsupported record type.')
        raw=db.execute('SELECT * FROM '+TARGETS[kind]+' WHERE id=?',(key,)).fetchone()
        if not raw:raise ValueError('Related record no longer exists.')
        row=dict(raw)
        if kind!='identity' and row['trust_id']!=trust_id:raise ValueError('Choose a record belonging to this trust.')
        if kind=='identity':label=row['name']
        elif kind=='relationship':
            from .ui import display,ROLE_LABELS,ASSOCIATIONS
            identity=self._get(db,row['target_id']);label=identity['name']+' — '+display(row['label'],ASSOCIATIONS if row['relationship_type']=='asset_relationship' else ROLE_LABELS)
        elif kind=='minute':label=('VOID — ' if row['is_void'] else '')+'Minute '+minute_number(row)+' — '+concise(row['subject'])
        elif kind=='resolution':
            parent=dict(db.execute('SELECT * FROM minutes WHERE id=?',(row['minute_id'],)).fetchone())
            label=('VOID — ' if row['is_void'] or parent['is_void'] else '')+'Minute '+minute_number(parent)+' / Resolution '+str(row['local_number'])+' — '+concise(row['text'])
        else:
            label='Exhibit '+self._exhibit(db,trust_id,key)['number']+' — '+concise(row['description'])
            if row['original_name']:label+=' — '+concise(row['original_name'])
        return label

    def schedule_links(self,entry_id,day=None):
        entry=self.schedule_entry(entry_id);trust=self.schedule(entry['schedule_id'])['trust_id']
        with closing(self.connect()) as db:
            result=[]
            for raw in db.execute('SELECT * FROM schedule_links WHERE entry_id=? ORDER BY rowid',(entry_id,)):
                row=dict(raw);kind=next(k for k in TARGETS if row[k+'_id']);target=row[kind+'_id']
                result.append(dict(id=row['id'],kind=kind,target_id=target,label=self._schedule_target(db,kind,target,trust,day),primary=row['id']==entry['primary_link_id']))
            return ordered_links(result)

    def save_schedule_entry(self,schedule_id,values,key=None,links=None,primary=...):
        description=values.get('description');day=values.get('entry_date','').strip()
        if day:
            try:date.fromisoformat(day)
            except ValueError:raise ValueError('Use a valid YYYY-MM-DD date, or leave it blank.')
            if len(day)!=10:raise ValueError('Use YYYY-MM-DD.')
        kind=values.get('entry_kind','record');group_type=values.get('group_type','') if kind=='group' else '';classification=values.get('classification','') if kind=='group' else ''
        if kind not in ('record','group') or (kind=='group' and group_type not in GROUP_TYPES):raise ValueError('Choose existing records or a current classification.')
        with closing(self.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            definition=db.execute("SELECT * FROM schedules WHERE id=? AND active=1 AND deleted_at=''",(schedule_id,)).fetchone()
            if not definition:raise ValueError('Schedule is not in the current view.')
            before=db.execute("SELECT * FROM schedule_entries WHERE id=? AND schedule_id=? AND active=1 AND deleted_at=''",(key,schedule_id)).fetchone() if key else None
            if key and not before:raise ValueError('Entry is not in the current view.')
            if description is None:description=before['description'] if before else ''
            was_internal=self._schedule_notes_internal(db,key) if before else False
            internal=not before or was_internal or bool(values.get('notes_internal',False))
            key=key or uid();stamp=now();old=[dict(r) for r in db.execute('SELECT * FROM schedule_links WHERE entry_id=? ORDER BY rowid',(key,))]
            pairs=[(k,r[k+'_id']) for r in old for k in TARGETS if r[k+'_id']];desired=list(dict.fromkeys(links)) if links is not None else pairs
            old_primary=next(((k,r[k+'_id']) for r in old for k in TARGETS if r[k+'_id'] and r['id']==before['primary_link_id']),None) if before else None
            if primary is ...:primary=old_primary if old_primary in desired else None
            for target_kind,target in desired:self._schedule_target(db,target_kind,target,definition['trust_id'])
            legacy_narrative=before is not None and not internal and bool(entry_notes(dict(description=description,notes=values.get('notes',''))).strip())
            if not description.strip() and not desired and kind=='record' and not legacy_narrative:
                raise ValueError('Enter a Description / Subject, link a record, or use a valid classification. Internal Notes alone are not formal content.')
            if primary is not None and primary not in desired:raise ValueError('The primary subject must be among the entry links.')
            data=dict(description=description,entry_date=day,notes=values.get('notes',''),entry_kind=kind,group_type=group_type,classification=classification)
            previous=dict(before) if before else None
            if previous:previous['link_records']=old
            if before and internal==was_internal and all(before[k]==v for k,v in data.items()) and desired==pairs and primary==old_primary:return key
            if before:db.execute('UPDATE schedule_entries SET '+','.join(k+'=?' for k in data)+',primary_link_id=NULL,modified_at=? WHERE id=?',(*data.values(),stamp,key))
            else:
                position=db.execute('SELECT COALESCE(MAX(position),-1)+1 FROM schedule_entries WHERE schedule_id=?',(schedule_id,)).fetchone()[0]
                db.execute('INSERT INTO schedule_entries(id,schedule_id,position,'+','.join(data)+',created_at,modified_at) VALUES('+','.join('?' for _ in range(len(data)+5))+')',(key,schedule_id,position,*data.values(),stamp,stamp))
            for row in old:
                if next((k,row[k+'_id']) for k in TARGETS if row[k+'_id']) not in desired:db.execute('DELETE FROM schedule_links WHERE id=?',(row['id'],))
            for target_kind,target in (pair for pair in desired if pair not in pairs):db.execute('INSERT INTO schedule_links(id,entry_id,'+target_kind+'_id,created_at) VALUES(?,?,?,?)',(uid(),key,target,stamp))
            # rowid is this table's existing presentation-order mechanism, not its
            # permanent UUID. Reassign only this entry's slots in the transaction.
            current=[dict(r) for r in db.execute('SELECT rowid AS slot,* FROM schedule_links WHERE entry_id=? ORDER BY rowid',(key,))]
            by_pair={next((k,r[k+'_id']) for k in TARGETS if r[k+'_id']):r for r in current}
            if desired!=list(by_pair):
                maximum=db.execute('SELECT COALESCE(MAX(rowid),0) FROM schedule_links').fetchone()[0]
                for i,pair in enumerate(desired):db.execute('UPDATE schedule_links SET rowid=? WHERE id=?',(maximum+i+1,by_pair[pair]['id']))
                for slot,pair in zip([r['slot'] for r in current],desired):db.execute('UPDATE schedule_links SET rowid=? WHERE id=?',(slot,by_pair[pair]['id']))
            if primary is not None:
                link=db.execute('SELECT id FROM schedule_links WHERE entry_id=? AND '+primary[0]+'_id=?',(key,primary[1])).fetchone()
                db.execute('UPDATE schedule_entries SET primary_link_id=? WHERE id=?',(link['id'],key))
            after=dict(db.execute('SELECT * FROM schedule_entries WHERE id=?',(key,)).fetchone());after['link_records']=[dict(r) for r in db.execute('SELECT * FROM schedule_links WHERE entry_id=? ORDER BY rowid',(key,))]
            if internal and not was_internal:
                if previous is not None:previous['notes_internal']=False
                after['notes_internal']=True
                action=INTERNAL_NOTES_ACTION
            else:action='Schedule entry updated' if before else 'Initial Schedule entry'
            self._schedule_audit(db,key,previous,after,action)
            return key

    def _retire_entry(self,db,key,stamp):
        before=dict(db.execute('SELECT * FROM schedule_entries WHERE id=?',(key,)).fetchone())
        before['link_records']=[dict(r) for r in db.execute('SELECT * FROM schedule_links WHERE entry_id=?',(key,))]
        db.execute('UPDATE schedule_entries SET deleted_at=?,primary_link_id=NULL,modified_at=? WHERE id=?',(stamp,stamp,key))
        db.execute('DELETE FROM schedule_links WHERE entry_id=?',(key,))
        self._schedule_audit(db,key,before,dict(db.execute('SELECT * FROM schedule_entries WHERE id=?',(key,)).fetchone()),'Presentation entry deleted; sources retained')

    def move_schedule_entry(self,key,direction):
        if direction not in (-1,1):raise ValueError('Choose Up or Down.')
        with closing(self.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute("SELECT * FROM schedule_entries WHERE id=? AND deleted_at=''",(key,)).fetchone()
            if not row:raise ValueError('Entry is unavailable.')
            entries=[dict(r) for r in db.execute("SELECT * FROM schedule_entries WHERE schedule_id=? AND deleted_at='' ORDER BY position",(row['schedule_id'],))]
            index=next(i for i,r in enumerate(entries) if r['id']==key);other=index+direction
            if other<0 or other>=len(entries):return
            neighbor=entries[other];temporary=db.execute('SELECT COALESCE(MAX(position),0)+1 FROM schedule_entries WHERE schedule_id=?',(row['schedule_id'],)).fetchone()[0]
            db.execute('UPDATE schedule_entries SET position=? WHERE id=?',(temporary,key))
            db.execute('UPDATE schedule_entries SET position=? WHERE id=?',(row['position'],neighbor['id']))
            db.execute('UPDATE schedule_entries SET position=? WHERE id=?',(neighbor['position'],key))
            for before in (dict(row),neighbor):self._schedule_audit(db,before['id'],before,dict(db.execute('SELECT * FROM schedule_entries WHERE id=?',(before['id'],)).fetchone()),'Presentation order changed')

    def reorder_schedule_entries(self,schedule_id,keys):
        """Reorder visible presentation slots atomically, retaining hidden slots."""
        with closing(self.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            rows=[dict(r) for r in db.execute("SELECT * FROM schedule_entries WHERE schedule_id=? AND deleted_at='' ORDER BY position",(schedule_id,))]
            selected=[r for r in rows if r['id'] in keys]
            if len(keys)!=len(set(keys)) or set(keys)!={r['id'] for r in selected}:raise ValueError('Schedule entries changed. Refresh before reordering.')
            if keys==[r['id'] for r in selected]:return
            maximum=db.execute('SELECT COALESCE(MAX(position),0) FROM schedule_entries WHERE schedule_id=?',(schedule_id,)).fetchone()[0]
            for i,key in enumerate(keys):db.execute('UPDATE schedule_entries SET position=? WHERE id=?',(maximum+i+1,key))
            for key,row in zip(keys,selected):db.execute('UPDATE schedule_entries SET position=? WHERE id=?',(row['position'],key))
            for before in selected:
                after=dict(db.execute('SELECT * FROM schedule_entries WHERE id=?',(before['id'],)).fetchone())
                if before!=after:self._schedule_audit(db,before['id'],before,after,'Presentation order changed')

    def delete_schedule_entry(self,key,confirmed=False):
        if not confirmed:raise ValueError('Confirm Delete Entry.')
        with closing(self.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE');row=db.execute('SELECT * FROM schedule_entries WHERE id=?',(key,)).fetchone()
            if not row or row['deleted_at']:raise ValueError('Entry already removed or unavailable.')
            self._retire_entry(db,key,now())

    def delete_schedule(self,key,confirmed=False):
        if not confirmed:raise ValueError('Confirm Delete Schedule.')
        with closing(self.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE');row=db.execute('SELECT * FROM schedules WHERE id=?',(key,)).fetchone()
            if not row or row['deleted_at']:raise ValueError('Schedule already removed or unavailable.')
            stamp=now()
            for entry in db.execute("SELECT id FROM schedule_entries WHERE schedule_id=? AND deleted_at=''",(key,)).fetchall():self._retire_entry(db,entry['id'],stamp)
            db.execute('UPDATE schedules SET deleted_at=?,modified_at=? WHERE id=?',(stamp,stamp,key))
            self._schedule_audit(db,key,dict(row),dict(db.execute('SELECT * FROM schedules WHERE id=?',(key,)).fetchone()),'Schedule removed from current presentation; sources retained')

    @staticmethod
    def _current_relationship(row,identity,day):
        start=row['start_date'] or row['effective_date'];end=row['end_date']
        return bool(identity and identity['active'] and row['active'] and (not start or start<=day) and (not end or day<=end))

    def _qualifies(self,trust,kind,key,day):
        if kind=='identity':
            identity=self.get(key)
            relations=self.relationships(trust_id=trust,target_id=key)
            return bool(identity and identity['active'] and (not relations or any(self._current_relationship(rel,identity,day) for rel in relations)))
        if kind=='relationship':
            rel=self.get(key)
            return bool(rel and rel['trust_id']==trust and self._current_relationship(rel,self.get(rel['target_id']),day))
        with closing(self.connect()) as db:
            if kind=='minute':return bool(db.execute('SELECT 1 FROM minutes WHERE id=? AND trust_id=? AND is_void=0 AND action_date<=?',(key,trust,day)).fetchone())
            if kind=='resolution':return bool(db.execute('SELECT 1 FROM minute_resolutions r JOIN minutes m ON m.id=r.minute_id WHERE r.id=? AND r.trust_id=? AND r.is_void=0 AND m.is_void=0 AND m.action_date<=?',(key,trust,day)).fetchone())
            return bool(db.execute('SELECT 1 FROM exhibits WHERE id=? AND trust_id=?',(key,trust)).fetchone())

    def group_classifications(self,group_type):
        if group_type=='asset_category':return list(CATEGORIES)
        return sorted({r['label'] for r in self.relationships(rel_type=group_type)},key=str.casefold)

    def _group_members(self,trust,entry,day):
        result={};kind='asset_relationship' if entry['group_type']=='asset_category' else entry['group_type']
        for rel in self.relationships(trust_id=trust,rel_type=kind):
            identity=self.get(rel['target_id'])
            if not self._current_relationship(rel,identity,day):continue
            classification=identity.get('category','') if entry['group_type']=='asset_category' else rel['label']
            if entry['classification'] and classification.casefold()!=entry['classification'].casefold():continue
            member=result.setdefault(identity['id'],dict(id=identity['id'],name=identity['name'],roles=[],links=[dict(kind='identity',target_id=identity['id'],label=identity['name'])]))
            if rel['label'] not in member['roles']:member['roles'].append(rel['label'])
            member['links'].append(dict(kind='relationship',target_id=rel['id'],label=identity['name']+' — '+rel['label']))
        return sorted(result.values(),key=lambda r:r['name'].casefold())

    def schedule_view(self,schedule_id,search='',as_of=None):
        definition=self.schedule(schedule_id)
        if definition['deleted_at'] or not definition['active']:return []
        trust=definition['trust_id'];day=as_of or date.today().isoformat();result=[]
        with closing(self.connect()) as db:
            entries=[dict(r) for r in db.execute("SELECT * FROM schedule_entries WHERE schedule_id=? AND active=1 AND deleted_at='' ORDER BY position,id",(schedule_id,))]
            for entry in entries:entry['notes_internal']=self._schedule_notes_internal(db,entry['id'])
        for entry in entries:
            links=self.schedule_links(entry['id'],day);primary=next((r for r in links if r['primary']),None)
            if entry['entry_date'] and entry['entry_date']>day:continue
            if entry['entry_kind']=='record' and not self._entry_current(trust,links,primary,day,entry_notes(entry)):continue
            if entry['entry_kind']=='record' and links:
                links=[r for r in links if self._qualifies(trust,r['kind'],r['target_id'],day)]
                if not links:continue
            members=self._group_members(trust,entry,day) if entry['entry_kind']=='group' else []
            title=('Current '+(entry['classification'] or GROUP_TYPES.get(entry['group_type'],'records'))) if entry['entry_kind']=='group' else '; '.join(link['label'] for link in links)
            notes=entry_notes(entry)
            if not title:title=notes
            legacy=not entry['notes_internal']
            if not legacy:title=entry['description'] or (title if links or entry['entry_kind']=='group' else '')
            relationships='\n'.join(member['name']+' — '+', '.join(member['roles']) for member in members)
            row=dict(id=entry['id'],origin='Group' if entry['entry_kind']=='group' else 'Entry',description=title,relationships=relationships,entry_date=entry['entry_date'],notes=entry['notes'],formal_notes=notes if legacy and (links or entry['entry_kind']=='group') else '',legacy_notes=legacy,status='Current',links=links,members=members,warnings=[])
            if entry['entry_kind']=='group' and not members:row['relationships']='No current matches.'
            if primary and primary['kind']=='identity' and self.get(primary['target_id'])['kind']=='asset':row['warnings']=self.asset_warnings(primary['target_id'])
            for member in members:row['links'].extend(member['links'])
            query=search.casefold().strip()
            if query in ' '.join([title,row['notes'],row['relationships'],*(link['label'] for link in links)]).casefold():result.append(row)
        return result

    def schedule_references(self,kind,key):
        if kind not in TARGETS:return []
        result={}
        # Explicit links remain manageable from their source record even when a
        # primary subject currently excludes the entry from the printed presentation.
        with closing(self.connect()) as db:
            raw=db.execute("SELECT e.*,s.trust_id,s.title FROM schedule_links l JOIN schedule_entries e ON e.id=l.entry_id JOIN schedules s ON s.id=e.schedule_id WHERE l."+kind+"_id=? AND e.active=1 AND e.deleted_at='' AND s.active=1 AND s.deleted_at=''",(key,)).fetchall()
        for original in raw:
            row=dict(original);definition=self.schedule(row['schedule_id']);visible={entry['id']:entry for entry in self.schedule_view(row['schedule_id'])}
            row.update(identifier=definition['identifier'],description=visible[row['id']]['description'] if row['id'] in visible else row['description'] or 'Linked record entry',included=row['id'] in visible)
            result[row['id']]=row
        for trust in self.directory(kind='trust'):
            for definition in self.schedules(trust['id']):
                for row in self.schedule_view(definition['id']):
                    if any((link['kind'],link['target_id'])==(kind,key) for link in row['links']):result[row['id']]={**self.schedule_entry(row['id']),'description':row['description'],'trust_id':trust['id'],'identifier':definition['identifier'],'title':definition['title'],'included':True}
        return list(result.values())

    def _entry_current(self,trust,links,primary,day,notes=''):
        # Explicit relationships and assets carry current-state meaning. All required
        # subjects must qualify; supporting Minutes/Exhibits do not replace them.
        required=[r for r in links if r['kind']=='relationship' or r['kind']=='identity' and self.get(r['target_id'])['kind']=='asset']
        if required:return all(self._qualifies(trust,r['kind'],r['target_id'],day) for r in required)
        # Retain recorded legacy primary evidence without asking users to configure it.
        if primary:return self._qualifies(trust,primary['kind'],primary['target_id'],day)
        entities=[r for r in links if r['kind']=='identity']
        for link in entities:
            relations=self.relationships(trust_id=trust,target_id=link['target_id'])
            if relations and not self._qualifies(trust,'identity',link['target_id'],day):return False
        if not notes and len(links)==1 and links[0]['kind'] in ('minute','resolution'):
            return self._qualifies(trust,links[0]['kind'],links[0]['target_id'],day)
        return True  # Unclear historical combinations retain their content.

    def schedule_candidates(self,trust_id,kind=None,search=''):
        from .ui import relationship_state,display,ROLE_LABELS,ASSOCIATIONS
        kinds=TARGETS if kind is None else (kind,) if kind in TARGETS else ()
        day=date.today().isoformat();result=[]
        with closing(self.connect()) as db:
            for category in kinds:
                query=('SELECT DISTINCT i.id FROM identities i JOIN relationships r ON r.target_id=i.id WHERE r.trust_id=?' if category=='identity' else 'SELECT id FROM '+TARGETS[category]+' WHERE trust_id=?')
                for raw in db.execute(query,(trust_id,)).fetchall():
                    key=raw['id'];row=dict(db.execute('SELECT * FROM '+TARGETS[category]+' WHERE id=?',(key,)).fetchone())
                    label=self._schedule_target(db,category,key,trust_id);classification='';state='recorded';status='Active'
                    record_type=RECORD_CATEGORIES[category]
                    if category in ('identity','relationship'):
                        identity=self._get(db,key if category=='identity' else row['target_id'])
                        relations=self.relationships(trust_id=trust_id,target_id=key) if category=='identity' else [row]
                        current=any(self._current_relationship(r,identity,day) for r in relations)
                        future=any(r['active'] and (r['start_date'] or r['effective_date'] or '')>day for r in relations)
                        state=relationship_state(relations)
                        if not identity['active']:status='Archived';state='advisory'
                        elif current:status='Active' if state!='missing' else 'Active — start date unrecorded'
                        elif future:status='Pending / future';state='advisory'
                        else:status='Historical / inactive';state='advisory'
                        if category=='identity' and identity['kind']=='asset':record_type='Asset';classification=identity.get('category','')
                        else:classification=', '.join(dict.fromkeys(display(r['label'],ASSOCIATIONS if r['relationship_type']=='asset_relationship' else ROLE_LABELS) for r in relations if not current or self._current_relationship(r,identity,day)))
                    elif category in ('minute','resolution') and not self._qualifies(trust_id,category,key,day):status='VOID';state='advisory'
                    elif category=='exhibit':classification=row.get('category','')
                    candidate=dict(kind=category,target_id=key,label=label,record_type=record_type,classification=classification,status=status,state=state)
                    if search.strip().casefold() in ' '.join((label,record_type,classification,status)).casefold():result.append(candidate)
        return sorted(result,key=lambda r:(r['label'].casefold(),r['kind'],r['target_id']))

    def _deletion_report(self,db,record_id):
        report=super()._deletion_report(db,record_id)
        count=db.execute("SELECT COUNT(*) FROM schedule_entries e JOIN schedules s ON s.id=e.schedule_id WHERE s.trust_id=? AND s.deleted_at='' AND e.deleted_at=''",(record_id,)).fetchone()[0]
        if count:report['dependencies'].append('Current Schedule entries belong to this trust. Remove their presentation containers before deleting the trust.')
        count=db.execute('SELECT COUNT(*) FROM schedule_links l LEFT JOIN relationships r ON r.id=l.relationship_id WHERE l.identity_id=? OR l.relationship_id=? OR r.target_id=?',(record_id,record_id,record_id)).fetchone()[0]
        if count:report['dependencies'].append('Schedule entries reference this record. Unlink them or delete the presentation entry; source records will be retained.')
        report['can_delete']=not report['dependencies'];report['review_token']=hashlib.sha256((report['review_token']+json.dumps(report['dependencies'])).encode()).hexdigest()
        return report
