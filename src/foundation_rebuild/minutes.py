# SPDX-License-Identifier: MPL-2.0
"""Trust-local cumulative Minutes. No document generation or legal determinations."""
import hashlib
import json
import re
from contextlib import closing,ExitStack
from datetime import date
from .backend import now, uid

ROLE_LABELS={'trustee':'Trustee','beneficiary':'Beneficiary','settlor/grantor':'Settlor / Grantor',
             'successor trustee':'Successor Trustee','protector':'Protector','custodian':'Custodian',
             'adverse trustee':'Adverse Trustee','custom':'Other',
             'co-trustee':'Co-Trustee','successor protector':'Successor Protector',
             'appointing authority':'Appointing Authority','supervisory authority':'Supervisory Authority',
             'principal':'Principal','agent':'Agent','authorized representative':'Authorized Representative',
             'beneficial interest holder':'Beneficial Interest Holder','secured creditor':'Secured Creditor',
             'authorized account signatory':'Authorized Account Signatory'}

MINUTE_FIELDS=('action_date','time','location','subject','business','notes','is_void','void_reason')
LEDGER_TABLES={'minute_sequences','minute_record_ids','minutes','minute_resolutions','minute_participants','minute_history'}


def minutes_schema(db):
    """Additive DDL, executed inside the existing backed-up migration transaction."""
    statements=[
        """CREATE TABLE IF NOT EXISTS minute_record_ids(
            id TEXT PRIMARY KEY NOT NULL, record_type TEXT NOT NULL
            CHECK(record_type IN ('minute','resolution','participation')))""",
        """CREATE TABLE IF NOT EXISTS minute_sequences(
            trust_id TEXT PRIMARY KEY REFERENCES identities(id) ON DELETE RESTRICT,
            abbreviation TEXT NOT NULL DEFAULT '',
            next_minute INTEGER NOT NULL DEFAULT 1 CHECK(next_minute>0),
            next_resolution INTEGER NOT NULL DEFAULT 1 CHECK(next_resolution>0))""",
        """CREATE TABLE IF NOT EXISTS minutes(
            id TEXT PRIMARY KEY REFERENCES minute_record_ids(id) ON DELETE RESTRICT,
            trust_id TEXT NOT NULL REFERENCES identities(id) ON DELETE RESTRICT,
            sequence INTEGER NOT NULL CHECK(sequence>0), abbreviation TEXT NOT NULL DEFAULT '',
            action_date TEXT NOT NULL CHECK(length(action_date)=10),
            time TEXT NOT NULL DEFAULT '', location TEXT NOT NULL DEFAULT '', subject TEXT NOT NULL DEFAULT '',
            business TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
            is_void INTEGER NOT NULL DEFAULT 0 CHECK(is_void IN (0,1)), void_reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL, modified_at TEXT NOT NULL, UNIQUE(trust_id,sequence))""",
        """CREATE TABLE IF NOT EXISTS minute_resolutions(
            id TEXT PRIMARY KEY REFERENCES minute_record_ids(id) ON DELETE RESTRICT,
            trust_id TEXT NOT NULL REFERENCES identities(id) ON DELETE RESTRICT,
            minute_id TEXT NOT NULL REFERENCES minutes(id) ON DELETE RESTRICT,
            number INTEGER NOT NULL CHECK(number>0), text TEXT NOT NULL DEFAULT '',
            is_void INTEGER NOT NULL DEFAULT 0 CHECK(is_void IN (0,1)), void_reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL, modified_at TEXT NOT NULL, UNIQUE(trust_id,number))""",
        """CREATE TABLE IF NOT EXISTS minute_participants(
            id TEXT PRIMARY KEY REFERENCES minute_record_ids(id) ON DELETE RESTRICT,
            minute_id TEXT NOT NULL REFERENCES minutes(id) ON DELETE RESTRICT,
            entity_id TEXT NOT NULL REFERENCES identities(id) ON DELETE RESTRICT,
            kind TEXT NOT NULL CHECK(kind IN ('attendee','signatory')), capacity TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL, UNIQUE(minute_id,entity_id,kind))""",
        """CREATE TABLE IF NOT EXISTS minute_history(
            id TEXT PRIMARY KEY NOT NULL, minute_id TEXT NOT NULL REFERENCES minutes(id) ON DELETE RESTRICT,
            recorded_at TEXT NOT NULL, action TEXT NOT NULL, before_json TEXT, after_json TEXT NOT NULL)""",
        'CREATE INDEX IF NOT EXISTS ix_minute_resolutions_parent ON minute_resolutions(minute_id)',
        'CREATE INDEX IF NOT EXISTS ix_minute_participants_entity ON minute_participants(entity_id)',
        'CREATE INDEX IF NOT EXISTS ix_minute_history_parent ON minute_history(minute_id)',
        """CREATE TRIGGER IF NOT EXISTS minute_trust_type BEFORE INSERT ON minutes
            WHEN (SELECT kind FROM identities WHERE id=NEW.trust_id) IS NOT 'trust'
            OR (SELECT record_type FROM minute_record_ids WHERE id=NEW.id) IS NOT 'minute'
            BEGIN SELECT RAISE(ABORT,'Choose a trust and a reserved Minute identity'); END""",
        """CREATE TRIGGER IF NOT EXISTS minute_sequence_trust BEFORE INSERT ON minute_sequences
            WHEN (SELECT kind FROM identities WHERE id=NEW.trust_id) IS NOT 'trust'
            BEGIN SELECT RAISE(ABORT,'Minute sequences belong to trusts'); END""",
        """CREATE TRIGGER IF NOT EXISTS minute_sequence_no_rewind BEFORE UPDATE ON minute_sequences
            WHEN NEW.trust_id!=OLD.trust_id OR NEW.next_minute<OLD.next_minute OR NEW.next_resolution<OLD.next_resolution
            BEGIN SELECT RAISE(ABORT,'Assigned numbers cannot be recycled'); END""",
        """CREATE TRIGGER IF NOT EXISTS resolution_parent BEFORE INSERT ON minute_resolutions
            WHEN (SELECT trust_id FROM minutes WHERE id=NEW.minute_id) IS NOT NEW.trust_id
            OR (SELECT record_type FROM minute_record_ids WHERE id=NEW.id) IS NOT 'resolution'
            BEGIN SELECT RAISE(ABORT,'Resolution and Minute must belong to the same trust'); END""",
        """CREATE TRIGGER IF NOT EXISTS participant_identity BEFORE INSERT ON minute_participants
            WHEN (SELECT kind FROM identities WHERE id=NEW.entity_id) NOT IN ('person','organization','trust')
            OR (NEW.kind='signatory' AND (SELECT kind FROM identities WHERE id=NEW.entity_id) IS NOT 'person')
            OR (SELECT record_type FROM minute_record_ids WHERE id=NEW.id) IS NOT 'participation'
            BEGIN SELECT RAISE(ABORT,'Choose a registry entity; signatories are selected people'); END""",
        """CREATE TRIGGER IF NOT EXISTS minute_uuid_namespace BEFORE INSERT ON minute_record_ids
            WHEN EXISTS(SELECT 1 FROM records WHERE id=NEW.id) OR EXISTS(SELECT 1 FROM tax_identifiers WHERE id=NEW.id)
            BEGIN SELECT RAISE(ABORT,'A permanent identifier is already reserved'); END""",
    ]
    for statement in statements: db.execute(statement)
    for table in ('records','tax_identifiers'):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS minutes_uuid_{table} BEFORE INSERT ON {table}
            WHEN EXISTS(SELECT 1 FROM minute_record_ids WHERE id=NEW.id)
            BEGIN SELECT RAISE(ABORT,'A permanent identifier is already reserved'); END""")
    fixed={'minutes':'id,trust_id,sequence,abbreviation,created_at',
           'minute_resolutions':'id,trust_id,minute_id,number,created_at',
           'minute_participants':'id,minute_id,entity_id,kind,created_at'}
    for table,fields in fixed.items():
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS fixed_{table}_identity BEFORE UPDATE OF {fields} ON {table}
            BEGIN SELECT RAISE(ABORT,'Permanent Minute identities and numbers cannot change'); END""")
    for table in ('minute_record_ids','minute_sequences','minutes','minute_resolutions','minute_history'):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS retain_{table} BEFORE DELETE ON {table}
            BEGIN SELECT RAISE(ABORT,'Retain the ledger and use VOID instead of deleting'); END""")
    for table in ('minute_record_ids','minute_history'):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS immutable_{table} BEFORE UPDATE ON {table}
            BEGIN SELECT RAISE(ABORT,'Ledger identifiers and recorded history are permanent'); END""")


def minute_number(row):
    return f"{row['sequence']:03d}"+('-'+row['abbreviation'] if row['abbreviation'] else '')


def minute_notes(row):
    """Present legacy business text without migration or repeated concatenation."""
    business=row.get('business',''); notes=row.get('notes','')
    if not business or business in notes: return notes
    return business+('\n\n'+notes if notes else '')


def participant_capacities(registry,trust_id,entity_id,action_date):
    """Suggest entered roles applicable on this action date, never authority."""
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',action_date): return []
    try: date.fromisoformat(action_date)
    except ValueError: return []
    roles={}
    for row in registry.relationships(trust_id=trust_id,target_id=entity_id,rel_type='role'):
        start=row.get('start_date') or row.get('effective_date') or ''
        end=row.get('end_date') or ''
        if row['active'] and (not start or start<=action_date) and (not end or action_date<=end):
            label=row['label'].strip()
            if label: roles.setdefault(label.casefold(),label)
    return sorted(roles.values(),key=str.casefold)


def relationship_title(row):
    """Keep title/optional description in the existing historical text field."""
    return row.get('capacity','').partition(' — ')


def relationship_text(title,description=''):
    return title+(' — '+description if description else '')


def participant_description(row):
    title,_,description=relationship_title(row)
    value=' — '.join(value for value in (title,description) if value)
    if row.get('represented_id'): value+=(' — ' if value else '')+'Signing on behalf of '+row['represented_name']+' — '+row['represented_capacity']
    return value


def _text(value):
    if not isinstance(value,str): raise ValueError('Use text for Minute information.')
    return value


def _void(value):
    if value not in (0,1,False,True): raise ValueError('Choose Active or VOID.')
    return int(value)


class MinutesOperations:
    @staticmethod
    def _minute_trust(db,trust_id):
        row=db.execute('SELECT kind FROM identities WHERE id=?',(trust_id,)).fetchone()
        if not row or row['kind']!='trust': raise ValueError('Select an existing trust.')

    @staticmethod
    def _ledger_id(db,kind):
        value=uid(); db.execute('INSERT INTO minute_record_ids VALUES(?,?)',(value,kind)); return value

    def minute_settings(self,trust_id):
        with closing(self.connect()) as db:
            self._minute_trust(db,trust_id)
            row=db.execute('SELECT * FROM minute_sequences WHERE trust_id=?',(trust_id,)).fetchone()
            return dict(row) if row else dict(trust_id=trust_id,abbreviation='',next_minute=1,next_resolution=1)

    @staticmethod
    def _minute_snapshot(db,trust_id,minute_id,participant_order=None):
        raw=db.execute('SELECT * FROM minutes WHERE id=? AND trust_id=?',(minute_id,trust_id)).fetchone()
        if not raw: raise ValueError('This Minute is unavailable in the selected trust.')
        result=dict(raw); result['number']=minute_number(result)
        result['resolutions']=[dict(r,legacy_number=r['number'],number=r['local_number']) for r in db.execute('SELECT * FROM minute_resolutions WHERE minute_id=? ORDER BY local_number',(minute_id,))]
        result['participants']=[dict(r) for r in db.execute('''SELECT p.*,i.name,i.kind AS entity_kind FROM minute_participants p
            JOIN identities i ON i.id=p.entity_id WHERE p.minute_id=? ORDER BY p.created_at,p.id''',(minute_id,))]
        # Existing audited snapshots preserve presentation order without changing
        # immutable participant identities/timestamps or adding a schema migration.
        if participant_order is None:
            saved=db.execute("SELECT after_json FROM minute_history WHERE minute_id=? AND action IN ('Initial entry','Updated Minute') ORDER BY recorded_at DESC,rowid DESC LIMIT 1",(minute_id,)).fetchone()
            participant_order=[r['id'] for r in json.loads(saved[0]).get('participants',[])] if saved else []
        ranks={key:index for index,key in enumerate(participant_order)}
        result['participants'].sort(key=lambda r:ranks.get(r['id'],len(ranks)))
        return result

    def get_minute(self,trust_id,minute_id):
        with closing(self.connect()) as db: return self._minute_snapshot(db,trust_id,minute_id)

    def next_resolution_number(self,trust_id,minute_id=None):
        with closing(self.connect()) as db:
            self._minute_trust(db,trust_id)
            if not minute_id: return 1
            self._minute_snapshot(db,trust_id,minute_id)
            return self._next_local_resolution(db,minute_id)

    @staticmethod
    def _next_local_resolution(db,minute_id):
        live=db.execute('SELECT COALESCE(MAX(local_number),0) FROM minute_resolutions WHERE minute_id=?',(minute_id,)).fetchone()[0]
        removed=db.execute("SELECT COALESCE(MAX(CAST(number AS INTEGER)),0) FROM record_removals WHERE record_type='resolution' AND parent_id=?",(minute_id,)).fetchone()[0]
        return max(live,removed)+1

    def resolution_number_mapping(self):
        with closing(self.connect()) as db:
            return [dict(r,minute_number=minute_number(r)) for r in db.execute('''SELECT r.id AS resolution_id,r.trust_id,r.minute_id,
                m.sequence,m.abbreviation,r.number AS legacy_number,r.local_number,r.is_void
                FROM minute_resolutions r JOIN minutes m ON m.id=r.minute_id ORDER BY r.trust_id,m.sequence,r.local_number''')]

    def find_resolutions(self,trust_id,search=''):
        if not trust_id: return []
        query=search.casefold().strip(); results=[]
        with closing(self.connect()) as db:
            self._minute_trust(db,trust_id)
            for raw in db.execute('''SELECT r.*,m.sequence,m.abbreviation,m.action_date,m.subject,
                m.is_void AS minute_is_void,m.void_reason AS minute_void_reason
                FROM minute_resolutions r JOIN minutes m ON m.id=r.minute_id
                WHERE m.trust_id=? ORDER BY m.sequence,r.local_number''',(trust_id,)):
                row=dict(raw); row['minute_number']=minute_number(row); row['legacy_number']=row['number']; row['number']=row['local_number']
                row['status']='VOID' if row['is_void'] or row['minute_is_void'] else 'Active'
                words=' '.join(str(row[k]) for k in ('text','number','minute_number','subject','action_date','status','void_reason','minute_void_reason'))
                if not query or query in words.casefold(): results.append(row)
        return results

    def minutes_for_trust(self,trust_id,search=''):
        if not trust_id: return []
        with closing(self.connect()) as db:
            self._minute_trust(db,trust_id)
            rows=[dict(r) for r in db.execute('SELECT * FROM minutes WHERE trust_id=? ORDER BY sequence',(trust_id,))]
            result=[]; query=search.casefold().strip()
            for row in rows:
                row['number']=minute_number(row)
                words=' '.join(str(row[key]) for key in ('number','action_date','subject','business','notes','time','location'))
                words+=' VOID' if row['is_void'] else ' Active'
                if query:
                    words+=' '+' '.join(r[0] for r in db.execute('SELECT text FROM minute_resolutions WHERE minute_id=?',(row['id'],)))
                    words+=' '+' '.join(r[0]+' '+r[1] for r in db.execute('''SELECT i.name,p.capacity FROM minute_participants p
                        JOIN identities i ON i.id=p.entity_id WHERE p.minute_id=?''',(row['id'],)))
                if not query or query in words.casefold(): result.append(row)
            return result

    @staticmethod
    def _minute_history(db,minute_id,before,after,action):
        if before==after: return
        db.execute('INSERT INTO minute_history VALUES(?,?,?,?,?,?)',
            (uid(),minute_id,now(),action,json.dumps(before,ensure_ascii=False) if before else None,json.dumps(after,ensure_ascii=False)))

    def minute_history(self,trust_id,minute_id):
        with closing(self.connect()) as db:
            self._minute_snapshot(db,trust_id,minute_id)
            return [dict(r) for r in db.execute('SELECT * FROM minute_history WHERE minute_id=? ORDER BY recorded_at,rowid',(minute_id,))]

    def save_minute(self,trust_id,values,resolutions=None,participants=None,minute_id=None,abbreviation=None,*,related_assets=None,related_base=None,staged_exhibits=(),composition=None):
        if composition is not None:
            from .runtime_paths import development_composer_enabled
            if not development_composer_enabled(self) or not getattr(self,'session',None) or self.session.closed:raise ValueError('Minute Composer requires an active marked development session.')
            from composer_prototype.model import validate
            validate(composition['doc'])
        if set(values)-set(MINUTE_FIELDS): raise ValueError('Unknown Minute fields.')
        with ExitStack() as compensation, closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE'); self._minute_trust(db,trust_id)
            before=self._minute_snapshot(db,trust_id,minute_id) if minute_id else None
            data={key:('' if key!='is_void' else 0) for key in MINUTE_FIELDS}
            if before: data.update({key:before[key] for key in MINUTE_FIELDS})
            data.update(values)
            for key in MINUTE_FIELDS:
                data[key]=_void(data[key]) if key=='is_void' else _text(data[key])
            try:
                if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',data['action_date']): raise ValueError()
                date.fromisoformat(data['action_date'])
            except ValueError: raise ValueError('Enter a Date of Action using YYYY-MM-DD.') from None
            db.execute('INSERT OR IGNORE INTO minute_sequences(trust_id) VALUES(?)',(trust_id,))
            if abbreviation is not None:
                abbreviation=_text(abbreviation).strip()
                if len(abbreviation)>40 or '\n' in abbreviation or '\r' in abbreviation:
                    raise ValueError('Use a number suffix of up to 40 characters, or leave it blank.')
                db.execute('UPDATE minute_sequences SET abbreviation=? WHERE trust_id=?',(abbreviation,trust_id))
            sequence=dict(db.execute('SELECT * FROM minute_sequences WHERE trust_id=?',(trust_id,)).fetchone())
            stamp=now()
            if not before:
                minute_id=self._ledger_id(db,'minute')
                db.execute('''INSERT INTO minutes(id,trust_id,sequence,abbreviation,action_date,time,location,subject,business,notes,is_void,void_reason,created_at,modified_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',(minute_id,trust_id,sequence['next_minute'],sequence['abbreviation'],*(data[k] for k in MINUTE_FIELDS),stamp,stamp))
                db.execute('UPDATE minute_sequences SET next_minute=next_minute+1 WHERE trust_id=?',(trust_id,))
            else:
                if any(data[k]!=before[k] for k in MINUTE_FIELDS):
                    db.execute('UPDATE minutes SET '+','.join(k+'=?' for k in MINUTE_FIELDS)+',modified_at=? WHERE id=?',(*(data[k] for k in MINUTE_FIELDS),stamp,minute_id))
            old_res={r['id']:r for r in before['resolutions']} if before else {}
            items=resolutions if resolutions is not None else list(old_res.values())
            if {r.get('id') for r in items if r.get('id')}!=set(old_res):
                raise ValueError('Saved resolutions changed or belong to another Minute. Reopen the Minute; no records were changed.')
            seen=set()
            for item in items:
                key=item.get('id'); old=old_res.get(key)
                if key in seen: raise ValueError('A resolution is listed twice.')
                if key: seen.add(key)
                body=_text(item.get('text','')); is_void=_void(item.get('is_void',0)); reason=_text(item.get('void_reason',''))
                if old:
                    if item.get('number',old['number'])!=old['number'] or item.get('created_at',old['created_at'])!=old['created_at']:
                        raise ValueError('Assigned resolution numbers and creation dates cannot be changed.')
                    if (body,is_void,reason)!=(old['text'],old['is_void'],old['void_reason']):
                        db.execute('UPDATE minute_resolutions SET text=?,is_void=?,void_reason=?,modified_at=? WHERE id=?',(body,is_void,reason,stamp,key))
                else:
                    if item.get('number') is not None: raise ValueError('New resolution numbers are assigned on Save.')
                    key=self._ledger_id(db,'resolution')
                    number=db.execute('SELECT next_resolution FROM minute_sequences WHERE trust_id=?',(trust_id,)).fetchone()[0]
                    local=self._next_local_resolution(db,minute_id)
                    db.execute('INSERT INTO minute_resolutions(id,trust_id,minute_id,number,text,is_void,void_reason,created_at,modified_at,local_number) VALUES(?,?,?,?,?,?,?,?,?,?)',(key,trust_id,minute_id,number,body,is_void,reason,stamp,stamp,local))
                    db.execute('UPDATE minute_sequences SET next_resolution=next_resolution+1 WHERE trust_id=?',(trust_id,))
            old_people={r['id']:r for r in before['participants']} if before else {}
            items=participants if participants is not None else list(old_people.values())
            retained=set(); combinations=set();participant_order=[]
            by_entity={(r['entity_id'],r['kind'],r.get('represented_id') or None):r for r in old_people.values()}
            # Removed contexts must not hold a unique slot while an explicitly
            # retained participation changes its represented organization.
            keep={item.get('id') or (by_entity.get((item.get('entity_id'),item.get('kind'),item.get('represented_id') or None)) or {}).get('id') for item in items}
            for key in set(old_people)-keep:db.execute('DELETE FROM minute_participants WHERE id=?',(key,))
            for item in items:
                entity=item.get('entity_id'); kind=item.get('kind'); capacity=_text(item.get('capacity',''))
                if kind not in ('attendee','signatory'): raise ValueError('Choose Attendee or Signatory.')
                identity=db.execute('SELECT kind FROM identities WHERE id=?',(entity,)).fetchone()
                if not identity or identity[0] not in ('person','organization','trust') or kind=='signatory' and identity[0] not in ('person','organization'):
                    raise ValueError('Choose an existing entity for attendance, or a person or organization as signatory.')
                represented=item.get('represented_id') or None
                represented_name=_text(item.get('represented_name',''))
                represented_capacity=_text(item.get('represented_capacity',''))
                if represented:
                    org=self._get(db,represented)
                    if kind!='signatory' or identity[0]!='person' or not org or org.get('kind')!='organization': raise ValueError('Select an existing organization for a personal signatory.')
                    # Existing snapshots are retained, even after a later appointment change.
                    previous=old_people.get(item.get('id')) or by_entity.get((entity,kind,represented))
                    if not previous or represented!=previous.get('represented_id'):
                        represented_name=org['name']
                        if 'represented_capacity' not in item:
                            roles=participant_capacities(self,trust_id,represented,data['action_date'])
                            represented_capacity=', '.join(dict.fromkeys(ROLE_LABELS.get(r,r) for r in roles))
                    # Explicit participation records a capacity; it never establishes authority.
                else: represented_name=''; represented_capacity=''
                pair=(entity,kind,represented)
                if pair in combinations: raise ValueError('This identity is already selected in that list.')
                combinations.add(pair)
                old=old_people.get(item.get('id')) if item.get('id') else by_entity.get(pair)
                if item.get('id') and not old or old and (old['entity_id'],old['kind'])!=pair[:2]:
                    raise ValueError('A participant belongs to another Minute or identity. Remove and add the selection instead.')
                if old:
                    if old['id'] in retained:raise ValueError('A participation is listed twice. Each signing capacity needs its own participation identity.')
                    participant_order.append(old['id'])
                    retained.add(old['id'])
                    db.execute('UPDATE minute_participants SET capacity=?,represented_id=?,represented_name=?,represented_capacity=? WHERE id=?',(capacity,represented,represented_name,represented_capacity,old['id']))
                else:
                    key=self._ledger_id(db,'participation'); retained.add(key)
                    participant_order.append(key)
                    db.execute('INSERT INTO minute_participants(id,minute_id,entity_id,kind,capacity,created_at,represented_id,represented_name,represented_capacity) VALUES(?,?,?,?,?,?,?,?,?)',(key,minute_id,entity,kind,capacity,stamp,represented,represented_name,represented_capacity))
            for key in set(old_people)-retained: db.execute('DELETE FROM minute_participants WHERE id=?',(key,))
            after=self._minute_snapshot(db,trust_id,minute_id,participant_order)
            if before and before!=after:
                db.execute('UPDATE minutes SET modified_at=? WHERE id=?',(stamp,minute_id))
                after=self._minute_snapshot(db,trust_id,minute_id,participant_order)
            self._add_staged_exhibits(db,'minute',minute_id,staged_exhibits)
            if related_assets is not None:self._save_asset_minutes(db,'minute',minute_id,related_assets,related_base)
            self._minute_history(db,minute_id,before,after,'Initial entry' if before is None else 'Updated Minute')
            if composition is not None:
                from .demo_minute_composer import publish
                publish(self,db,trust_id,minute_id,composition,after,compensation)
                db.commit();compensation.pop_all()
            return minute_id

    def set_minute_void(self,trust_id,minute_id,is_void,reason=''):
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE'); before=self._minute_snapshot(db,trust_id,minute_id)
            is_void=_void(is_void); reason=_text(reason)
            if (is_void,reason)==(before['is_void'],before['void_reason']): return
            db.execute('UPDATE minutes SET is_void=?,void_reason=?,modified_at=? WHERE id=?',(is_void,reason,now(),minute_id))
            self._minute_history(db,minute_id,before,self._minute_snapshot(db,trust_id,minute_id),'VOID Minute' if is_void else 'Restored Minute')

    def _deletion_report(self,db,record_id):
        report=super()._deletion_report(db,record_id)
        count=db.execute('SELECT COUNT(*) FROM minutes WHERE trust_id=?',(record_id,)).fetchone()[0]
        if count: report['dependencies'].append(f'Minutes ledger: {count} Minute(s) retain this trust, including VOID entries. Keep the trust record to preserve its ledger.')
        count=db.execute('SELECT COUNT(DISTINCT minute_id) FROM minute_participants WHERE entity_id=?',(record_id,)).fetchone()[0]
        if count: report['dependencies'].append(f'Minutes ledger: this entity is selected as attendee or signatory in {count} Minute(s). Edit those selections before deleting the entity.')
        count=db.execute('SELECT COUNT(DISTINCT minute_id) FROM minute_participants WHERE represented_id=?',(record_id,)).fetchone()[0]
        if count: report['dependencies'].append(f'Minutes ledger: this organization is represented by a signatory in {count} Minute(s). Retain or correct the historical reference.')
        report['can_delete']=not report['dependencies']
        report['review_token']=hashlib.sha256((report['review_token']+json.dumps(report['dependencies'])).encode()).hexdigest()
        return report


def signing_schema(db):
    """Schema 18: preserve participation UUIDs; permit explicit signing contexts.

    Runs in Store's backed-up exclusive migration transaction. No source identity,
    historical snapshot, or ledger entry is rewritten.
    """
    definition=db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='minute_participants'").fetchone()[0]
    if 'UNIQUE(minute_id,entity_id,kind)' in definition:
        before=[tuple(r) for r in db.execute('SELECT * FROM minute_participants ORDER BY id')]
        columns=[r[1] for r in db.execute('PRAGMA table_info(minute_participants)')]
        triggers=[r[0] for r in db.execute("SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='minute_participants' AND name NOT IN ('participant_identity','representative_INSERT','representative_UPDATE')")]
        indexes=[r[0] for r in db.execute("SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name='minute_participants' AND sql IS NOT NULL")]
        sql=definition.replace('minute_participants','signing_participants',1).replace(', UNIQUE(minute_id,entity_id,kind)','')
        db.execute(sql)
        names=','.join('"'+name+'"' for name in columns)
        db.execute('INSERT INTO signing_participants ('+names+') SELECT '+names+' FROM minute_participants')
        db.execute('DROP TABLE minute_participants')
        db.execute('ALTER TABLE signing_participants RENAME TO minute_participants')
        for statement in [*indexes,*triggers]:db.execute(statement)
        if before!=[tuple(r) for r in db.execute('SELECT * FROM minute_participants ORDER BY id')]:raise ValueError('Participation preservation failed; migration rolled back.')
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS unique_participation_context ON minute_participants(minute_id,entity_id,kind,coalesce(represented_id,''))")
    db.execute('DROP TRIGGER IF EXISTS participant_identity')
    db.execute("""CREATE TRIGGER participant_identity BEFORE INSERT ON minute_participants
        WHEN (SELECT kind FROM identities WHERE id=NEW.entity_id) NOT IN ('person','organization','trust')
        OR (NEW.kind='signatory' AND (SELECT kind FROM identities WHERE id=NEW.entity_id) NOT IN ('person','organization'))
        OR (SELECT record_type FROM minute_record_ids WHERE id=NEW.id) IS NOT 'participation'
        BEGIN SELECT RAISE(ABORT,'Choose a registry entity; signatories are people or organizations'); END""")
    for action in ('INSERT','UPDATE'):
        db.execute('DROP TRIGGER IF EXISTS representative_'+action)
        db.execute(f"""CREATE TRIGGER representative_{action} BEFORE {action} ON minute_participants
            WHEN (NEW.represented_id IS NOT NULL AND (NEW.kind!='signatory' OR (SELECT kind FROM identities WHERE id=NEW.entity_id) IS NOT 'person' OR (SELECT kind FROM identities WHERE id=NEW.represented_id) IS NOT 'organization'))
            OR (NEW.represented_id IS NULL AND (NEW.represented_name!='' OR NEW.represented_capacity!=''))
            BEGIN SELECT RAISE(ABORT,'Choose an organization represented by a personal signatory'); END""")
    if db.execute('PRAGMA foreign_key_check').fetchall() or db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('Signing migration verification failed; changes rolled back.')


def signing_parties(participants):
    """One block for a represented organization; independent personal rows remain."""
    represented={p.get('represented_id') for p in participants if p['kind']=='signatory' and p.get('represented_id')}
    return [p for p in participants if p['kind']=='signatory' and not (p['entity_id'] in represented)]
