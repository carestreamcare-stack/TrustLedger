# SPDX-License-Identifier: MPL-2.0
# Reused v0.2.3 storage, isolated for Foundation Rebuild Milestone 1.
# Schema 6 permits complete text TINs and redacts dedicated tax snapshots.
"""TrustLedger 0.2.3 foundation: authoritative UUID identities and relationships.
Legacy tables are frozen in place. Never instantiate this store just to inspect a DB.
"""
import json
import hashlib
import re
import sqlite3
import uuid
from contextlib import closing
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

DB_FILE = Path.home() / 'Documents' / 'TrustLedger' / 'trustledger.sqlite3'
SCHEMA_VERSION = 19  # descriptive fiduciary relationship details
KINDS = ('person', 'organization', 'trust', 'asset')
CATEGORIES = ('real estate', 'bank', 'cash', 'vehicle', 'crypto', 'other')
ROLES = ('settlor/grantor', 'trustee', 'successor trustee', 'protector', 'beneficiary', 'adverse trustee', 'custodian', 'custom')
DATES = ('event_date', 'effective_date', 'execution_date')
DETAILS = {
    'person': ('entity_type',),
    'organization': ('entity_type',),
    'trust': ('formation_date', 'jurisdiction', *DATES),
    'asset': ('category', 'identifier', 'description', 'estimated_value', 'currency', 'value_date'),
}
CONTINUITY_FIELDS = ('continuity_state', 'succession_priority', 'activation_condition')
CONTINUITY_STATES = ('Designated', 'Conditional', 'Suspended')


def continuity_schema(db):
    existing = {row[1] for row in db.execute('PRAGMA table_info(relationships)')}
    for field in CONTINUITY_FIELDS:
        if field not in existing:
            db.execute(f"ALTER TABLE relationships ADD COLUMN {field} TEXT NOT NULL DEFAULT ''")


def relationship_changes(values, previous=None):
    data = dict(values)
    state = data.get('continuity_state', (previous or {}).get('continuity_state', ''))
    if state not in ('', *CONTINUITY_STATES):
        raise ValueError('Choose a valid relationship status.')
    if previous and previous.get('continuity_state') and not state:
        raise ValueError('Record a separate dated active appointment to retain this relationship history.')
    priority = str(data.get('succession_priority', '')).strip()
    if priority and (not re.fullmatch(r'[0-9]{1,9}', priority) or int(priority) == 0):
        raise ValueError('Succession priority must be a positive whole number (up to nine digits).')
    if 'succession_priority' in data:
        data['succession_priority'] = str(int(priority)) if priority else ''
    if state:
        data['active'] = 0
    return data


REL_FIELDS = ('trust_id', 'target_id', 'label', 'start_date', 'end_date', *DATES,
              'title_status', 'supporting_reference', 'acquisition_date', 'cost_basis', 'currency', 'notes', 'active', *CONTINUITY_FIELDS)
LEGACY = ('trusts', 'people', 'roles', 'assets', 'history')
TIN_TYPES = ('EIN', 'SSN', 'ITIN', 'Other')
TIN_FIELDS = ('identifier_type', 'identifier_value', 'other_type', 'issuing_authority',
              'issuance_date', 'document_reference', 'active')


def masked_tin(identifier_type, value):
    """For headings/lists/history; masking is display protection, not encryption."""
    return '[hidden]'


def private_snapshot(value):
    if isinstance(value,dict):
        return {key:('[redacted]' if key=='identifier_value' else private_snapshot(item)) for key,item in value.items()}
    if isinstance(value,list): return [private_snapshot(item) for item in value]
    return value



def now():
    return datetime.now(timezone.utc).isoformat()


def uid():
    return str(uuid.uuid4())


class DeletionBlocked(ValueError):
    def __init__(self, dependencies):
        self.dependencies=dependencies
        super().__init__('Deletion is unsafe: '+'; '.join(dependencies))


class DeletionReviewChanged(ValueError):
    pass


class Store:
    def __init__(self, path=DB_FILE):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.migration_backup = None
        self.initialize()

    def connect(self):
        session=getattr(self,'session',None)
        if session is not None:
            from .session_recovery import SessionConnection
            db=sqlite3.connect(self.path,factory=SessionConnection)
            db.session=session
            session.connections+=1
        else:db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA synchronous=FULL')
        return db

    def backup(self, destination=None):
        if destination is None:
            folder = self.path.parent / 'backups'
            folder.mkdir(parents=True, exist_ok=True)
            destination = folder / ('trustledger-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.sqlite3')
        destination = Path(destination)
        # Reserve exclusively: neither existing backups nor the live DB can be overwritten.
        with destination.open('xb'):
            pass
        try:
            with closing(self.connect()) as source, closing(sqlite3.connect(destination)) as target:
                source.backup(target)
                if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise ValueError('Backup integrity check failed.')
        except Exception:
            destination.unlink(missing_ok=True)
            raise
        return destination

    def backup_for_migration(self):
        return self.backup()

    def initialize(self):
        existing = self.path.exists()
        with closing(self.connect()) as db:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version > SCHEMA_VERSION:
                raise ValueError('Database belongs to a newer TrustLedger version.')
            if version == SCHEMA_VERSION:
                return
            if version in (5,6,7,8,9,10,11,12,13,14,15,16,17,18):
                tables=None
            else:
                tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if version not in (0, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18) or (version in (0, 2) and tables and 'trusts' not in tables):
                raise ValueError('Unrecognized legacy database; migration stopped.')
        if existing:
            self.migration_backup = self.backup_for_migration()
        with closing(self.connect()) as db, db:
            db.execute('BEGIN EXCLUSIVE')
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version == SCHEMA_VERSION:
                return
            if version in (17, 18):
                if version == 17:
                    from .minutes import signing_schema
                    signing_schema(db)
                continuity_schema(db)
                db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
                return
            if version in (11,12,13,14,15,16):
                from .schedules import schedules_schema
                schedules_schema(db)
                from .record_refinement import refinement_schema
                self._exhibit_migration_sources=refinement_schema(db)
                if db.execute('PRAGMA foreign_key_check').fetchall() or db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':
                    raise ValueError('Schedule migration verification failed; changes rolled back.')
                from .asset_minutes import schema as asset_minutes_schema
                asset_minutes_schema(db)
                from .minutes import signing_schema
                signing_schema(db)
                continuity_schema(db)
                db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
                return
            if version in (5,6,7,8,9,10):
                if version==5: self._upgrade_tax_storage(db)
                if version in (5,6): self._primary_tax_schema(db)
                self._minutes_schema(db)
                self._signatory_schema(db)
                self._local_resolution_schema(db)
                self._exhibits_schema(db)
                from .schedules import schedules_schema
                schedules_schema(db)
                from .record_refinement import refinement_schema
                self._exhibit_migration_sources=refinement_schema(db)
                if db.execute('PRAGMA foreign_key_check').fetchall() or db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':
                    raise ValueError('Migration verification failed; changes rolled back.')
                from .asset_minutes import schema as asset_minutes_schema
                asset_minutes_schema(db)
                from .minutes import signing_schema
                signing_schema(db)
                continuity_schema(db)
                db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
                return
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            if version not in (0, 2, 3, 4):
                raise ValueError('Database version changed; reopen the application.')
            # v0.2.1 is extended additively; every existing row remains unchanged.
            preserve = sorted(tables) if version in (3, 4) else [t for t in LEGACY if t in tables]
            snapshots = {t: [dict(r) for r in db.execute('SELECT * FROM "'+t.replace('"','""')+'"')] for t in preserve}
            if version in (0, 2):
                self._schema(db)
                continuity_schema(db)
                self._migrate(db, snapshots)
                self._verify_migration(db, snapshots)
            if version in (0, 2, 3):
                self._tax_schema(db)
            self._deletion_schema(db)
            self._primary_tax_schema(db)
            self._minutes_schema(db)
            self._signatory_schema(db)
            self._local_resolution_schema(db)
            self._exhibits_schema(db)
            from .schedules import schedules_schema
            schedules_schema(db)
            from .record_refinement import refinement_schema
            self._exhibit_migration_sources=refinement_schema(db)
            for table, rows in snapshots.items():
                quoted = '"'+table.replace('"','""')+'"'
                if [dict(r) for r in db.execute('SELECT * FROM '+quoted)] != rows:
                    raise ValueError('Existing record preservation check failed: ' + table)
                if version in (0, 2) and table in LEGACY:
                    for action in ('INSERT', 'UPDATE', 'DELETE'):
                        db.execute(f"CREATE TRIGGER freeze_{table}_{action} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT, 'Legacy records are read-only; use the current TrustLedger'); END")
            if db.execute('PRAGMA foreign_key_check').fetchall():
                raise ValueError('Foreign key verification failed; migration rolled back.')
            if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError('Integrity verification failed; migration rolled back.')
            from .asset_minutes import schema as asset_minutes_schema
            asset_minutes_schema(db)
            from .minutes import signing_schema
            signing_schema(db)
            continuity_schema(db)
            db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')

    @staticmethod
    def _exhibits_schema(db):
        from .exhibits import exhibits_schema
        exhibits_schema(db)

    @staticmethod
    def _minutes_schema(db):
        from .minutes import minutes_schema
        minutes_schema(db)

    @staticmethod
    def _local_resolution_schema(db):
        columns={r[1] for r in db.execute('PRAGMA table_info(minute_resolutions)')}
        if 'local_number' not in columns:
            db.execute('ALTER TABLE minute_resolutions ADD COLUMN local_number INTEGER NOT NULL DEFAULT 1 CHECK(local_number>0)')
            counters={}
            for row in db.execute('SELECT id,minute_id FROM minute_resolutions ORDER BY minute_id,number').fetchall():
                counters[row[1]]=counters.get(row[1],0)+1
                db.execute('UPDATE minute_resolutions SET local_number=? WHERE id=?',(counters[row[1]],row[0]))
        db.execute('CREATE UNIQUE INDEX IF NOT EXISTS unique_minute_resolution_number ON minute_resolutions(minute_id,local_number)')
        db.execute("""CREATE TRIGGER IF NOT EXISTS fixed_local_resolution_number BEFORE UPDATE OF local_number ON minute_resolutions
            BEGIN SELECT RAISE(ABORT,'Assigned Minute-local resolution numbers cannot change'); END""")

    @staticmethod
    def _signatory_schema(db):
        columns={r[1] for r in db.execute('PRAGMA table_info(minute_participants)')}
        if 'represented_id' not in columns:
            db.execute('ALTER TABLE minute_participants ADD COLUMN represented_id TEXT REFERENCES identities(id) ON DELETE RESTRICT')
            db.execute("ALTER TABLE minute_participants ADD COLUMN represented_name TEXT NOT NULL DEFAULT ''")
            db.execute("ALTER TABLE minute_participants ADD COLUMN represented_capacity TEXT NOT NULL DEFAULT ''")
        for action in ('INSERT','UPDATE'):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS representative_{action} BEFORE {action} ON minute_participants
                WHEN (NEW.represented_id IS NOT NULL AND (NEW.kind!='signatory' OR (SELECT kind FROM identities WHERE id=NEW.represented_id) IS NOT 'organization'))
                OR (NEW.represented_id IS NULL AND (NEW.represented_name!='' OR NEW.represented_capacity!=''))
                BEGIN SELECT RAISE(ABORT,'Choose an organization represented by a personal signatory'); END""")

    @staticmethod
    def _primary_tax_schema(db):
        db.execute('ALTER TABLE tax_identifiers ADD COLUMN is_primary INTEGER NOT NULL DEFAULT 0 CHECK(is_primary IN (0,1))')
        db.execute('CREATE UNIQUE INDEX primary_tax_identity ON tax_identifiers(identity_id) WHERE is_primary=1')
        owners=[r[0] for r in db.execute('SELECT DISTINCT identity_id FROM tax_identifiers')]
        for owner in owners:
            first=db.execute('SELECT id FROM tax_identifiers WHERE identity_id=? ORDER BY active DESC,recorded_at,rowid LIMIT 1',(owner,)).fetchone()
            db.execute('UPDATE tax_identifiers SET is_primary=1 WHERE id=?',(first[0],))

    def primary_tax_identifier(self,identity_id):
        with closing(self.connect()) as db:
            row=db.execute('SELECT * FROM tax_identifiers WHERE identity_id=? AND is_primary=1',(identity_id,)).fetchone()
            return dict(row) if row else None

    def _set_primary_tax(self,db,identity_id,tax_id):
        row=db.execute('SELECT identity_id FROM tax_identifiers WHERE id=?',(tax_id,)).fetchone()
        if not row or row[0]!=identity_id: raise ValueError('Choose a tax reference belonging to this record.')
        previous=db.execute('SELECT id FROM tax_identifiers WHERE identity_id=? AND is_primary=1',(identity_id,)).fetchone()
        if previous and previous[0]==tax_id: return
        db.execute('UPDATE tax_identifiers SET is_primary=0 WHERE identity_id=?',(identity_id,))
        db.execute('UPDATE tax_identifiers SET is_primary=1 WHERE id=?',(tax_id,))
        self._audit(db,identity_id,{'primary_tax_id':previous[0] if previous else None},{'primary_tax_id':tax_id},'Primary tax reference selected')

    @staticmethod
    def _deletion_schema(db):
        db.execute("""CREATE TABLE deletion_log(
            id TEXT PRIMARY KEY NOT NULL,
            record_uuid TEXT NOT NULL UNIQUE, record_type TEXT NOT NULL
            CHECK(record_type IN ('person','organization','trust','asset','role','asset_relationship','tax_identifier')),
            deleted_at TEXT NOT NULL, reason TEXT NOT NULL CHECK(length(trim(reason))>0),
            snapshot_json TEXT NOT NULL,
            actor_note TEXT NOT NULL CHECK(actor_note='Unauthenticated local action'),
            confirmation TEXT NOT NULL CHECK(confirmation='Explicit local confirmation'))""")
        for action in ('UPDATE','DELETE'):
            db.execute(f"CREATE TRIGGER immutable_deletion_log_{action} BEFORE {action} ON deletion_log BEGIN SELECT RAISE(ABORT,'Deletion log is permanent'); END")
        # Keep general SQL deletion blocked. Only a logged removal may delete its
        # own row/profile; permanent UUID registry and audit rows are never removed.
        for table in ('identities','relationships','trust_profiles','party_profiles','asset_profiles','tax_identifiers'):
            old_trigger='tax_no_delete' if table=='tax_identifiers' else 'no_delete_'+table
            db.execute('DROP TRIGGER IF EXISTS '+old_trigger)
            key='identity_id' if table.endswith('_profiles') else 'id'
            db.execute(f"""CREATE TRIGGER {old_trigger} BEFORE DELETE ON {table}
                WHEN NOT EXISTS(SELECT 1 FROM deletion_log WHERE record_uuid=OLD.{key})
                BEGIN SELECT RAISE(ABORT,'Use confirmed entered-in-error deletion after checking dependencies'); END""")
        db.execute("""CREATE TRIGGER tax_deleted_uuid BEFORE INSERT ON tax_identifiers
            WHEN EXISTS(SELECT 1 FROM deletion_log WHERE record_uuid=NEW.id)
            BEGIN SELECT RAISE(ABORT,'A deleted UUID cannot be reused'); END""")

    @staticmethod
    def _tax_schema(db):
        db.execute("""CREATE TABLE tax_identifiers(
            id TEXT PRIMARY KEY NOT NULL,
            identity_id TEXT NOT NULL REFERENCES identities(id) ON DELETE RESTRICT,
            identifier_type TEXT NOT NULL CHECK(identifier_type IN ('EIN','SSN','ITIN','Other')),
            identifier_value TEXT NOT NULL CHECK(length(identifier_value)>0),
            other_type TEXT NOT NULL DEFAULT '', issuing_authority TEXT NOT NULL DEFAULT '',
            issuance_date TEXT NOT NULL DEFAULT '', document_reference TEXT NOT NULL DEFAULT '',
            active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)), recorded_at TEXT NOT NULL,
            CHECK(typeof(identifier_value)='text'))""")
        db.execute('CREATE INDEX ix_tax_identity ON tax_identifiers(identity_id)')
        db.execute("""CREATE TRIGGER tax_owner BEFORE INSERT ON tax_identifiers BEGIN
            SELECT CASE WHEN (SELECT kind FROM identities WHERE id=NEW.identity_id) NOT IN ('trust','organization','person')
            THEN RAISE(ABORT,'Tax references belong to a trust, organization or person') END; END""")
        db.execute("""CREATE TRIGGER tax_fixed BEFORE UPDATE OF id,identity_id,recorded_at ON tax_identifiers
            BEGIN SELECT RAISE(ABORT,'Tax identifier identity, owner and recorded timestamp are immutable'); END""")
        db.execute("""CREATE TRIGGER tax_no_delete BEFORE DELETE ON tax_identifiers
            BEGIN SELECT RAISE(ABORT,'Archive tax references instead of deleting'); END""")

    @staticmethod
    def _upgrade_tax_storage(db):
        rows=[tuple(r) for r in db.execute('SELECT * FROM tax_identifiers')]
        for row in db.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='tax_identifiers'").fetchall():
            db.execute('DROP TRIGGER "'+row[0].replace('"','""')+'"')
        db.execute('DROP INDEX ix_tax_identity')
        db.execute('ALTER TABLE tax_identifiers RENAME TO tax_identifiers_previous')
        Store._tax_schema(db)
        db.execute('INSERT INTO tax_identifiers SELECT * FROM tax_identifiers_previous')
        if [tuple(r) for r in db.execute('SELECT * FROM tax_identifiers')]!=rows:
            raise ValueError('Tax record preservation failed.')
        db.execute('DROP TABLE tax_identifiers_previous')
        db.execute('DROP TRIGGER tax_no_delete')
        db.execute("""CREATE TRIGGER tax_no_delete BEFORE DELETE ON tax_identifiers
            WHEN NOT EXISTS(SELECT 1 FROM deletion_log WHERE record_uuid=OLD.id)
            BEGIN SELECT RAISE(ABORT,'Use confirmed deletion'); END""")
        db.execute("""CREATE TRIGGER tax_deleted_uuid BEFORE INSERT ON tax_identifiers
            WHEN EXISTS(SELECT 1 FROM deletion_log WHERE record_uuid=NEW.id)
            BEGIN SELECT RAISE(ABORT,'A deleted UUID cannot be reused'); END""")
        # Remove dedicated identifier values from old technical snapshots, preserving
        # their IDs, dates and actions. The pre-migration backup retains original bytes.
        for table in ('audit_entries','deletion_log'):
            triggers=list(db.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger' AND tbl_name=? AND sql LIKE '%BEFORE UPDATE%'",(table,)))
            for trigger in triggers: db.execute('DROP TRIGGER "'+trigger[0].replace('"','""')+'"')
            fields=('before_json','after_json') if table=='audit_entries' else ('snapshot_json',)
            for row in db.execute('SELECT id,'+','.join(fields)+' FROM '+table).fetchall():
                for index,field in enumerate(fields,1):
                    if row[index]:
                        try: safe=json.dumps(private_snapshot(json.loads(row[index])),ensure_ascii=False)
                        except (ValueError,TypeError): continue
                        if json.loads(row[index])!=json.loads(safe): db.execute(f'UPDATE {table} SET {field}=? WHERE id=?',(safe,row[0]))
            for trigger in triggers: db.execute(trigger[1])

    @staticmethod
    def _schema(db):
        statements = [
            "CREATE TABLE records(id TEXT PRIMARY KEY NOT NULL, record_type TEXT NOT NULL CHECK(record_type IN ('identity','role','asset_relationship')))",
            """CREATE TABLE identities(id TEXT PRIMARY KEY REFERENCES records(id) ON DELETE RESTRICT,
                kind TEXT NOT NULL CHECK(kind IN ('person','organization','trust','asset')),
                name TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '',
                active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)), recorded_at TEXT NOT NULL)""",
            """CREATE TABLE trust_profiles(identity_id TEXT PRIMARY KEY REFERENCES identities(id) ON DELETE RESTRICT,
                formation_date TEXT NOT NULL DEFAULT '', jurisdiction TEXT NOT NULL DEFAULT '',
                event_date TEXT NOT NULL DEFAULT '', effective_date TEXT NOT NULL DEFAULT '', execution_date TEXT NOT NULL DEFAULT '')""",
            """CREATE TABLE party_profiles(identity_id TEXT PRIMARY KEY REFERENCES identities(id) ON DELETE RESTRICT,
                entity_type TEXT NOT NULL DEFAULT '')""",
            """CREATE TABLE asset_profiles(identity_id TEXT PRIMARY KEY REFERENCES identities(id) ON DELETE RESTRICT,
                category TEXT NOT NULL DEFAULT 'other', identifier TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
                estimated_value TEXT NOT NULL DEFAULT '', currency TEXT NOT NULL DEFAULT '', value_date TEXT NOT NULL DEFAULT '')""",
            """CREATE TABLE relationships(id TEXT PRIMARY KEY REFERENCES records(id) ON DELETE RESTRICT,
                relationship_type TEXT NOT NULL CHECK(relationship_type IN ('role','asset_relationship')),
                trust_id TEXT NOT NULL REFERENCES identities(id) ON DELETE RESTRICT,
                target_id TEXT NOT NULL REFERENCES identities(id) ON DELETE RESTRICT,
                label TEXT NOT NULL, start_date TEXT NOT NULL DEFAULT '', end_date TEXT NOT NULL DEFAULT '',
                event_date TEXT NOT NULL DEFAULT '', effective_date TEXT NOT NULL DEFAULT '', execution_date TEXT NOT NULL DEFAULT '',
                title_status TEXT NOT NULL DEFAULT 'unspecified', supporting_reference TEXT NOT NULL DEFAULT '',
                acquisition_date TEXT NOT NULL DEFAULT '', cost_basis TEXT NOT NULL DEFAULT '', currency TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)), recorded_at TEXT NOT NULL)""",
            """CREATE TABLE audit_entries(id TEXT PRIMARY KEY NOT NULL,
                subject_id TEXT NOT NULL REFERENCES records(id) ON DELETE RESTRICT,
                recorded_at TEXT NOT NULL, action TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
                before_json TEXT, after_json TEXT NOT NULL)""",
            """CREATE TABLE legacy_record_map(source_table TEXT NOT NULL, source_id INTEGER NOT NULL,
                target_id TEXT NOT NULL REFERENCES records(id) ON DELETE RESTRICT,
                PRIMARY KEY(source_table,source_id,target_id))""",
            'CREATE INDEX ix_relationship_trust ON relationships(trust_id)',
            'CREATE INDEX ix_relationship_target ON relationships(target_id)',
            'CREATE INDEX ix_audit_subject ON audit_entries(subject_id)',
            'CREATE INDEX ix_identity_name ON identities(name COLLATE NOCASE)',
            """CREATE TRIGGER relationship_types BEFORE INSERT ON relationships BEGIN
                SELECT CASE WHEN (SELECT kind FROM identities WHERE id=NEW.trust_id) IS NOT 'trust'
                OR (NEW.relationship_type='role' AND (SELECT kind FROM identities WHERE id=NEW.target_id) NOT IN ('person','organization','trust'))
                OR (NEW.relationship_type='asset_relationship' AND (SELECT kind FROM identities WHERE id=NEW.target_id) IS NOT 'asset')
                THEN RAISE(ABORT,'Invalid relationship identity types') END; END""",
            """CREATE TRIGGER identity_fixed BEFORE UPDATE OF id,kind,recorded_at ON identities
                BEGIN SELECT RAISE(ABORT,'Identity and recorded timestamp are immutable'); END""",
            """CREATE TRIGGER relationship_fixed BEFORE UPDATE OF id,relationship_type,trust_id,target_id,recorded_at ON relationships
                BEGIN SELECT RAISE(ABORT,'Relationship identity and endpoints are immutable'); END""",
        ]
        for statement in statements:
            db.execute(statement)
        for table in ('records', 'audit_entries', 'legacy_record_map'):
            for action in ('UPDATE', 'DELETE'):
                db.execute(f"CREATE TRIGGER fixed_{table}_{action} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'Permanent history and identifiers cannot be rewritten'); END")
        for table in ('identities', 'relationships', 'trust_profiles', 'party_profiles', 'asset_profiles'):
            db.execute(f"CREATE TRIGGER no_delete_{table} BEFORE DELETE ON {table} BEGIN SELECT RAISE(ABORT,'Archive instead of deleting'); END")

    @staticmethod
    def _profile(kind):
        return {'trust':'trust_profiles', 'asset':'asset_profiles'}.get(kind, 'party_profiles')

    @staticmethod
    def _audit(db, subject, before, after, action, reason=''):
        db.execute('INSERT INTO audit_entries VALUES(?,?,?,?,?,?,?)',
                   (uid(), subject, now(), action, reason, json.dumps(private_snapshot(before), ensure_ascii=False) if before is not None else None, json.dumps(private_snapshot(after), ensure_ascii=False)))

    def _insert_identity(self, db, kind, values, action='Initial entry', reason='',disambiguation=''):
        from .identity_names import check
        if action!='Migrated legacy record':check(db,kind,values.get('name',''),disambiguation=disambiguation)
        if disambiguation:reason+=' Distinct same-name Entity: '+disambiguation
        identity = uid()
        data = dict(name='', notes='', active=1, **{k:'' for k in DETAILS[kind]})
        if kind == 'asset':
            data['category'] = 'other'
        data.update(values)
        db.execute('INSERT INTO records VALUES(?,?)', (identity, 'identity'))
        db.execute('INSERT INTO identities VALUES(?,?,?,?,?,?)', (identity, kind, data['name'], data['notes'], data['active'], now()))
        fields = DETAILS[kind]
        db.execute(f"INSERT INTO {self._profile(kind)}(identity_id,{','.join(fields)}) VALUES({','.join('?' for _ in range(len(fields)+1))})", (identity, *(data[k] for k in fields)))
        self._audit(db, identity, None, self._get(db, identity), action, reason)
        return identity

    def _insert_relationship(self, db, rel_type, values, action='Initial entry', reason=''):
        relationship = uid()
        values = relationship_changes(values)
        data = {k:'' for k in REL_FIELDS}
        data.update(active=1, title_status='unspecified')
        data.update(values)
        db.execute('INSERT INTO records VALUES(?,?)', (relationship, rel_type))
        db.execute(f"INSERT INTO relationships(id,relationship_type,{','.join(REL_FIELDS)},recorded_at) VALUES({','.join('?' for _ in range(len(REL_FIELDS)+3))})", (relationship, rel_type, *(data[k] for k in REL_FIELDS), now()))
        self._audit(db, relationship, None, self._get(db, relationship), action, reason)
        return relationship

    def _migrate(self, db, snapshots):
        mapping = {}
        for table, kind in [('trusts','trust'), ('people','person'), ('assets','asset')]:
            for row in snapshots.get(table, []):
                actual_kind = ('organization' if row.get('entity_type') == 'entity' else kind)
                fields = ('name','notes','active', *DETAILS[actual_kind])
                values = {k:row[k] for k in fields if k in row}
                identity = self._insert_identity(db, actual_kind, values, 'Migrated legacy record', f"Preserved {table} #{row['id']}; original dates/history remain in legacy tables")
                mapping[table, row['id']] = identity
                db.execute('INSERT INTO legacy_record_map VALUES(?,?,?)', (table, row['id'], identity))
        for row in snapshots.get('roles', []):
            data = {k:row[k] for k in REL_FIELDS if k in row and k not in ('trust_id',)}
            data.update(trust_id=mapping['trusts',row['trust_id']], target_id=mapping['people',row['person_id']], label=row['role'])
            rel = self._insert_relationship(db, 'role', data, 'Migrated legacy record')
            db.execute('INSERT INTO legacy_record_map VALUES(?,?,?)', ('roles',row['id'],rel))
        for row in snapshots.get('assets', []):
            keys = ('title_status','supporting_reference','acquisition_date','cost_basis','currency','active')
            data = {k:row[k] for k in keys if k in row}
            data.update(trust_id=mapping['trusts',row['trust_id']], target_id=mapping['assets',row['id']], label='unspecified', notes='Existing trust association; relationship type unspecified. Not evidence of a completed transfer.')
            rel = self._insert_relationship(db, 'asset_relationship', data, 'Migrated legacy association')
            db.execute('INSERT INTO legacy_record_map VALUES(?,?,?)', ('assets',row['id'],rel))
        expected = sum(len(snapshots.get(t, [])) for t in ('trusts','people','roles')) + 2*len(snapshots.get('assets', []))
        if db.execute('SELECT count(*) FROM legacy_record_map').fetchone()[0] != expected:
            raise ValueError('Legacy mapping verification failed.')

    def _verify_migration(self, db, snapshots):
        """Compare projected fields and every legacy link before committing."""
        def mapped(table, source_id, target_type):
            rows = db.execute('SELECT m.target_id FROM legacy_record_map m JOIN records r ON r.id=m.target_id WHERE source_table=? AND source_id=? AND r.record_type=?', (table,source_id,target_type)).fetchall()
            if len(rows) != 1:
                raise ValueError('Missing or duplicate migration mapping.')
            return self._get(db, rows[0][0])
        for table in ('trusts','people','assets'):
            for old in snapshots.get(table, []):
                current = mapped(table, old['id'], 'identity')
                for key in ('name','notes','active',*DETAILS[current['kind']]):
                    if key in old and current[key] != old[key]:
                        raise ValueError('Migrated identity field mismatch: '+key)
        for old in snapshots.get('roles', []):
            current = mapped('roles',old['id'],'role')
            if (current['trust_id'] != mapped('trusts',old['trust_id'],'identity')['id']
                    or current['target_id'] != mapped('people',old['person_id'],'identity')['id']
                    or current['label'] != old['role']):
                raise ValueError('Migrated role endpoint mismatch.')
            for key in ('start_date','end_date','effective_date','notes','active'):
                if key in old and current[key] != old[key]:
                    raise ValueError('Migrated role field mismatch: '+key)
        for old in snapshots.get('assets', []):
            current = mapped('assets',old['id'],'asset_relationship')
            if (current['trust_id'] != mapped('trusts',old['trust_id'],'identity')['id']
                    or current['target_id'] != mapped('assets',old['id'],'identity')['id']):
                raise ValueError('Migrated asset endpoint mismatch.')
            for key in ('title_status','supporting_reference','acquisition_date','cost_basis','currency','active'):
                if key in old and current[key] != old[key]:
                    raise ValueError('Migrated asset relationship field mismatch: '+key)

    def _get(self, db, record_id):
        row = db.execute('SELECT * FROM identities WHERE id=?', (record_id,)).fetchone()
        if row:
            data = dict(row)
            detail = dict(db.execute(f'SELECT * FROM {self._profile(row["kind"])} WHERE identity_id=?', (record_id,)).fetchone())
            detail.pop('identity_id')
            return {**data, **detail}
        row = db.execute('SELECT * FROM relationships WHERE id=?', (record_id,)).fetchone()
        return dict(row) if row else None

    def get(self, record_id):
        with closing(self.connect()) as db:
            return self._get(db, record_id)

    @staticmethod
    def _validate(data):
        for key, value in data.items():
            if key.endswith('_date') and value:
                if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
                    raise ValueError('Use YYYY-MM-DD dates or leave blank.')
        for key in ('name', 'label'):
            if key in data and not str(data[key]).strip():
                raise ValueError(key.capitalize() + ' is required.')
        if data.get('active', 1) not in (0, 1):
            raise ValueError('Invalid archive status.')
        for key in ('estimated_value','cost_basis'):
            if data.get(key, '') != '':
                if isinstance(data[key], float):
                    raise ValueError('Use decimal text, not binary floating point.')
                try:
                    amount = Decimal(str(data[key]))
                except InvalidOperation:
                    raise ValueError('Enter a decimal amount.') from None
                if not amount.is_finite() or amount < 0:
                    raise ValueError('Amounts must be finite and nonnegative.')
                data[key] = format(amount, 'f')
                if not data.get('currency','').strip():
                    raise ValueError('Specify currency with an amount.')

    def create_identity(self, kind, values, reason='',*,disambiguation=''):
        if kind not in KINDS:
            raise ValueError('Unknown identity type.')
        allowed = {'name','notes','active', *DETAILS[kind]}
        if set(values)-allowed:
            raise ValueError('Unknown identity fields.')
        data = dict(values)
        self._validate(data)
        if not data.get('name','').strip():
            raise ValueError('Name is required.')
        if kind == 'asset' and data.get('category','other') not in CATEGORIES:
            raise ValueError('Invalid asset category.')
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            return self._insert_identity(db, kind, data, reason=reason,disambiguation=disambiguation)

    def create_relationship(self, rel_type, values, reason=''):
        if rel_type not in ('role','asset_relationship') or set(values)-set(REL_FIELDS):
            raise ValueError('Unknown relationship type or fields.')
        if not all(values.get(k) for k in ('trust_id','target_id','label')):
            raise ValueError('Choose a trust, existing identity and relationship label.')
        data = dict(values)
        self._validate(data)
        with closing(self.connect()) as db, db:
            return self._insert_relationship(db, rel_type, data, reason=reason)

    def update(self, record_id, changes, reason='',*,disambiguation=''):
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            before = self._get(db, record_id)
            if not before:
                raise ValueError('Record not found.')
            identity = 'kind' in before
            allowed = {'name','notes','active', *DETAILS[before['kind']]} if identity else set(REL_FIELDS)-{'trust_id','target_id'}
            if set(changes)-allowed:
                raise ValueError('Permanent identity/type, relationship endpoints and recorded timestamp cannot change.')
            if not identity:
                changes = relationship_changes(changes, before)
            data = {**before, **changes}
            self._validate(data)
            if identity and data['kind'] == 'asset' and data['category'] not in CATEGORIES:
                raise ValueError('Invalid asset category.')
            if identity:
                from .identity_names import check
                if data['name']!=before['name']:check(db,data['kind'],data['name'],record_id,disambiguation)
                if disambiguation:reason+=' Distinct same-name Entity: '+disambiguation
                db.execute('UPDATE identities SET name=?,notes=?,active=? WHERE id=?', (data['name'],data['notes'],data['active'],record_id))
                fields = DETAILS[data['kind']]
                db.execute(f"UPDATE {self._profile(data['kind'])} SET {','.join(k+'=?' for k in fields)} WHERE identity_id=?", (*(data[k] for k in fields),record_id))
            else:
                fields = [k for k in REL_FIELDS if k not in ('trust_id','target_id')]
                db.execute(f"UPDATE relationships SET {','.join(k+'=?' for k in fields)} WHERE id=?", (*(data[k] for k in fields),record_id))
            after = self._get(db, record_id)
            if before != after:
                self._audit(db, record_id, before, after, 'Updated record', reason)
            return record_id

    def _deletion_record(self, db, record_id):
        record=self._get(db,record_id)
        if record:
            return record,record.get('kind',record.get('relationship_type'))
        row=db.execute('SELECT * FROM tax_identifiers WHERE id=?',(record_id,)).fetchone()
        if row:
            return dict(row),'tax_identifier'
        raise ValueError('Record not found or already deleted. Deleted UUIDs are never reused.')

    def _deletion_report(self, db, record_id):
        """Build a bounded removal plan, not an interpretation of entered history.

        Direct associations and owned TINs can be approved together. Ordinary audits,
        deletion logs and frozen legacy mappings remain intact and are not blockers.
        Only actual external reference tables are checked for broken dependencies.
        """
        record,kind=self._deletion_record(db,record_id)
        associated=[]
        if kind in KINDS:
            for row in db.execute('SELECT * FROM relationships WHERE trust_id=? OR target_id=? ORDER BY id',(record_id,record_id)):
                row=dict(row)
                trust=self._get(db,row['trust_id'])
                target=self._get(db,row['target_id'])
                summary=target['name']+' — '+row['label']+' — '+trust['name']
                if row['end_date']:
                    summary+=' (end recorded: '+row['end_date']+')'
                if not row['active']:
                    summary+=' [Archived]'
                associated.append(dict(id=row['id'],record_type=row['relationship_type'],record=row,summary=summary))
            for row in db.execute('SELECT * FROM tax_identifiers WHERE identity_id=? ORDER BY id',(record_id,)):
                row=dict(row)
                summary=row['identifier_type']+' '+masked_tin(row['identifier_type'],row['identifier_value'])
                if not row['active']:
                    summary+=' [Archived]'
                associated.append(dict(id=row['id'],record_type='tax_identifier',record=row,summary='Tax reference: '+summary))
        planned={record_id,*(r['id'] for r in associated)}
        known=set(LEGACY)|{'records','identities','trust_profiles','party_profiles','asset_profiles',
                          'relationships','tax_identifiers','audit_entries','legacy_record_map','deletion_log'}
        # Structured Minutes dependencies are checked by MinutesOperations. Its
        # ordinary history and UUID reservations must not become deletion blockers.
        from .minutes import LEDGER_TABLES
        known|=LEDGER_TABLES|{'schedules','schedule_entries','schedule_links','schedule_history'}
        referenced_tables={'records','identities','relationships','tax_identifiers',
                           'trust_profiles','party_profiles','asset_profiles'}
        blockers=[]
        def quoted(name):
            return '"'+name.replace('"','""')+'"'
        def contains(value):
            if isinstance(value,str):
                return any(key in value for key in planned)
            return False
        tables=[r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        for table in sorted(set(tables)-known):
            title=table.replace('_',' ').capitalize()
            rows=[dict(r) for r in db.execute('SELECT * FROM '+quoted(table))]
            fks=[dict(r) for r in db.execute('PRAGMA foreign_key_list('+quoted(table)+')')]
            linked=[]
            for row in rows:
                fk_match=any(fk['table'] in referenced_tables and row.get(fk['from']) in planned for fk in fks)
                # Unknown tables retaining a UUID represent real external reference
                # rows. No audit/notes inference from core editable records is used.
                if fk_match or any(contains(value) for value in row.values()):
                    linked.append(row)
            if linked:
                blockers.append(f"{title}: {len(linked)} external reference(s) would lose a registry record or association. Update those references before deleting.")
        token_data=dict(record=record,record_type=kind,associated=associated,dependencies=blockers)
        token=hashlib.sha256(json.dumps(token_data,sort_keys=True,ensure_ascii=False).encode('utf-8')).hexdigest()
        return dict(record=record,record_type=kind,can_delete=not blockers,dependencies=blockers,
                    associations=associated,review_token=token)

    def deletion_report(self, record_id):
        with closing(self.connect()) as db:
            return self._deletion_report(db,record_id)

    def delete_record(self, record_id, reason='', confirmed=False, approved_associations=(), review_token=None):
        if not isinstance(reason,str):raise ValueError('Use text for the optional explanation.')
        if confirmed is not True:
            raise ValueError('Explicit confirmation is required before deletion.')
        if not isinstance(approved_associations,(list,tuple,set,frozenset)) or any(not isinstance(x,str) for x in approved_associations):
            raise ValueError('Approve only the listed associated records.')
        if re.search(r'(?<![0-9])[0-9]{3}[- ]?[0-9]{2}[- ]?[0-9]{4}(?![0-9])',reason):
            raise ValueError('Do not put full personal tax numbers in deletion notes.')
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            report=self._deletion_report(db,record_id)
            if report['dependencies']:
                raise DeletionBlocked(report['dependencies'])
            if review_token is not None and review_token!=report['review_token']:
                raise DeletionReviewChanged('The record or its associations changed. Review the updated summary and confirm again.')
            required={r['id'] for r in report['associations']}
            if set(approved_associations)!=required:
                raise DeletionReviewChanged('Review and approve removal of the listed associated records. No other record can be included.')
            selected=dict(id=record_id,record_type=report['record_type'],record=report['record'])
            timestamp=now()
            context=dict(selected_record_uuid=record_id,approved_association_uuids=sorted(required))
            selected_log_id=None
            # Log every UUID before explicitly removing only these reviewed rows.
            # All logs/removals share one transaction, timestamp and reason.
            for item in [selected,*report['associations']]:
                log_id=uid()
                if item['id']==record_id:
                    selected_log_id=log_id
                snapshot={**item['record'],'removal_context':context}
                db.execute('INSERT INTO deletion_log VALUES(?,?,?,?,?,?,?,?)',
                           (log_id,item['id'],item['record_type'],timestamp,reason.strip() or 'No explanation provided',
                            json.dumps(private_snapshot(snapshot),ensure_ascii=False),'Unauthenticated local action','Explicit local confirmation'))
            for item in report['associations']:
                table='tax_identifiers' if item['record_type']=='tax_identifier' else 'relationships'
                db.execute(f'DELETE FROM {table} WHERE id=?',(item['id'],))
            kind=report['record_type']
            if kind in KINDS:
                db.execute(f'DELETE FROM {self._profile(kind)} WHERE identity_id=?',(record_id,))
                db.execute('DELETE FROM identities WHERE id=?',(record_id,))
            elif kind=='tax_identifier':
                db.execute('DELETE FROM tax_identifiers WHERE id=?',(record_id,))
            else:
                db.execute('DELETE FROM relationships WHERE id=?',(record_id,))
            # UUID reservations, ordinary audits, old logs and legacy mappings stay.
            return selected_log_id

    def delete_entered_in_error(self, record_id, reason='', confirmed=False, approved_associations=(), review_token=None):
        """Compatibility entry point; no error classification is required by the UI."""
        return self.delete_record(record_id,reason,confirmed,approved_associations,review_token)

    def archive_entered_in_error(self, record_id, reason=''):
        if not isinstance(reason,str):raise ValueError('Use text for the optional explanation.')
        with closing(self.connect()) as db:
            record,kind=self._deletion_record(db,record_id)
        note='Entered in error (retained)'+(': '+reason.strip() if reason.strip() else '')
        if kind in KINDS:
            return self.archive_identity(record_id,True,note)
        if kind=='tax_identifier':
            return self.update_tax_identifier(record_id,{'active':0},note)
        return self.update(record_id,{'active':0},note)

    def deletion_log(self):
        with closing(self.connect()) as db:
            return [dict(r) for r in db.execute('SELECT * FROM deletion_log ORDER BY deleted_at DESC,id')]

    def end_relationship(self, record_id, end_date, reason=''):
        """Record an end for one association; do not archive identities or other links."""
        if not end_date:
            raise ValueError('Enter the recorded end date; no date is inferred.')
        self._validate({'end_date':end_date})
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            before=self._get(db,record_id)
            if not before or 'relationship_type' not in before:
                raise ValueError('Choose a role or asset association to end.')
            if before['end_date']==end_date:
                return record_id
            db.execute('UPDATE relationships SET end_date=? WHERE id=?',(end_date,record_id))
            after=self._get(db,record_id)
            action='Role ended' if before['relationship_type']=='role' else 'Association ended'
            self._audit(db,record_id,before,after,action,reason)
            return record_id

    def archive_identity(self, identity_id, archived, reason=''):
        row=self.get(identity_id)
        if not row or 'kind' not in row:
            raise ValueError('Choose a directory identity; ending a role/association is a separate action.')
        return self.update(identity_id,{'active':0 if archived else 1},reason)

    def ownership_warnings(self, candidate, exclude_id=None):
        """Advisory overlap checks only; archival is not evidence of ended ownership.

        Compare inclusive recorded date ranges. Start date takes precedence over
        effective date. Missing/invalid/reversed ranges are conservatively unknown.
        No percentages, legal validity, or transfers are inferred.
        """
        if candidate.get('label','').strip().casefold()!='ownership' or not candidate.get('target_id'):
            return []
        if candidate.get('relationship_type','asset_relationship')!='asset_relationship':
            return []
        def interval(row):
            start=row.get('start_date') or row.get('effective_date') or ''
            end=row.get('end_date') or ''
            try:
                self._validate({'start_date':start,'end_date':end})
            except (ValueError,TypeError):
                return ('','')
            return ('','') if start and end and start>end else (start,end)
        start,end=interval(candidate)
        messages=[]
        for other in self.relationships(target_id=candidate['target_id'],rel_type='asset_relationship'):
            if other['id']==exclude_id or other['trust_id']==candidate.get('trust_id') or other['label'].strip().casefold()!='ownership':
                continue
            other_start,other_end=interval(other)
            if (end and other_start and end<other_start) or (other_end and start and other_end<start):
                continue
            trust=self.get(other['trust_id'])
            asset=self.get(candidate['target_id'])
            messages.append('Potential ownership overlap for '+asset['name']+' with '+trust['name']+
                            ' ('+(other_start or 'unknown start')+' to '+(other_end or 'unknown end')+'). '
                            'This may be intentional. Review the records; saving is allowed.')
        return messages

    @staticmethod
    def _validate_tin(data):
        if data.get('identifier_type') not in TIN_TYPES:
            raise ValueError('Choose EIN, SSN, ITIN or Other.')
        if any(not isinstance(data.get(key,''),str) for key in TIN_FIELDS if key!='active'):
            raise ValueError('Tax identifier fields must be text.')
        if not data.get('identifier_value','').strip():
            raise ValueError('Enter the tax number. Formatting is your choice.')
        Store._validate({'issuance_date':data.get('issuance_date',''),'active':data.get('active',1)})

    def _save_tax(self,db,identity_id,values,tax_id=None,reason=''):
        if set(values)-set(TIN_FIELDS): raise ValueError('Unknown tax identifier fields.')
        owner=self._get(db,identity_id)
        if not owner or owner.get('kind') not in ('trust','person','organization'):
            raise ValueError('Choose a trust, person or organization.')
        before=None
        if tax_id:
            row=db.execute('SELECT * FROM tax_identifiers WHERE id=?',(tax_id,)).fetchone()
            if not row or row['identity_id']!=identity_id: raise ValueError('Tax identifier belongs to another record.')
            before=dict(row)
        data={key:'' for key in TIN_FIELDS}; data['active']=1
        if before: data.update(before)
        data.update(values); self._validate_tin(data)
        tax_id=tax_id or uid()
        if before:
            db.execute('UPDATE tax_identifiers SET '+','.join(key+'=?' for key in TIN_FIELDS)+' WHERE id=?',(*(data[k] for k in TIN_FIELDS),tax_id))
        else:
            db.execute('INSERT INTO tax_identifiers(id,identity_id,'+','.join(TIN_FIELDS)+',recorded_at) VALUES('+','.join('?' for _ in range(len(TIN_FIELDS)+3))+')',
                       (tax_id,identity_id,*(data[k] for k in TIN_FIELDS),now()))
        after=dict(db.execute('SELECT * FROM tax_identifiers WHERE id=?',(tax_id,)).fetchone())
        if before!=after:
            safe_before=private_snapshot(before) if before else None
            safe_after=private_snapshot(after)
            safe_after['identifier_value_changed']=before is None or before['identifier_value']!=after['identifier_value']
            self._audit(db,identity_id,safe_before,safe_after,'Tax identifier updated' if before else 'Tax identifier added',reason)
        if not db.execute('SELECT 1 FROM tax_identifiers WHERE identity_id=? AND is_primary=1',(identity_id,)).fetchone():
            self._set_primary_tax(db,identity_id,tax_id)
        return tax_id

    def add_tax_identifier(self,identity_id,values,reason=''):
        with closing(self.connect()) as db, db:
            return self._save_tax(db,identity_id,values,reason=reason)

    def get_tax_identifier(self,tax_id):
        with closing(self.connect()) as db:
            row=db.execute('SELECT * FROM tax_identifiers WHERE id=?',(tax_id,)).fetchone()
            return dict(row) if row else None

    def tax_identifiers(self,identity_id,include_inactive=False):
        with closing(self.connect()) as db:
            return [dict(r) for r in db.execute('SELECT * FROM tax_identifiers WHERE identity_id=? AND (active=1 OR ?=1) ORDER BY recorded_at,rowid',(identity_id,int(include_inactive)))]

    def update_tax_identifier(self,tax_id,changes,reason=''):
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT identity_id FROM tax_identifiers WHERE id=?',(tax_id,)).fetchone()
            if not row: raise ValueError('Tax identifier is unavailable.')
            return self._save_tax(db,row[0],changes,tax_id,reason)

    def tax_summary(self, identity_id):
        return ' | '.join(r['identifier_type']+' '+masked_tin(r['identifier_type'],r['identifier_value']) for r in self.tax_identifiers(identity_id))

    def directory(self, search='', kind=None, include_inactive=False):
        with closing(self.connect()) as db:
            rows = [self._get(db,r[0]) for r in db.execute('SELECT id FROM identities ORDER BY name COLLATE NOCASE,id')]
        return [r for r in rows if (include_inactive or r['active']) and (kind is None or r['kind']==kind)
                and search.casefold() in ' '.join(str(v) for v in r.values()).casefold()]

    def relationships(self, trust_id=None, target_id=None, rel_type=None, include_inactive=True):
        with closing(self.connect()) as db:
            rows = [dict(r) for r in db.execute('SELECT * FROM relationships ORDER BY recorded_at,id')]
        return [r for r in rows if (trust_id is None or r['trust_id']==trust_id) and (target_id is None or r['target_id']==target_id)
                and (rel_type is None or r['relationship_type']==rel_type) and (include_inactive or r['active'])]

    def legacy_links(self, record_id):
        with closing(self.connect()) as db:
            return [dict(r) for r in db.execute('SELECT * FROM legacy_record_map WHERE target_id=?', (record_id,))]

    def history(self, record_id):
        with closing(self.connect()) as db:
            entries = [dict(r) for r in db.execute('SELECT * FROM audit_entries WHERE subject_id=? ORDER BY recorded_at,rowid', (record_id,))]
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='history'").fetchone():
                for link in self.legacy_links(record_id):
                    for row in db.execute('SELECT * FROM history WHERE record_type=? AND record_id=? ORDER BY id', (link['source_table'],link['source_id'])):
                        event = dict(row)
                        entries.append(dict(id=f"legacy:{event['id']}", subject_id=record_id, recorded_at=event['timestamp'], action='Legacy history', reason=event['reason'], before_json=event['before_json'], after_json=event['after_json']))
            return sorted(entries, key=lambda r:r['recorded_at'])

    def book_history(self, trust_id):
        subjects = {trust_id}
        for rel in self.relationships(trust_id=trust_id):
            subjects.update((rel['id'],rel['target_id']))
        entries = {e['id']:e for subject in subjects for e in self.history(subject)}
        return sorted(entries.values(), key=lambda e:(e['recorded_at'],str(e['id'])))

