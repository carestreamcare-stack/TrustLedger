# SPDX-License-Identifier: MPL-2.0
"""Owner-controlled corrections using existing identities, links and audit snapshots."""
from contextlib import closing, nullcontext
import json
import re
from pathlib import Path
from .backend import uid, now
from .exhibits import exhibit_number, checksum, copy_verified, file_path


def file_identity(path):
    """Local file identity, independent of a filename; never a portable record ID."""
    try:
        if __import__('os').name=='nt':
            import ctypes
            from ctypes import wintypes
            class Info(ctypes.Structure):
                _fields_=[('volume',ctypes.c_ulonglong),('identifier',ctypes.c_ubyte*16)]
            api=ctypes.WinDLL('kernel32',use_last_error=True)
            api.CreateFileW.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
            api.CreateFileW.restype=wintypes.HANDLE
            api.GetFileInformationByHandleEx.argtypes=[wintypes.HANDLE,ctypes.c_int,ctypes.c_void_p,wintypes.DWORD]
            api.CloseHandle.argtypes=[wintypes.HANDLE]
            handle=api.CreateFileW(str(file_path(path)),0,7,None,3,0,None)
            if handle==ctypes.c_void_p(-1).value:return ''
            try:
                info=Info()
                if api.GetFileInformationByHandleEx(handle,18,ctypes.byref(info),ctypes.sizeof(info)):
                    return 'win:'+str(info.volume)+':'+bytes(info.identifier).hex()
                return ''
            finally:api.CloseHandle(handle)
        stat=path.stat()
        return 'posix:'+str(stat.st_dev)+':'+str(stat.st_ino) if stat.st_ino else ''
    except OSError:return ''


def available_name(folder,name,reserved=()):
    reserved={n.casefold() for n in reserved}
    if folder.exists():reserved.update(p.name.casefold() for p in folder.iterdir())
    candidate=Path(name);index=1
    while name.casefold() in reserved or (folder/name).exists():
        index+=1;suffix=' ('+str(index)+')'+candidate.suffix
        stem=candidate.stem
        while len((stem+suffix).encode('utf-8'))>255 or len((stem+suffix).encode('utf-16-le'))//2>255:stem=stem[:-1]
        name=stem+suffix
    return name


def claimed_by_another(db,row,path):
    return bool(db.execute('SELECT 1 FROM exhibits WHERE trust_id=? AND id!=? AND managed_name=?',(row['trust_id'],row['id'],path.name)).fetchone())


def refinement_schema(db):
    # Existing history stays in its original tables. Removed rows and their dependent
    # history are preserved together in one immutable deletion-log snapshot.
    db.execute('''CREATE TABLE IF NOT EXISTS record_removals(
        id TEXT PRIMARY KEY,record_type TEXT NOT NULL,trust_id TEXT NOT NULL,
        parent_id TEXT,number TEXT NOT NULL,removed_at TEXT NOT NULL,reason TEXT NOT NULL,
        snapshot_json TEXT NOT NULL)''')
    for action in ('UPDATE','DELETE'):
        db.execute(f"CREATE TRIGGER IF NOT EXISTS removal_no_{action} BEFORE {action} ON record_removals BEGIN SELECT RAISE(ABORT,'Deletion history is permanent'); END")
    columns={r[1] for r in db.execute('PRAGMA table_info(exhibits)')}
    if 'file_mode' not in columns:db.execute("ALTER TABLE exhibits ADD COLUMN file_mode TEXT NOT NULL DEFAULT 'legacy'")
    db.execute('DROP TRIGGER IF EXISTS fixed_exhibit')
    db.execute("""CREATE TRIGGER fixed_exhibit BEFORE UPDATE OF id,trust_id,original_name,extension,sha256,file_size,created_at ON exhibits
        BEGIN SELECT RAISE(ABORT,'Permanent Exhibit identity and original file facts cannot change'); END""")
    db.execute('''CREATE TRIGGER IF NOT EXISTS valid_exhibit_parent_update BEFORE UPDATE OF parent_id,primary_sequence,support_sequence ON exhibits
        WHEN NEW.parent_id IS NOT NULL AND (NEW.parent_id=NEW.id
          OR NOT EXISTS(SELECT 1 FROM exhibits p WHERE p.id=NEW.parent_id AND p.trust_id=NEW.trust_id AND p.parent_id IS NULL AND p.primary_sequence=NEW.primary_sequence)
          OR EXISTS(SELECT 1 FROM exhibits c WHERE c.parent_id=NEW.id))
        BEGIN SELECT RAISE(ABORT,'Choose a primary parent in this trust; reassign existing children first'); END''')
    for table in ('exhibits','exhibit_history','minutes','minute_resolutions','minute_history'):
        db.execute(f'DROP TRIGGER IF EXISTS retain_{table}')
        key='exhibit_id' if table=='exhibit_history' else 'minute_id' if table=='minute_history' else 'id'
        db.execute(f"""CREATE TRIGGER retain_{table} BEFORE DELETE ON {table}
            WHEN NOT EXISTS(SELECT 1 FROM record_removals WHERE id=OLD.{key})
            BEGIN SELECT RAISE(ABORT,'Use confirmed, logged removal'); END""")
    database=Path(db.execute('PRAGMA database_list').fetchone()[2])
    vault=database.parent/(database.stem+'-exhibits')
    if 'file_identity' not in columns:db.execute("ALTER TABLE exhibits ADD COLUMN file_identity TEXT NOT NULL DEFAULT ''")
    moves=[]
    for raw in db.execute("SELECT * FROM exhibits WHERE file_mode NOT IN ('shared','manual')").fetchall():
        row=dict(raw);source=managed_exhibit_path(vault,row)
        if not source.is_file():continue  # Missing references remain editable/removable.
        if claimed_by_another(db,row,source):continue  # Never borrow another record's identical file.
        folder=vault/row['trust_id'];target=folder/source.name
        from .runtime_paths import safe_local_path
        if source!=target:
            reserved=[r[0] for r in db.execute('SELECT managed_name FROM exhibits WHERE trust_id=? AND id!=?',(row['trust_id'],row['id']))]
            target=folder/available_name(folder,source.name,reserved)
        safe_local_path(target);target.parent.mkdir(parents=True,exist_ok=True)
        actual=checksum(source)
        if source!=target:copy_verified(source,target,actual);moves.append((source,target,actual))
        db.execute("UPDATE exhibits SET file_mode='shared',managed_name=?,file_identity=? WHERE id=?",(target.name,file_identity(target),row['id']))
    return moves


def managed_exhibit_path(root,row):
    """Resolve shared and legacy managed paths without guessing ambiguous renames."""
    row=dict(row);folder=Path(root)/row['trust_id']
    if row.get('file_mode','legacy')=='identity':folder/=row['id']
    name=row['managed_name']
    if Path(name).name!=name or '/' in name or '\\' in name:raise ValueError('Invalid managed filename.')
    from .runtime_paths import safe_local_path
    path=safe_local_path(folder/name)
    if row.get('file_mode')=='shared' and not path.is_file() and folder.is_dir():
        files=[p for p in folder.iterdir() if p.is_file() and not p.is_symlink() and not p.name.startswith(('~$','.pending-'))]
        identity=row.get('file_identity')
        matches=[p for p in files if identity and file_identity(p)==identity]
        if len(matches)>1:raise ValueError('Link Unavailable — more than one file matches this reference. Reconnect the intended file.')
        if not matches:
            matches=[]
            for candidate in files:
                try:
                    if checksum(candidate)==row['sha256']:matches.append(candidate)
                except OSError:continue
        if len(matches)==1:path=safe_local_path(matches[0])
        elif len(matches)>1:raise ValueError('Link Unavailable — ambiguous matching files. Reconnect the intended file.')
    if row.get('file_mode','legacy')=='legacy' and not path.exists() and folder.is_dir():
        matches=[]
        for candidate in folder.iterdir():
            if not candidate.is_file() or candidate.is_symlink() or candidate.name.startswith('~$'):continue
            try:
                candidate=safe_local_path(candidate)
                if checksum(candidate)==row['sha256']:matches.append(candidate)
            except OSError:continue
        if len(matches)==1:path=matches[0]
    if row.get('file_mode')=='identity' and not path.exists() and folder.is_dir():
        files=[p for p in folder.iterdir() if p.is_file() and not p.name.startswith('~$')]
        if len(files)==1:path=safe_local_path(files[0])
        elif len(files)>1:raise ValueError('More than one file is in this Exhibit folder. Keep its primary file here; move unrelated copies elsewhere.')
    return path


def parse_exhibit_number(value):
    match=re.fullmatch(r'([A-Z]+)(\d{3})([ivxlcdm]*)',value.strip())
    if not match:raise ValueError('Use an Exhibit number such as A000, A001 or A000ii.')
    prefix,number,roman=match.groups();letter=0
    for char in prefix:letter=letter*26+ord(char)-64
    sequence=(letter-1)*1000+int(number)
    support=0;previous=0
    for char in reversed(roman):
        current={'i':1,'v':5,'x':10,'l':50,'c':100,'d':500,'m':1000}[char]
        support+=-current if current<previous else current;previous=max(previous,current)
    if exhibit_number(sequence,support)!=value.strip():raise ValueError('Use conventional Exhibit numbering, for example A000iv.')
    return sequence,support


class RecordRefinement:
    def exhibit_path(self,row):
        path=managed_exhibit_path(self.exhibit_root(),row)
        identity=file_identity(path) if path.is_file() else ''
        if (getattr(self,'session',None) is not None and path.is_file() and path.name==row['managed_name']
                and identity!=row.get('file_identity','') and checksum(path)==row['sha256']):
            # Recovery recreates file IDs, not user records. An exact restored copy
            # must not create a new history event merely by being previewed.
            row['file_identity']=identity
            return path
        if path.is_file() and (path.name!=row['managed_name'] or identity!=row.get('file_identity','')):
            with closing(self.connect()) as db,db:
                current=self._exhibit(db,row['trust_id'],row['id'])
                if claimed_by_another(db,row,path):
                    raise ValueError('Link Unavailable — that filename belongs to another Exhibit. Reconnect the intended file.')
                if current['managed_name']!=path.name or identity!=current.get('file_identity',''):
                    db.execute('UPDATE exhibits SET managed_name=?,file_identity=? WHERE id=?',(path.name,identity,row['id']))
                    action='Managed file renamed externally' if current['managed_name']!=path.name else 'Local file reference refreshed'
                    self._history(db,row['id'],current,self._exhibit(db,row['trust_id'],row['id']),action)
            row['managed_name']=path.name
            row['file_identity']=identity
        return path

    def file_status(self,row):
        if row.get('file_mode')=='manual':return 'Manual entry — no managed file'
        name=row['managed_name'];status=super().file_status(row)
        return status+' — renamed file located' if name!=row['managed_name'] else status

    def next_exhibit_number(self,trust_id,parent_id=None):
        with closing(self.connect()) as db:return self._number_parts(db,trust_id,parent_id,None)[2]

    def _number_parts(self,db,trust,parent,number,exclude=None):
        if parent:
            row=self._exhibit(db,trust,parent)
            if row['parent_id'] or parent==exclude:raise ValueError('Choose another primary Exhibit in this trust.')
            sequence=row['primary_sequence']
            support=db.execute('SELECT COALESCE(MAX(support_sequence),0)+1 FROM exhibits WHERE parent_id=? AND id!=?',(parent,exclude or '')).fetchone()[0]
        else:
            sequence=db.execute('SELECT COALESCE(MAX(primary_sequence),-1)+1 FROM exhibits WHERE trust_id=? AND parent_id IS NULL',(trust,)).fetchone()[0];support=0
        if number:
            sequence,support=parse_exhibit_number(number)
            if bool(parent)!=bool(support):raise ValueError('Supporting numbers require a primary parent; primary numbers have no Roman suffix.')
            if parent and sequence!=row['primary_sequence']:raise ValueError('The supporting number must use its parent’s primary number.')
        if db.execute('SELECT 1 FROM exhibits WHERE trust_id=? AND primary_sequence=? AND support_sequence=? AND id!=?',(trust,sequence,support,exclude or '')).fetchone():raise ValueError('That Exhibit number is already used in this trust.')
        return sequence,support,exhibit_number(sequence,support)

    def import_exhibit(self,trust_id,source=None,description=None,parent_id=None,links=(),primary=None,needs_follow_up=False,follow_up_note='',number=None,_db=None,_created=None):
        source=Path(source) if source else None
        description=(description if description is not None else source.stem if source else '').strip()
        if not description:raise ValueError('Enter an Exhibit description.')
        if source and not source.is_file():raise ValueError('Select an existing source file.')
        key=uid();created=None
        try:
            with (closing(self.connect()) if _db is None else nullcontext(_db)) as db,(db if _db is None else nullcontext()):
                if _db is None:db.execute('BEGIN IMMEDIATE')
                self._minute_trust(db,trust_id)
                sequence,support,label=self._number_parts(db,trust_id,parent_id,number)
                db.execute('INSERT INTO exhibit_ids VALUES(?,?)',(key,'exhibit'));stamp=now()
                digest=checksum(source) if source else '0'*64;extension=source.suffix if source else ''
                db.execute('''INSERT INTO exhibits(id,trust_id,parent_id,primary_sequence,support_sequence,description,original_name,extension,managed_name,sha256,file_size,needs_follow_up,follow_up_note,created_at,modified_at,file_mode)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',(key,trust_id,parent_id,sequence,support,description,source.name if source else '',extension,'.pending-'+key,digest,source.stat().st_size if source else 0,int(needs_follow_up),follow_up_note,stamp,stamp,'shared' if source else 'manual'))
                row=self._exhibit(db,trust_id,key);self._set_exhibit_links(db,row,links,primary);row=self._exhibit(db,trust_id,key)
                name=self._filename(db,row) if source else '.manual-'+key
                if source:
                    folder=self.exhibit_folder(trust_id);folder.mkdir(parents=True,exist_ok=True)
                    name=available_name(folder,name,[r[0] for r in db.execute('SELECT managed_name FROM exhibits WHERE trust_id=? AND id!=?',(trust_id,key))])
                    created=folder/name;copy_verified(source,created,digest)
                    if _created is not None:_created.append(created)
                db.execute('UPDATE exhibits SET managed_name=?,file_identity=? WHERE id=?',(name,file_identity(created) if created else '',key))
                self._history(db,key,None,self._exhibit(db,trust_id,key),'Initial import' if source else 'Initial manual entry')
            return key
        except BaseException:
            if created:
                created.unlink(missing_ok=True)
            raise

    def import_exhibit_batch(self,trust_id,items):
        """One reviewed order, one write transaction; never partially import a batch."""
        created=[];keys=[]
        try:
            with closing(self.connect()) as db,db:
                db.execute('BEGIN IMMEDIATE')
                for item in items:
                    keys.append(self.import_exhibit(trust_id,item['source'],item.get('description'),parent_id=item.get('parent_id'),links=item.get('links',()),primary=item.get('primary'),number=item.get('number'),_db=db,_created=created))
            return keys
        except BaseException:
            for path in created:path.unlink(missing_ok=True)
            raise

    def reconnect_exhibit(self,trust_id,key,source):
        """Explicit owner choice; copy external replacements, never change original facts."""
        source=Path(source)
        if not source.is_file():raise ValueError('Select an existing file.')
        from .runtime_paths import safe_local_path
        source=safe_local_path(source);created=None
        try:
            with closing(self.connect()) as db,db:
                db.execute('BEGIN IMMEDIATE');before=self._exhibit(db,trust_id,key)
                folder=self.exhibit_folder(trust_id);folder.mkdir(parents=True,exist_ok=True)
                reserved=[r[0] for r in db.execute('SELECT managed_name FROM exhibits WHERE trust_id=? AND id!=?',(trust_id,key))]
                if source.parent==folder and source.name.casefold() not in {n.casefold() for n in reserved}:target=source
                else:
                    # Use the selected file's extension for this copy's name;
                    # the immutable original-import facts remain unchanged.
                    name=self._filename(db,{**before,'extension':source.suffix})
                    target=folder/available_name(folder,name,reserved);copy_verified(source,target,checksum(source));created=target
                first_attachment=before['file_mode']=='manual'
                if first_attachment:
                    # A fileless record has no original file facts yet. Initialize
                    # them once, under the same write transaction as the copy and
                    # audit. Restore the exact protection trigger before commit;
                    # no persistent schema change or migration is introduced.
                    if before['sha256']!='0'*64 or before['original_name'] or before['extension'] or before['file_size']:
                        raise ValueError('The fileless Exhibit has unexpected file metadata. Its original facts were preserved.')
                    trigger=db.execute("SELECT sql FROM sqlite_master WHERE type='trigger' AND name='fixed_exhibit'").fetchone()
                    if not trigger:raise ValueError('Exhibit file protection is unavailable. No attachment was saved.')
                    digest=checksum(source)
                    if checksum(target)!=digest:raise ValueError('File verification failed. No attachment was saved.')
                    db.execute('DROP TRIGGER fixed_exhibit')
                    db.execute('UPDATE exhibits SET original_name=?,extension=?,sha256=?,file_size=? WHERE id=?',
                        (source.name,source.suffix,digest,target.stat().st_size,key))
                    db.execute(trigger[0])
                db.execute("UPDATE exhibits SET managed_name=?,file_mode='shared',file_identity=?,modified_at=? WHERE id=?",(target.name,file_identity(target),now(),key))
                self._history(db,key,before,self._exhibit(db,trust_id,key),'First file attached' if first_attachment else 'Owner reconnected managed file; original checksum retained')
            return target
        except BaseException:
            if created:created.unlink(missing_ok=True)
            raise

    def update_exhibit(self,trust_id,key,description=None,links=None,primary=...,needs_follow_up=None,follow_up_note=None,expected_modified=None,parent_id=...,number=None):
        # Resolve external renames before entering the write transaction.
        original=self.get_exhibit(trust_id,key);path=None
        created=[];obsolete=[]
        try:
            return self._update_exhibit(trust_id,key,description,links,primary,needs_follow_up,follow_up_note,expected_modified,parent_id,number,original,path,created,obsolete)
        except BaseException:
            for candidate in created:candidate.unlink(missing_ok=True)
            raise

    def _update_exhibit(self,trust_id,key,description,links,primary,needs_follow_up,follow_up_note,expected_modified,parent_id,number,original,path,created,obsolete):
        with closing(self.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE');before=self._exhibit(db,trust_id,key)
            if expected_modified and expected_modified not in (before['modified_at'],original['modified_at']):raise ValueError('This Exhibit changed. Reopen it before saving.')
            parent=before['parent_id'] if parent_id is ... else parent_id
            children=[self._exhibit(db,trust_id,r[0]) for r in db.execute('SELECT id FROM exhibits WHERE parent_id=?',(key,))]
            previous=[before,*children]
            canonical={r['id']:self._filename(db,r) for r in previous if r.get('file_mode')!='manual'}
            if parent and children:raise ValueError('This primary Exhibit has supporting Exhibits. Reassign those children before making it supporting.')
            if parent==before['parent_id'] and not number:sequence,support=before['primary_sequence'],before['support_sequence']
            else:sequence,support,_=self._number_parts(db,trust_id,parent,number,key)
            text=before['description'] if description is None else description.strip()
            if not text:raise ValueError('Enter an Exhibit description.')
            desired_links=set(links) if links is not None else {(r['target_kind'],r['target_id']) for r in before['links']}
            old_primary=next(((r['target_kind'],r['target_id']) for r in before['links'] if r['id']==before['primary_link_id']),None)
            if (parent,sequence,support,text,needs_follow_up if needs_follow_up is not None else before['needs_follow_up'],follow_up_note if follow_up_note is not None else before['follow_up_note'],desired_links,old_primary if primary is ... else primary)==(before['parent_id'],before['primary_sequence'],before['support_sequence'],before['description'],before['needs_follow_up'],before['follow_up_note'],{(r['target_kind'],r['target_id']) for r in before['links']},old_primary):return []
            db.execute('UPDATE exhibits SET parent_id=?,primary_sequence=?,support_sequence=?,description=?,needs_follow_up=?,follow_up_note=?,modified_at=? WHERE id=?',
                (parent,sequence,support,text,before['needs_follow_up'] if needs_follow_up is None else int(needs_follow_up),before['follow_up_note'] if follow_up_note is None else follow_up_note,now(),key))
            for child in children:
                db.execute('UPDATE exhibits SET primary_sequence=?,modified_at=? WHERE id=?',(sequence,now(),child['id']))
                self._history(db,child['id'],child,self._exhibit(db,trust_id,child['id']),'Parent Exhibit number corrected')
            pairs=[(r['target_kind'],r['target_id']) for r in before['links']] if links is None else links
            if primary is ...:primary=next(((r['target_kind'],r['target_id']) for r in before['links'] if r['id']==before['primary_link_id']),None)
            self._set_exhibit_links(db,before,pairs,primary)
            for old in previous:
                if old.get('file_mode')=='manual' or old['managed_name']!=canonical[old['id']]:continue
                current=self._exhibit(db,trust_id,old['id']);name=self._filename(db,current)
                if name==old['managed_name']:continue
                try:old_path=managed_exhibit_path(self.exhibit_root(),old)
                except (OSError,ValueError):continue  # Missing/ambiguous files never prevent metadata edits.
                if claimed_by_another(db,old,old_path):continue
                if old_path.name!=old['managed_name']:
                    db.execute('UPDATE exhibits SET managed_name=? WHERE id=?',(old_path.name,old['id']))
                    continue  # An owner-chosen filename is independent of metadata.
                if old_path.is_file():
                    new_path=old_path.with_name(name)
                    name=available_name(old_path.parent,name,[r[0] for r in db.execute('SELECT managed_name FROM exhibits WHERE trust_id=? AND id!=?',(trust_id,old['id']))]);new_path=old_path.with_name(name)
                    copy_verified(old_path,new_path,checksum(old_path));created.append(new_path);obsolete.append(old_path)
                    db.execute('UPDATE exhibits SET managed_name=?,file_identity=?,modified_at=? WHERE id=?',(name,file_identity(new_path),now(),old['id']))
                    if old['id']!=key:self._history(db,old['id'],old,self._exhibit(db,trust_id,old['id']),'Inherited filename reference updated')
            self._history(db,key,before,self._exhibit(db,trust_id,key),'Updated details / associations / numbering')
        warnings=[]
        for old_path in obsolete:
            try:old_path.unlink()
            except OSError:warnings.append('Updated metadata; former managed copy remains at '+str(old_path))
        return warnings

    def removal_summary(self,trust_id,kind,key,_db=None):
        if kind not in ('exhibit','minute','resolution'):raise ValueError('Unsupported removal type.')
        with (closing(self.connect()) if _db is None else nullcontext(_db)) as db:
            table={'exhibit':'exhibits','minute':'minutes','resolution':'minute_resolutions'}[kind]
            row=db.execute('SELECT * FROM '+table+' WHERE id=? AND trust_id=?',(key,trust_id)).fetchone()
            if not row:raise ValueError('This record is unavailable.')
            ids=[(kind,key)]
            if kind=='minute':ids += [('resolution',r[0]) for r in db.execute('SELECT id FROM minute_resolutions WHERE minute_id=?',(key,))]
            links=[]
            for typ,target in ids:
                for table in ('schedule_links','exhibit_links'):
                    if typ=='exhibit' and table=='exhibit_links':continue
                    links += [dict(r,source_table=table) for r in db.execute('SELECT * FROM '+table+' WHERE '+typ+'_id=?',(target,))]
            if kind=='exhibit':links += [dict(r,source_table='exhibit_links') for r in db.execute('SELECT * FROM exhibit_links WHERE exhibit_id=?',(key,))]
            for link in links:
                if link['source_table']=='schedule_links':
                    entry=db.execute('SELECT s.title FROM schedules s JOIN schedule_entries e ON e.schedule_id=s.id WHERE e.id=?',(link['entry_id'],)).fetchone()
                    link['summary']='Schedule entry'+(': '+entry[0] if entry and entry[0] else '')
                elif kind=='exhibit' and link['exhibit_id']==key:
                    if link['identity_id']:link['summary']='Entity: '+db.execute('SELECT name FROM identities WHERE id=?',(link['identity_id'],)).fetchone()[0]
                    elif link['minute_id']:link['summary']='Minute: '+str(db.execute('SELECT sequence FROM minutes WHERE id=?',(link['minute_id'],)).fetchone()[0])
                    else:link['summary']='Resolution: '+str(db.execute('SELECT local_number FROM minute_resolutions WHERE id=?',(link['resolution_id'],)).fetchone()[0])
                else:
                    exhibit=db.execute('SELECT description FROM exhibits WHERE id=?',(link['exhibit_id'],)).fetchone()
                    link['summary']='Exhibit: '+exhibit[0]
            children=[dict(r) for r in db.execute('SELECT * FROM exhibits WHERE parent_id=?',(key,))] if kind=='exhibit' else []
            return dict(record=dict(row),records=ids,links=links,children=children)

    def _unlink_removed(self,db,kind,key):
        for table,owner,field in (('schedule_links','schedule_entries','entry_id'),('exhibit_links','exhibits','exhibit_id')):
            if kind=='exhibit' and table=='exhibit_links':continue
            links=[dict(r) for r in db.execute('SELECT * FROM '+table+' WHERE '+kind+'_id=?',(key,))]
            for link in links:
                db.execute('UPDATE '+owner+' SET primary_link_id=NULL WHERE primary_link_id=?',(link['id'],))
                db.execute('DELETE FROM '+table+' WHERE id=?',(link['id'],))
                if table=='schedule_links':self._schedule_audit(db,link[field],dict(link),{},'Association removed with deleted '+kind)
                else:self._history(db,link[field],dict(link),self._exhibit(db,db.execute('SELECT trust_id FROM exhibits WHERE id=?',(link[field],)).fetchone()[0],link[field]),'Association removed with deleted '+kind)

    def remove_document_record(self,trust_id,kind,key,reason='',confirmed=False,review=None,_db=None,delete_file=True,_file_action=None):
        if not confirmed:raise ValueError('Confirm removal of this record.')
        if not isinstance(reason,str):raise ValueError('Use text for the optional explanation.')
        files=[];warnings=[]
        with (closing(self.connect()) if _db is None else nullcontext(_db)) as db,(db if _db is None else nullcontext()):
            if _db is None:db.execute('BEGIN IMMEDIATE')
            # Re-query under the write lock; explicit approval covers this exact summary.
            current=self.removal_summary(trust_id,kind,key,_db=db)
            if review is not None and current!=review:raise ValueError('Related records changed. Review the removal summary again.')
            record=current['record']
            if kind=='minute' and db.execute('SELECT 1 FROM minute_assets WHERE minute_id=?',(key,)).fetchone():raise ValueError('This Minute has direct Asset links. Explicitly unlink them before deleting; VOID preserves these historical associations.')
            snapshot=dict(current);snapshot['managed_file_action']=_file_action or ('remove' if delete_file else 'retain')
            if kind=='minute':snapshot['history']=[dict(r) for r in db.execute('SELECT * FROM minute_history WHERE minute_id=?',(key,))];snapshot['minute']=self._minute_snapshot(db,trust_id,key)
            elif kind=='exhibit':snapshot['history']=[dict(r) for r in db.execute('SELECT * FROM exhibit_history WHERE exhibit_id=?',(key,))];snapshot['exhibit']=self._exhibit(db,trust_id,key)
            else:snapshot['minute_history']=[dict(r) for r in db.execute('SELECT * FROM minute_history WHERE minute_id=?',(record['minute_id'],))]
            for typ,target in reversed(current['records']):
                row=record if target==key else dict(db.execute('SELECT * FROM minute_resolutions WHERE id=?',(target,)).fetchone())
                number=exhibit_number(row['primary_sequence'],row['support_sequence']) if typ=='exhibit' else str(row['sequence'] if typ=='minute' else row['local_number'])
                db.execute('INSERT INTO record_removals VALUES(?,?,?,?,?,?,?,?)',(target,typ,trust_id,row.get('minute_id'),number,now(),reason.strip(),json.dumps(snapshot,ensure_ascii=False)))
                self._unlink_removed(db,typ,target)
                if typ=='resolution':
                    db.execute('DELETE FROM minute_resolutions WHERE id=?',(target,))
                    if kind!='minute':self._minute_history(db,row['minute_id'],row,self._minute_snapshot(db,trust_id,row['minute_id']),'Resolution removed: '+reason.strip())
            if kind=='minute':
                db.execute('DELETE FROM minute_participants WHERE minute_id=?',(key,));db.execute('DELETE FROM minute_history WHERE minute_id=?',(key,));db.execute('DELETE FROM minutes WHERE id=?',(key,))
            elif kind=='exhibit':
                for child in current['children']:
                    sequence,_,_=self._number_parts(db,trust_id,None,None)
                    db.execute('UPDATE exhibits SET parent_id=NULL,primary_sequence=?,support_sequence=0,modified_at=? WHERE id=?',(sequence,now(),child['id']))
                    self._history(db,child['id'],child,self._exhibit(db,trust_id,child['id']),'Promoted after parent removal')
                try:
                    path=managed_exhibit_path(self.exhibit_root(),record)
                    if delete_file and record.get('file_mode')!='manual' and path.is_file():files.append(path)
                except (OSError,ValueError):warnings.append('Record removed; its file location could not be identified safely. No files in that location were deleted.')
                db.execute('UPDATE exhibits SET primary_link_id=NULL WHERE id=?',(key,));db.execute('DELETE FROM exhibit_links WHERE exhibit_id=?',(key,));db.execute('DELETE FROM exhibit_history WHERE exhibit_id=?',(key,));db.execute('DELETE FROM exhibits WHERE id=?',(key,))
            if db.execute('PRAGMA foreign_key_check').fetchall():raise ValueError('Removal would leave invalid references; no changes saved.')
        for path in files:
            try:path.unlink()
            except OSError:warnings.append('Record removed; its managed file remains at '+str(path))
        return warnings

    def remove_exhibit_batch(self,selection,reason='',confirmed=False,delete_files=False,review=None):
        if not confirmed:raise ValueError('Confirm deletion of the selected Exhibits.')
        selection=list(dict.fromkeys(tuple(pair) for pair in selection));staged=[];warnings=[]
        if not selection:raise ValueError('Select at least one Exhibit.')
        try:
            with closing(self.connect()) as db,db:
                db.execute('BEGIN IMMEDIATE')
                rows=[]
                for trust,key in selection:
                    summary=self.removal_summary(trust,'exhibit',key,_db=db)
                    if review is not None and summary!=review[key]:raise ValueError('Selected Exhibits changed. Review the selection again.')
                    rows.append(summary['record'])
                if delete_files:
                    for row in rows:
                        if row.get('file_mode')=='manual':continue
                        try:path=managed_exhibit_path(self.exhibit_root(),row)
                        except (OSError,ValueError):warnings.append('Link Unavailable: '+row['managed_name']+'; no file removed.');continue
                        if not path.is_file():continue
                        # Never remove a file still referenced by another Exhibit.
                        for other in db.execute('SELECT * FROM exhibits WHERE trust_id=? AND id!=?',(row['trust_id'],row['id'])):
                            other=dict(other)
                            if (other['trust_id'],other['id']) not in selection and other.get('file_mode')!='manual' and managed_exhibit_path(self.exhibit_root(),other)==path:
                                raise ValueError('This file is referenced by an unselected Exhibit. Keep its file or include that record.')
                        pending=path.with_name('.pending-removal-'+uid())
                        path.rename(pending);staged.append((path,pending))
                # Children selected for deletion go first. Unselected children are
                # retained using the existing promotion/history behavior.
                for row in sorted(rows,key=lambda r:not bool(r['parent_id'])):
                    self.remove_document_record(row['trust_id'],'exhibit',row['id'],reason,True,_db=db,delete_file=False,_file_action='remove' if delete_files else 'retain')
            for path,pending in staged:
                try:pending.unlink()
                except OSError:warnings.append('Record removed; managed copy remains at '+str(pending))
            return warnings
        except BaseException:
            for path,pending in reversed(staged):
                if pending.exists():pending.rename(path)
            raise
