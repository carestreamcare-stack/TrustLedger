# SPDX-License-Identifier: MPL-2.0
"""Whole-dataset rollback points, independent of durable working transactions.

Only complete, verified generations are published. The live database is materialized
only before opening a Registry or after all operations have left the session barrier.
No owner backup, export, external original or display preference is rolled back.
"""
from contextlib import closing, contextmanager
from functools import wraps
import hashlib
import inspect
import json
import os
from pathlib import Path
import shutil
import sqlite3
import threading
import uuid

DIRECTORY='.trustledger-session'


def digest(path):
    sha=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):sha.update(block)
    return sha.hexdigest()


def sync_file(path):
    with Path(path).open('r+b') as stream:os.fsync(stream.fileno())


def replace(source,target):
    if os.name=='nt':
        import ctypes
        move=ctypes.WinDLL('kernel32',use_last_error=True).MoveFileExW
        move.argtypes=[ctypes.c_wchar_p,ctypes.c_wchar_p,ctypes.c_uint]
        move.restype=ctypes.c_bool
        if not move(str(source),str(target),0x1|0x8):raise ctypes.WinError(ctypes.get_last_error())
    else:
        os.replace(source,target)
        fd=os.open(Path(target).parent,os.O_RDONLY)
        try:os.fsync(fd)
        finally:os.close(fd)


def atomic_json(path,value):
    pending=path.with_name(uuid.uuid4().hex+'.pending')
    try:
        with pending.open('x',encoding='utf-8') as stream:
            json.dump(value,stream,sort_keys=True);stream.flush();os.fsync(stream.fileno())
        replace(pending,path)
    finally:pending.unlink(missing_ok=True)


def check_database(path):
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok' or db.execute('PRAGMA foreign_key_check').fetchall():
            raise ValueError('Recovery database failed integrity verification. Saved checkpoints were retained.')
        sha=hashlib.sha256()
        def add(value):
            sha.update(json.dumps(value,ensure_ascii=False,separators=(',',':'),default=lambda item:{'blob':item.hex()}).encode());sha.update(b'\n')
        add(db.execute('PRAGMA user_version').fetchone())
        schema=db.execute('SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name').fetchall()
        for row in schema:add(row)
        for object_type,name,table_name,sql in schema:
            # Include rowids: Schedule presentation order uses them intentionally.
            if object_type!='table':continue
            quoted='"'+name.replace('"','""')+'"'
            if sql and 'WITHOUT ROWID' in sql.upper():
                columns=[r[1] for r in db.execute('PRAGMA table_info('+quoted+')')]
                order=','.join('"'+c.replace('"','""')+'"' for c in columns)
                rows=db.execute('SELECT * FROM '+quoted+' ORDER BY '+order)
            else:rows=db.execute('SELECT rowid,* FROM '+quoted+' ORDER BY rowid')
            add(name)
            for row in rows:add(row)
        return sha.hexdigest()


class SessionConnection(sqlite3.Connection):
    def close(self):
        try:return super().close()
        finally:
            if getattr(self,'session',None) is not None:
                self.session.connections-=1;self.session=None
    def __exit__(self,*args):
        changed=self.total_changes
        result=super().__exit__(*args)
        if args[0] is None and changed:self.session.changed=True
        return result


def operation(function):
    """Group nested registry/file operations before publishing their matching state."""
    @wraps(function)
    def call(self,*args,**kwargs):
        session=getattr(self,'session',None) or getattr(getattr(self,'registry',None),'session',None)
        if session is None:return function(self,*args,**kwargs)
        with session.operation():return function(self,*args,**kwargs)
    return call


def managed_change(function):
    @wraps(function)
    def call(self,*args,**kwargs):
        session=getattr(self,'session',None) or getattr(getattr(self,'registry',None),'session',None)
        if session is None:return function(self,*args,**kwargs)
        with session.operation():
            try:return function(self,*args,**kwargs)
            finally:session.changed=True
    return call


def registry_operations(cls):
    # Wrap reads too: local file-ID resolution can write locator metadata while
    # reading. Connection commits mark changes; plain reads do not snapshot.
    for name in {name for base in cls.__mro__ for name in vars(base)}:
        if name.startswith('_') or name in ('connect','initialize'):continue
        if isinstance(inspect.getattr_static(cls,name),(staticmethod,classmethod)):continue
        method=getattr(cls,name)
        if inspect.isfunction(method):setattr(cls,name,operation(method))
    return cls


class Session:
    def __init__(self,database):
        from .runtime_paths import safe_local_path
        self.database=safe_local_path(Path(database));self.root=self.database.parent
        self.home=safe_local_path(self.root/DIRECTORY);self.home.mkdir(exist_ok=True)
        for name in ('writer.lock','state.json','drafts.json','drafts-previous.json','blobs','generations','preserved'):
            safe_local_path(self.home/name)
        self.guard=threading.RLock();self.depth=0;self.changed=False;self.last_error='';self.recovered=False
        self.registry=None;self.closed=False;self.suspended=False;self.connections=0;self.drafts=[]
        self.lock=(self.home/'writer.lock').open('a+b')
        try:
            if os.name=='nt':
                import msvcrt
                if self.lock.seek(0,os.SEEK_END)==0:self.lock.write(b'0');self.lock.flush()
                self.lock.seek(0)
                msvcrt.locking(self.lock.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(self.lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            self.lock.close();raise ValueError('This dataset is already open in another TrustLedger window.')
        self.pointer=self.home/'state.json';self.state=None
        try:
            if self.pointer.exists():
                self.state=json.loads(self.pointer.read_text(encoding='utf-8'))
                if self.state.get('version')!=1 or self.state.get('database')!=self.database.name:
                    raise ValueError('Unsupported recovery metadata. Existing files were retained.')
                if self.state.get('retired'):
                    # Explicit removal ends this dataset identity. Preserve its
                    # evidence without letting a new registry adopt the old Save.
                    retired=safe_local_path(self.home/'retired'/uuid.uuid4().hex)
                    retired.mkdir(parents=True)
                    for name in ('state.json','blobs','generations','drafts.json','drafts-previous.json','preserved'):
                        source=safe_local_path(self.home/name)
                        if source.exists():source.rename(retired/name)
                    self.state=None
                    return
                # Verify the saved checkpoint independently, even when recovering work.
                self.read_generation(self.state['saved'])
                # Reject unsupported checkpoint formats before recovery can replace
                # any working database or managed file. Schema 17 is the sole
                # supported checkpoint upgrade into the current application schema.
                from .backend import SCHEMA_VERSION
                for key in set(self.state.get(field) for field in ('saved','current','previous'))-{None}:
                    # Corrupt current/previous generations retain the established
                    # recovery fallback; the saved checkpoint is always required.
                    try:manifest=self.read_generation(key)
                    except (OSError,ValueError,sqlite3.Error):
                        if key==self.state['saved']:raise
                        continue
                    with closing(sqlite3.connect(self.blob(manifest['database']).as_uri()+'?mode=ro',uri=True)) as db:
                        version=db.execute('PRAGMA user_version').fetchone()[0]
                    if version not in (17,18,SCHEMA_VERSION):
                        raise ValueError('Recovery checkpoint schema is incompatible. Working data and checkpoints were retained; no recovery was applied.')
                if self.state['active']:
                    candidates=list(dict.fromkeys([self.state['current'],self.state.get('previous'),self.state['saved']]))
                    for key in candidates:
                        if key is None:continue
                        try:self.read_generation(key)
                        except (OSError,ValueError,sqlite3.Error):continue
                        break
                    else:raise ValueError('No valid recovery checkpoint is available. Existing data was retained.')
                    state={**self.state,'current':key,'previous':None}
                    self.publish(state)  # Intent first; an interrupted restore repeats on startup.
                    self.materialize(key);self.recovered=True
                for journal in (self.home/'drafts.json',self.home/'drafts-previous.json'):
                    if not journal.exists():continue
                    try:
                        draft=json.loads(journal.read_text(encoding='utf-8'))
                        if draft.get('generation')==self.state['current'] and draft.get('epoch')==self.state.get('draft_epoch'):
                            self.drafts=draft['editors'];break
                    except (OSError,ValueError,KeyError):pass
        except BaseException:
            self.release();raise

    @property
    def managed_roots(self):
        return tuple(self.database.stem+suffix for suffix in ('-exhibits','-certificates','-minute-crests','-files'))+('glossary','personal-templates','imported-external')

    def inventory(self):
        from .runtime_paths import safe_local_path
        result={}
        for name in self.managed_roots:
            folder=safe_local_path(self.root/name)
            if not folder.exists():continue
            for path in folder.rglob('*'):
                safe_local_path(path)
                if path.is_file():result[path.relative_to(self.root).as_posix()]=digest(path)
        return result

    def file_stamp(self):
        from .runtime_paths import safe_local_path
        result={}
        for name in self.managed_roots:
            folder=safe_local_path(self.root/name)
            if not folder.exists():continue
            for path in folder.rglob('*'):
                safe_local_path(path)
                if path.is_file():
                    stat=path.stat();result[str(path)]=(stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns,stat.st_ino)
        return result

    def refresh_files(self):
        with self.guard:
            if self.closed or self.suspended:return
            try:
                if self.file_stamp()!=getattr(self,'last_file_stamp',None):
                    self.changed=True;self.checkpoint()
            except (OSError,ValueError) as exc:self.last_error='Managed-file recovery check failed: '+str(exc)

    def blob(self,key):
        if not isinstance(key,str) or len(key)!=64 or any(c not in '0123456789abcdef' for c in key):
            raise ValueError('Invalid recovery content key.')
        from .runtime_paths import safe_local_path
        return safe_local_path(self.home/'blobs'/key)

    def generation(self,key):
        if not isinstance(key,str) or len(key)!=32 or any(c not in '0123456789abcdef' for c in key):
            raise ValueError('Invalid recovery generation.')
        from .runtime_paths import safe_local_path
        return safe_local_path(self.home/'generations'/(key+'.json'))

    def read_generation(self,key):
        manifest=json.loads(self.generation(key).read_text(encoding='utf-8'))
        if manifest.get('version')!=1:raise ValueError('Unsupported recovery generation.')
        for relative,sha in manifest['files'].items():
            path=Path(relative)
            if path.is_absolute() or '..' in path.parts or not path.parts or path.parts[0] not in self.managed_roots:
                raise ValueError('Invalid managed recovery path.')
            if digest(self.blob(sha))!=sha:raise ValueError('Recovery file checksum failed.')
        db=self.blob(manifest['database'])
        if digest(db)!=manifest['database'] or check_database(db)!=manifest['logical']:
            raise ValueError('Recovery database checksum failed.')
        return manifest

    def put_blob(self,source,sha):
        target=self.blob(sha)
        if target.exists():
            if digest(target)!=sha:raise ValueError('Recovery content is damaged; saved checkpoint retained.')
            return
        pending=target.with_name(uuid.uuid4().hex+'.pending')
        try:
            shutil.copyfile(source,pending);sync_file(pending)
            if digest(pending)!=sha:raise ValueError('A managed file changed during checkpointing. Close its external editor and Save again.')
            replace(pending,target)
        finally:pending.unlink(missing_ok=True)

    def capture(self):
        if not self.database.is_file():raise ValueError('The working database is unavailable. No checkpoint was replaced or initialized.')
        (self.home/'blobs').mkdir(exist_ok=True);(self.home/'generations').mkdir(exist_ok=True)
        before=self.inventory();pending=self.home/(uuid.uuid4().hex+'.sqlite3')
        try:
            with closing(sqlite3.connect(self.database.as_uri()+'?mode=ro',uri=True)) as source,closing(sqlite3.connect(pending)) as target:
                source.backup(target)
                target.execute('PRAGMA journal_mode=DELETE')  # A blob never depends on WAL/SHM sidecars.
            logical=check_database(pending);sync_file(pending);dbhash=digest(pending)
            current=self.read_generation(self.state['current']) if self.state else None
            from .record_refinement import managed_exhibit_path
            missing=[]
            with closing(sqlite3.connect(pending)) as db:
                db.row_factory=sqlite3.Row
                for row in db.execute("SELECT * FROM exhibits WHERE file_mode!='manual'"):
                    try:accessible=managed_exhibit_path(self.root/(self.database.stem+'-exhibits'),row).is_file()
                    except (OSError,ValueError):accessible=False
                    if not accessible:missing.append(row['id'])
            if current and set(missing)-set(current.get('missing',[])):
                raise ValueError('A previously available Exhibit file is missing. Restore or reconnect it before saving; the last complete checkpoints were retained.')
            for relative,sha in before.items():self.put_blob(self.root/relative,sha)
            if before!=self.inventory():raise ValueError('Managed files changed during checkpointing. Save again after closing their editor.')
            if current and current['logical']==logical and current['files']==before:return self.state['current']
            self.put_blob(pending,dbhash)
            key=uuid.uuid4().hex
            atomic_json(self.generation(key),dict(version=1,database=dbhash,logical=logical,files=before,missing=missing))
            self.read_generation(key)
            return key
        finally:pending.unlink(missing_ok=True)

    def publish(self,state):
        atomic_json(self.pointer,state);self.state=state

    def upgrade_checkpoints(self):
        """Upgrade each rollback point independently; never save working edits implicitly.

        Immutable old generations and migration backups remain available until the
        complete replacement pointer is durable. An interruption before that point
        can retry the ordinary backed-up startup migration.
        """
        from .backend import SCHEMA_VERSION,continuity_schema
        from .minutes import signing_schema
        if not self.state:return
        replacements={}
        for key in dict.fromkeys(self.state.get(k) for k in ('saved','current','previous')):
            if key is None:continue
            manifest=self.read_generation(key)
            source=self.blob(manifest['database'])
            with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as db:
                version=db.execute('PRAGMA user_version').fetchone()[0]
            if version==SCHEMA_VERSION:continue
            if version not in (17,18):
                raise ValueError('Recovery checkpoint schema is incompatible. Checkpoints and migration backups were retained; no editing session was opened.')
            pending=self.home/(uuid.uuid4().hex+'.sqlite3')
            try:
                with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as old,closing(sqlite3.connect(pending)) as db:
                    old.backup(db)
                    with db:
                        db.execute('BEGIN EXCLUSIVE')
                        if version==17:
                            signing_schema(db)
                        continuity_schema(db)
                        db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
                logical=check_database(pending);sync_file(pending);sha=digest(pending)
                self.put_blob(pending,sha)
                replacement=uuid.uuid4().hex
                atomic_json(self.generation(replacement),{**manifest,'database':sha,'logical':logical})
                self.read_generation(replacement);replacements[key]=replacement
            finally:pending.unlink(missing_ok=True)
        if not replacements:return
        state={**self.state,**{field:replacements.get(self.state.get(field),self.state.get(field)) for field in ('saved','current','previous')}}
        if self.drafts:
            journal=self.home/'drafts.json'
            atomic_json(self.home/'drafts-previous.json',dict(generation=self.state['current'],epoch=self.state.get('draft_epoch'),editors=self.drafts))
            atomic_json(journal,dict(generation=state['current'],epoch=state.get('draft_epoch'),editors=self.drafts))
        self.publish(state)

    def start(self,registry):
        try:
            with self.guard:
                self.registry=registry
                self.upgrade_checkpoints()
                if self.state is None:
                    key=self.capture()
                    self.publish(dict(version=1,database=self.database.name,saved=key,current=key,previous=None,active=True))
                else:self.publish({**self.state,'active':True})
                registry.session=self
                self.last_file_stamp=self.file_stamp()
        except BaseException:
            self.release();raise
        return self

    @contextmanager
    def operation(self):
        with self.guard:
            if self.closed or self.suspended:raise ValueError('The dataset is closing or transferring. No changes were made.')
            self.depth+=1
            try:yield
            finally:
                self.depth-=1
                if not self.depth and self.changed:self.checkpoint()

    def checkpoint(self,force=False):
        with self.guard:
            if self.suspended or self.closed:return
            try:
                key=self.capture()
                if key!=self.state['current']:
                    self.publish({**self.state,'previous':self.state['current'],'current':key,'active':True})
                    self.collect()
                self.changed=False;self.last_error=''
                self.last_file_stamp=self.file_stamp()
            except (OSError,ValueError,sqlite3.Error) as exc:
                self.last_error='Recovery checkpoint failed: '+str(exc)
                if force:raise

    @property
    def dirty(self):return self.changed or bool(self.last_error) or bool(self.drafts) or self.state['saved']!=self.state['current']

    def journal_drafts(self,editors):
        with self.guard:
            if self.closed or self.suspended:return
            value=dict(generation=self.state['current'],epoch=self.state.get('draft_epoch'),editors=editors)
            existing=self.home/'drafts.json'
            if existing.exists():
                try:previous=json.loads(existing.read_text(encoding='utf-8'))
                except (OSError,ValueError):previous=None
                if previous is not None:atomic_json(self.home/'drafts-previous.json',previous)
            atomic_json(self.home/'drafts.json',value)
            self.drafts=editors

    def save(self):
        with self.guard:
            if self.drafts:raise ValueError('Apply the open editor drafts before saving the dataset.')
            self.checkpoint(force=True)
            self.read_generation(self.state['current'])
            self.publish({**self.state,'saved':self.state['current'],'draft_epoch':uuid.uuid4().hex})
            try:self.collect()
            except OSError:pass  # Cleanup is retried; it cannot undo a successful Save.

    def materialize(self,key):
        """No Registry connection may be open here. Preserve displaced bytes privately."""
        from .runtime_paths import safe_local_path
        manifest=self.read_generation(key)
        if self.registry is not None:
            from .backend import SCHEMA_VERSION
            with closing(sqlite3.connect(self.blob(manifest['database']).as_uri()+'?mode=ro',uri=True)) as db:
                if db.execute('PRAGMA user_version').fetchone()[0]!=SCHEMA_VERSION:
                    raise ValueError('Recovery checkpoint schema is incompatible; working data was not replaced.')
        actual=self.inventory()
        preserved=self.home/'preserved'/uuid.uuid4().hex
        def install(path,sha):
            safe_local_path(path)
            if path.exists() and digest(path)==sha:return
            if path.exists():
                copy=preserved/path.relative_to(self.root);copy.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(path,copy);sync_file(copy)
            path.parent.mkdir(parents=True,exist_ok=True)
            pending=path.with_name('.recovery-'+uuid.uuid4().hex)
            try:
                shutil.copyfile(self.blob(sha),pending);sync_file(pending);replace(pending,path)
            finally:pending.unlink(missing_ok=True)
        # Stage/install files first; state.json makes any partial activation repeatable.
        for relative,sha in manifest['files'].items():install(self.root/relative,sha)
        for relative in actual.keys()-manifest['files'].keys():
            path=safe_local_path(self.root/relative);copy=preserved/relative;copy.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(path,copy);sync_file(copy);path.unlink()
        # SQLite journal sidecars belong to the displaced working DB, never the checkpoint.
        for suffix in ('-journal','-wal','-shm'):
            side=safe_local_path(Path(str(self.database)+suffix))
            if side.exists():
                preserved.mkdir(parents=True,exist_ok=True);shutil.copyfile(side,preserved/side.name);sync_file(preserved/side.name);side.unlink()
        install(self.database,manifest['database'])
        check_database(self.database)

    def discard(self):
        with self.guard:
            if self.depth:raise ValueError('Wait for the current operation before discarding changes.')
            if self.connections:raise ValueError('Wait for open database operations before discarding changes.')
            self.read_generation(self.state['saved'])
            self.publish({**self.state,'current':self.state['saved'],'previous':None,'active':True,'draft_epoch':uuid.uuid4().hex})
            self.drafts=[]
            self.suspended=True
            try:self.materialize(self.state['saved'])
            except (OSError,ValueError,sqlite3.Error) as exc:
                raise ValueError('Discard was interrupted. Close and reopen TrustLedger to finish restoring the saved checkpoint. Further editing is paused. '+str(exc)) from exc
            self.suspended=False
            self.changed=False;self.last_error=''
            self.publish({**self.state,'active':False})

    def collect(self):
        # Only known immutable content created by this module is collected.
        keys={self.state[k] for k in ('saved','current','previous') if self.state.get(k)}
        keep=set()
        for key in keys:
            manifest=self.read_generation(key);keep.add(manifest['database']);keep.update(manifest['files'].values())
        for path in (self.home/'generations').glob('*.json'):
            if path.stem not in keys and len(path.stem)==32:path.unlink()
        for path in (self.home/'blobs').iterdir():
            if len(path.name)==64 and path.name not in keep:path.unlink()

    def close(self):
        with self.guard:
            if self.closed:return
            if not self.suspended:
                self.checkpoint()
                if not self.last_error:
                    try:self.publish({**self.state,'active':False})
                    except OSError as exc:self.last_error=str(exc)
                    finally:self.release()
                    return
            # Forced/programmatic shutdown after an I/O failure leaves active=True
            # so startup uses the last verified generation, never partial work.
            self.release()

    def release(self):
        if not self.closed:
            self.closed=True
            if getattr(self,'registry',None) is not None:self.registry.session=None
            if os.name=='nt':
                import msvcrt
                self.lock.seek(0);msvcrt.locking(self.lock.fileno(),msvcrt.LK_UNLCK,1)
            self.lock.close()

