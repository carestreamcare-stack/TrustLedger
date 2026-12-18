# SPDX-License-Identifier: MPL-2.0
"""Imported Exhibit records and canonical links; files remain ordinary local files."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import uuid
from .backend import now,uid
from .minutes import minute_number


def exhibit_number(primary,support=0):
    letter=primary//1000+1; prefix=''
    while letter: letter,r=divmod(letter-1,26);prefix=chr(65+r)+prefix
    number=prefix+f'{primary%1000:03d}'
    for amount,symbol in ((1000,'m'),(900,'cm'),(500,'d'),(400,'cd'),(100,'c'),(90,'xc'),(50,'l'),(40,'xl'),(10,'x'),(9,'ix'),(5,'v'),(4,'iv'),(1,'i')):
        n,support=divmod(support,amount);number+=symbol*n
    return number


def file_path(path):
    """Long-path-capable local file access on Windows; stored names stay portable."""
    value=str(Path(path).absolute())
    if os.name=='nt' and not value.startswith('\\\\?\\'):
        value='\\\\?\\UNC\\'+value[2:] if value.startswith('\\\\') else '\\\\?\\'+value
    return Path(value)


def checksum(path):
    digest=hashlib.sha256()
    with file_path(path).open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):digest.update(chunk)
    return digest.hexdigest()


def copy_verified(source,destination,expected):
    """Exclusive creation, no conversion, and verification before recording success."""
    created=False
    try:
        with file_path(source).open('rb') as incoming,file_path(destination).open('xb') as outgoing:
            created=True;shutil.copyfileobj(incoming,outgoing,1024*1024);outgoing.flush();os.fsync(outgoing.fileno())
        if checksum(destination)!=expected or checksum(source)!=expected:raise ValueError('File verification failed. No completed Exhibit was saved.')
    except BaseException:
        if created:file_path(destination).unlink(missing_ok=True)
        raise


def exhibits_schema(db):
    statements=[
        "CREATE TABLE IF NOT EXISTS exhibit_ids(id TEXT PRIMARY KEY NOT NULL,record_type TEXT NOT NULL CHECK(record_type IN ('exhibit','exhibit_link')))",
        """CREATE TABLE IF NOT EXISTS exhibits(
            id TEXT PRIMARY KEY REFERENCES exhibit_ids(id) ON DELETE RESTRICT,
            trust_id TEXT NOT NULL REFERENCES identities(id) ON DELETE RESTRICT,
            parent_id TEXT REFERENCES exhibits(id) ON DELETE RESTRICT,
            primary_sequence INTEGER NOT NULL CHECK(primary_sequence>=0),support_sequence INTEGER NOT NULL DEFAULT 0 CHECK(support_sequence>=0),
            description TEXT NOT NULL CHECK(length(trim(description))>0),original_name TEXT NOT NULL,extension TEXT NOT NULL,
            managed_name TEXT NOT NULL COLLATE NOCASE,sha256 TEXT NOT NULL CHECK(length(sha256)=64),file_size INTEGER NOT NULL CHECK(file_size>=0),
            primary_link_id TEXT REFERENCES exhibit_links(id) ON DELETE RESTRICT,
            needs_follow_up INTEGER NOT NULL DEFAULT 0 CHECK(needs_follow_up IN (0,1)),follow_up_note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,modified_at TEXT NOT NULL,
            UNIQUE(trust_id,primary_sequence,support_sequence),UNIQUE(trust_id,managed_name),
            CHECK((parent_id IS NULL AND support_sequence=0) OR (parent_id IS NOT NULL AND support_sequence>0)))""",
        """CREATE TABLE IF NOT EXISTS exhibit_links(
            id TEXT PRIMARY KEY REFERENCES exhibit_ids(id) ON DELETE RESTRICT,
            exhibit_id TEXT NOT NULL REFERENCES exhibits(id) ON DELETE RESTRICT,
            identity_id TEXT REFERENCES identities(id) ON DELETE RESTRICT,
            minute_id TEXT REFERENCES minutes(id) ON DELETE RESTRICT,
            resolution_id TEXT REFERENCES minute_resolutions(id) ON DELETE RESTRICT,created_at TEXT NOT NULL,
            CHECK((identity_id IS NOT NULL)+(minute_id IS NOT NULL)+(resolution_id IS NOT NULL)=1))""",
        """CREATE TABLE IF NOT EXISTS exhibit_history(id TEXT PRIMARY KEY NOT NULL,
            exhibit_id TEXT NOT NULL REFERENCES exhibits(id) ON DELETE RESTRICT,recorded_at TEXT NOT NULL,
            action TEXT NOT NULL,before_json TEXT,after_json TEXT NOT NULL)""",
        'CREATE INDEX IF NOT EXISTS ix_exhibit_trust ON exhibits(trust_id)',
        'CREATE INDEX IF NOT EXISTS ix_exhibit_parent ON exhibits(parent_id)',
        """CREATE TRIGGER IF NOT EXISTS exhibit_parent BEFORE INSERT ON exhibits
            WHEN (SELECT kind FROM identities WHERE id=NEW.trust_id) IS NOT 'trust'
            OR (SELECT record_type FROM exhibit_ids WHERE id=NEW.id) IS NOT 'exhibit'
            OR (NEW.parent_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM exhibits p WHERE p.id=NEW.parent_id AND p.trust_id=NEW.trust_id AND p.parent_id IS NULL AND p.primary_sequence=NEW.primary_sequence))
            BEGIN SELECT RAISE(ABORT,'Choose a primary parent Exhibit in this trust'); END""",
        """CREATE TRIGGER IF NOT EXISTS exhibit_link_parent BEFORE INSERT ON exhibit_links
            WHEN (SELECT record_type FROM exhibit_ids WHERE id=NEW.id) IS NOT 'exhibit_link'
            OR (NEW.minute_id IS NOT NULL AND (SELECT trust_id FROM minutes WHERE id=NEW.minute_id) IS NOT (SELECT trust_id FROM exhibits WHERE id=NEW.exhibit_id))
            OR (NEW.resolution_id IS NOT NULL AND (SELECT trust_id FROM minute_resolutions WHERE id=NEW.resolution_id) IS NOT (SELECT trust_id FROM exhibits WHERE id=NEW.exhibit_id))
            BEGIN SELECT RAISE(ABORT,'Choose a Minute or resolution in the Exhibit trust'); END""",
        """CREATE TRIGGER IF NOT EXISTS exhibit_primary_reference BEFORE UPDATE OF primary_link_id ON exhibits
            WHEN NEW.primary_link_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM exhibit_links l WHERE l.id=NEW.primary_link_id AND l.exhibit_id=NEW.id AND (l.minute_id IS NOT NULL OR l.resolution_id IS NOT NULL))
            BEGIN SELECT RAISE(ABORT,'Choose a directly linked Minute or resolution for the filename'); END""",
        """CREATE TRIGGER IF NOT EXISTS fixed_exhibit BEFORE UPDATE OF id,trust_id,parent_id,primary_sequence,support_sequence,original_name,extension,sha256,file_size,created_at ON exhibits
            BEGIN SELECT RAISE(ABORT,'Exhibit identity, numbering, parent and original file facts are permanent'); END""",
        """CREATE TRIGGER IF NOT EXISTS fixed_exhibit_links BEFORE UPDATE ON exhibit_links
            BEGIN SELECT RAISE(ABORT,'Remove or add an association instead of changing its endpoints'); END""",
    ]
    for sql in statements:db.execute(sql)
    for column in ('identity_id','minute_id','resolution_id'):
        db.execute(f'CREATE UNIQUE INDEX IF NOT EXISTS unique_exhibit_{column} ON exhibit_links(exhibit_id,{column}) WHERE {column} IS NOT NULL')
    for table in ('exhibit_ids','exhibits','exhibit_history'):
        db.execute(f"CREATE TRIGGER IF NOT EXISTS retain_{table} BEFORE DELETE ON {table} BEGIN SELECT RAISE(ABORT,'Retain Exhibit identities and history'); END")
    for table in ('exhibit_ids','exhibit_history'):
        db.execute(f"CREATE TRIGGER IF NOT EXISTS immutable_{table} BEFORE UPDATE ON {table} BEGIN SELECT RAISE(ABORT,'Exhibit identifiers and history are immutable'); END")
    for table in ('records','tax_identifiers','minute_record_ids'):
        db.execute(f"CREATE TRIGGER IF NOT EXISTS exhibit_namespace_{table} BEFORE INSERT ON {table} WHEN EXISTS(SELECT 1 FROM exhibit_ids WHERE id=NEW.id) BEGIN SELECT RAISE(ABORT,'A permanent UUID is reserved'); END")
    db.execute("""CREATE TRIGGER IF NOT EXISTS exhibit_uuid_namespace BEFORE INSERT ON exhibit_ids
        WHEN EXISTS(SELECT 1 FROM records WHERE id=NEW.id) OR EXISTS(SELECT 1 FROM tax_identifiers WHERE id=NEW.id) OR EXISTS(SELECT 1 FROM minute_record_ids WHERE id=NEW.id)
        BEGIN SELECT RAISE(ABORT,'A permanent UUID is reserved'); END""")


class ExhibitOperations:
    def exhibit_root(self):return self.path.parent/(self.path.stem+'-exhibits')

    def exhibit_folder(self,trust_id):
        uuid.UUID(trust_id);root=self.exhibit_root();folder=root/trust_id
        if root.is_symlink() or folder.is_symlink() or root.resolve().parent!=self.path.parent.resolve() or folder.resolve().parent!=root.resolve():
            raise ValueError('The Exhibit Vault is redirected. Restore its local folder.')
        return folder


    @staticmethod
    def _exhibit(db,trust_id,key):
        raw=db.execute('SELECT * FROM exhibits WHERE id=? AND trust_id=?',(key,trust_id)).fetchone()
        if not raw:raise ValueError('This Exhibit is unavailable in the selected trust.')
        row=dict(raw);row['number']=exhibit_number(row['primary_sequence'],row['support_sequence'])
        row['links']=[]
        for raw in db.execute('SELECT * FROM exhibit_links WHERE exhibit_id=? ORDER BY created_at,id',(key,)):
            link=dict(raw)
            for kind in ('identity','minute','resolution'):
                if link[kind+'_id'] is not None:link.update(target_kind=kind,target_id=link[kind+'_id']);break
            row['links'].append(link)
        return row

    def get_exhibit(self,trust_id,key):
        with closing(self.connect()) as db:return self._exhibit(db,trust_id,key)

    @staticmethod
    def _exhibit_id(db,kind):
        key=uid();db.execute('INSERT INTO exhibit_ids VALUES(?,?)',(key,kind));return key

    @staticmethod
    def _history(db,key,before,after,action):
        if before==after:return
        db.execute('INSERT INTO exhibit_history VALUES(?,?,?,?,?,?)',(uid(),key,now(),action,json.dumps(before,ensure_ascii=False) if before else None,json.dumps(after,ensure_ascii=False)))

    def exhibit_history(self,trust_id,key):
        with closing(self.connect()) as db:
            self._exhibit(db,trust_id,key)
            return [dict(r) for r in db.execute('SELECT * FROM exhibit_history WHERE exhibit_id=? ORDER BY recorded_at,rowid',(key,))]

    def _set_exhibit_links(self,db,row,links,primary):
        pairs=list(dict.fromkeys(tuple(pair) for pair in links));existing={(r['target_kind'],r['target_id']):r for r in row['links']}
        if primary is not None:
            primary=tuple(primary)
            if primary not in pairs or primary[0] not in ('minute','resolution'):raise ValueError('Select a linked Minute or resolution for the primary filename reference.')
        db.execute('UPDATE exhibits SET primary_link_id=NULL WHERE id=?',(row['id'],))
        for pair,old in existing.items():
            if pair not in pairs:db.execute('DELETE FROM exhibit_links WHERE id=?',(old['id'],))
        ids={}
        for kind,target in pairs:
            if kind not in ('identity','minute','resolution'):raise ValueError('Choose an existing Registry, Minute or resolution record.')
            if (kind,target) in existing:ids[(kind,target)]=existing[(kind,target)]['id'];continue
            key=self._exhibit_id(db,'exhibit_link');values={k:None for k in ('identity','minute','resolution')};values[kind]=target
            db.execute('INSERT INTO exhibit_links VALUES(?,?,?,?,?,?)',(key,row['id'],values['identity'],values['minute'],values['resolution'],now()))
            ids[(kind,target)]=key
        if primary:db.execute('UPDATE exhibits SET primary_link_id=? WHERE id=?',(ids[primary],row['id']))

    @staticmethod
    def _primary_reference(db,row):
        link_id=row['primary_link_id']
        if not link_id and row['parent_id']:link_id=db.execute('SELECT primary_link_id FROM exhibits WHERE id=?',(row['parent_id'],)).fetchone()[0]
        if not link_id:return None
        link=db.execute('SELECT * FROM exhibit_links WHERE id=?',(link_id,)).fetchone()
        if link['resolution_id']:
            r=db.execute('SELECT * FROM minute_resolutions WHERE id=?',(link['resolution_id'],)).fetchone();m=db.execute('SELECT * FROM minutes WHERE id=?',(r['minute_id'],)).fetchone()
            return dict(minute_id=m['id'],minute_number=minute_number(m),resolution_id=r['id'],resolution_number=r['local_number'])
        m=db.execute('SELECT * FROM minutes WHERE id=?',(link['minute_id'],)).fetchone()
        return dict(minute_id=m['id'],minute_number=minute_number(m),resolution_id=None,resolution_number=None)

    def _filename(self,db,row,index=1):
        trust=db.execute('SELECT name FROM identities WHERE id=?',(row['trust_id'],)).fetchone()[0]
        clean=lambda value:' '.join(re.sub(r'[<>:"/\\|?*\x00-\x1f]',' ',value).split()).strip(' .')
        name=clean(trust)
        if not name:raise ValueError('The registered trust name cannot form a filename.')
        prefix=name+'-EXHIBIT-'+row['number'];reference=self._primary_reference(db,row)
        if reference:
            prefix+='-Minute-'+clean(reference['minute_number'])
            if reference['resolution_number'] is not None:prefix+='-RES-'+f"{reference['resolution_number']:02d}"
        description=clean(row['description']) or 'Document';suffix=(' ('+str(index)+')' if index>1 else '')+row['extension']
        fits=lambda value:len(value.encode('utf-8'))<=255 and len(value.encode('utf-16-le'))//2<=255
        if not fits(prefix+'-D'+suffix):raise ValueError('The full trust name and reference exceed the filename limit. No abbreviation was substituted.')
        while not fits(prefix+'-'+description+suffix):description=description[:-1]
        return prefix+'-'+description.rstrip(' .')+suffix




    def file_status(self,row):
        path=self.exhibit_path(row)
        if not file_path(path).is_file():return 'File Missing — managed file unavailable'
        try:return 'Verified' if checksum(path)==row['sha256'] else 'Modified outside TrustLedger — original checksum differs'
        except OSError:return 'Managed file is unreadable'

    @staticmethod
    def _direct_pairs(row):return {(r['target_kind'],r['target_id']):r for r in row['links']}

    def exhibit_related_records(self,trust_id,key,db=None):
        if db is None:
            with closing(self.connect()) as connection:return self.exhibit_related_records(trust_id,key,connection)
        row=self._exhibit(db,trust_id,key);pairs=self._direct_pairs(row)
        inherited=self._exhibit(db,trust_id,row['parent_id'])['links'] if row['parent_id'] else []
        direct=set(pairs)
        for link in inherited:pairs.setdefault((link['target_kind'],link['target_id']),link)
        result=[]
        for (kind,target),link in pairs.items():
            if kind=='identity':
                record=db.execute('SELECT name,kind FROM identities WHERE id=?',(target,)).fetchone();label=record['name']+' — '+record['kind'].title()
            elif kind=='minute':
                record=db.execute('SELECT * FROM minutes WHERE id=?',(target,)).fetchone();label='Minute '+minute_number(record)
            else:
                record=db.execute('SELECT r.local_number,m.* FROM minute_resolutions r JOIN minutes m ON m.id=r.minute_id WHERE r.id=?',(target,)).fetchone();label='Minute '+minute_number(record)+', Resolution '+str(record['local_number'])
            result.append(dict(target_kind=kind,target_id=target,label=label,inherited=(kind,target) not in direct,link_id=link['id']))
        return result

    def exhibits_for_record(self,trust_id,kind,target,include_resolution_children=False,db=None):
        if db is None:
            with closing(self.connect()) as connection:return self.exhibits_for_record(trust_id,kind,target,include_resolution_children,connection)
        results=[]
        for raw in db.execute('SELECT id FROM exhibits WHERE trust_id=? ORDER BY primary_sequence,support_sequence',(trust_id,)):
            row=self._exhibit(db,trust_id,raw['id']);related=self.exhibit_related_records(trust_id,row['id'],db)
            def matches(link):
                if (link['target_kind'],link['target_id'])==(kind,target):return True
                return bool(include_resolution_children and kind=='minute' and link['target_kind']=='resolution' and db.execute('SELECT 1 FROM minute_resolutions WHERE id=? AND minute_id=?',(link['target_id'],target)).fetchone())
            matched=[r for r in related if matches(r)]
            if matched:row['inherited']=all(r['inherited'] for r in matched);results.append(row)
        return results

    def link_exhibit(self,trust_id,key,kind,target,primary=False):
        row=self.get_exhibit(trust_id,key);pairs=[(r['target_kind'],r['target_id']) for r in row['links']]
        if (kind,target) not in pairs:pairs.append((kind,target))
        return self.update_exhibit(trust_id,key,links=pairs,primary=(kind,target) if primary else ...,expected_modified=row['modified_at'])

    def unlink_exhibit(self,trust_id,key,kind,target,clear_primary=True):
        row=self.get_exhibit(trust_id,key);pairs=[(r['target_kind'],r['target_id']) for r in row['links'] if (r['target_kind'],r['target_id'])!=(kind,target)]
        selected=next(((r['target_kind'],r['target_id']) for r in row['links'] if r['id']==row['primary_link_id']),None)
        if selected==(kind,target) and not clear_primary:raise ValueError('Choose another Primary Filename Reference or explicitly clear it before removing this link.')
        return self.update_exhibit(trust_id,key,links=pairs,primary=None if selected==(kind,target) else selected,expected_modified=row['modified_at'])

    def list_exhibits(self,trust_id=None,search='',filter_by='All',identity_id=None):
        with closing(self.connect()) as db:
            conditions=[];params=[]
            if trust_id:conditions.append('e.trust_id=?');params.append(trust_id)
            if identity_id:
                conditions.append('EXISTS(SELECT 1 FROM exhibit_links l WHERE l.identity_id=? AND (l.exhibit_id=e.id OR l.exhibit_id=e.parent_id))');params.append(identity_id)
            where='WHERE '+' AND '.join(conditions)+' ' if conditions else ''
            rows=db.execute('SELECT e.id,e.trust_id,i.name AS trust_name FROM exhibits e JOIN identities i ON i.id=e.trust_id '+where+'ORDER BY i.name,e.primary_sequence,e.support_sequence',params).fetchall();results=[]
            for raw in rows:
                row=self._exhibit(db,raw['trust_id'],raw['id']);row['trust_name']=raw['trust_name'];row['related']=self.exhibit_related_records(row['trust_id'],row['id'],db);row['primary_reference']=self._primary_reference(db,row)
                if filter_by=='Primary' and row['parent_id'] or filter_by=='Supporting' and not row['parent_id'] or filter_by=='Linked' and not row['related'] or filter_by=='Unlinked' and row['related']:continue
                words=' '.join(str(row[k]) for k in ('number','description','original_name','managed_name','extension','trust_name'))+' '+' '.join(r['label'] for r in row['related'])
                if search.casefold().strip() in words.casefold():results.append(row)
            return results

    def _deletion_report(self,db,record_id):
        report=super()._deletion_report(db,record_id)
        count=db.execute('SELECT COUNT(*) FROM exhibits WHERE trust_id=?',(record_id,)).fetchone()[0]
        if count:report['dependencies'].append(f'Exhibit Vault: {count} permanent document record(s) belong to this trust.')
        count=db.execute('SELECT COUNT(*) FROM exhibit_links WHERE identity_id=?',(record_id,)).fetchone()[0]
        if count:report['dependencies'].append(f'Exhibit associations: this identity is referenced by {count} document link(s). Manage those links before deletion.')
        report['can_delete']=not report['dependencies'];report['review_token']=hashlib.sha256((report['review_token']+json.dumps(report['dependencies'])).encode()).hexdigest()
        return report

