# SPDX-License-Identifier: MPL-2.0
"""Offline inventory, verified portable snapshots and owner-requested removal.

No schema migration, application import, source execution or name-based identity merge.
"""
from contextlib import closing,contextmanager
from datetime import datetime,timezone
import hashlib,json,os,re,shutil,sqlite3,stat,sys,tempfile,time,uuid,zipfile
from pathlib import Path,PurePosixPath
from .runtime_paths import safe_local_path,resource_path,location_file,VERSION
from .data_transfer import CONFIG

FORMAT=1
MAX_FILES=100000
MAX_BYTES=100*1024**3
KNOWN=('backups','exports','generated-previews','personal-templates','preserved-environments','imported-external','glossary')


def digest(path):
    with Path(path).open('rb') as stream:return stream_digest(stream)


def stream_digest(stream):
    # Keep source compatibility with Python 3.10 (file_digest arrived in 3.11).
    sha=hashlib.sha256()
    for chunk in iter(lambda:stream.read(1024*1024),b''):sha.update(chunk)
    return sha.hexdigest()


def read_db(path):return sqlite3.connect(Path(path).as_uri()+'?mode=ro',uri=True,timeout=5)


def check_db(db):
    if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok' or db.execute('PRAGMA foreign_key_check').fetchall():
        raise ValueError('Database integrity verification failed; originals were retained.')


def logical_digest(db):
    sha=hashlib.sha256()
    for line in db.iterdump():sha.update(line.encode('utf-8'));sha.update(b'\n')
    return sha.hexdigest()


def files_under(folder,include_recovery=False):
    folder=safe_local_path(Path(folder))
    if folder.is_file():return [folder]
    if not folder.exists():return []
    files=[]
    def denied(error):raise error
    for current,dirs,names in os.walk(folder,followlinks=False,onerror=denied):
        if not include_recovery:dirs[:]=[name for name in dirs if name!='.trustledger-session']
        for name in (*dirs,*names):safe_local_path(Path(current)/name)
        files.extend(Path(current)/name for name in names)
    return sorted(files)


def category(path,database):
    relative=path.relative_to(database.parent);top=relative.parts[0]
    if path==database or path.name in (database.name+'-wal',database.name+'-shm',database.name+'-journal'):return 'Database'
    if top=='.trustledger-session':return 'Recovery checkpoints and editor drafts'
    if top in (CONFIG,'portable-reference-map.json','portable-restore-report.json','table-display.json','.trustledger-registry-location.json'):return 'Local settings'
    for suffix,label in (('-certificates','Certificates'),('-exhibits','Exhibits and attachments'),('-minute-crests','Minutes crests'),('-files','Legacy uploaded documents')):
        if top==database.stem+suffix:return label
    if top in KNOWN:return top.replace('-',' ').title()
    return 'Unclassified — preserved in export, not cleared'


def inventory(database,include_recovery=False,allow_missing=False):
    database=safe_local_path(Path(database));root=database.parent
    if not database.is_file() and not allow_missing:raise ValueError('The active database is unavailable.')
    if (root/'__init__.py').exists() or (root/'TrustLedger.exe').exists() or (root/'src').is_dir():
        raise ValueError('Personal data operations require a separate data folder, outside application/source files.')
    records=[]
    for path in files_under(root,include_recovery):
        label=category(path,database)
        records.append(dict(path=str(path),relative=path.relative_to(root).as_posix(),category=label,
                            managed=not label.startswith('Unclassified'),bytes=path.stat().st_size))
    return records


def environment_root(path,database):
    """Identify a separate environment by its selector/database, never by name alone."""
    root=database.parent
    for parent in (path if path.is_dir() else path.parent,*path.parents):
        if parent==root:break
        if not parent.is_relative_to(root):continue
        if (parent/CONFIG).is_file() or list(parent.glob('*.sqlite3')):return parent
    return None


def automatic_rollback(path,database):
    relative=path.relative_to(database.parent)
    if len(relative.parts)<2 or relative.parts[0]!='backups' or not re.fullmatch(r'before-portable-import-[0-9a-f]{32}',relative.parts[1]):return False
    # Old imports recorded ownership in the parent restoration report.
    try:
        report=json.loads((database.parent/'portable-restore-report.json').read_text())
        roots=[report.get('previous_data_backup'),*report.get('historical_rollback_roots',[])]
        return Path(*relative.parts[:2]).as_posix() in [str(p).replace('\\','/') for p in roots if p]
    except (OSError,ValueError):return False


def export_exclusion(relative,database):
    path=database.parent/relative;parts=Path(relative).parts
    if '.trustledger-session' in parts:return 'Local recovery checkpoints (rebuilt from the restored working dataset)'
    if parts[0]=='backups':return 'Historical rollback / backup tree, not the active dataset'
    if parts[0]=='preserved-environments':return 'Other preserved environments / historical settings; include datasets explicitly'
    if parts[0] in tuple(database.stem+s for s in ('-exhibits','-certificates','-minute-crests','-files'))+('imported-external',):return None
    if '.zip' in [s.casefold() for s in path.suffixes]:return 'Existing backup archive; not recursively included'
    for other in database.parent.glob('*.sqlite3'):
        if other!=database and parts[0] in tuple(other.stem+s for s in ('-exhibits','-certificates','-minute-crests','-files')):return 'Other data environment companion files; include its database explicitly'
    if path!=database and (path.suffix.lower() in ('.sqlite3','.sqlite','.db') or environment_root(path,database)):
        return 'Other data environment; include it explicitly'
    return None


def local_path(value):
    if not isinstance(value,str):return None
    value=value.strip()
    if value.startswith('file:'):
        from urllib.parse import urlparse,unquote
        url=urlparse(value)
        if url.netloc:return None
        value=unquote(url.path)
        if os.name=='nt':value=value.lstrip('/')
    if Path(value).is_absolute() or re.match(r'^[A-Za-z]:[\\/]',value):return value
    return None


def external_references(database):
    """Exact path-valued text/JSON values; never reinterpret ordinary prose or URLs."""
    root=Path(database).parent;found=set()
    def visit(value):
        if isinstance(value,dict):
            for child in value.values():visit(child)
        elif isinstance(value,list):
            for child in value:visit(child)
        elif isinstance(value,str):
            path=local_path(value)
            if path:
                if not Path(path).is_relative_to(root):found.add(path)
            elif value.startswith(('{','[')):
                try:visit(json.loads(value))
                except (ValueError,RecursionError):pass
    with closing(read_db(database)) as db:
        for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
            quoted='"'+table.replace('"','""')+'"'
            for row in db.execute('SELECT * FROM '+quoted):
                for value in row:visit(value)
    return sorted(found)


def application_side_documents():
    if getattr(sys,'frozen',False):return []
    package=Path(__file__).resolve().parent
    return [p for p in (package/'templates').glob('*.docx') if p.name not in ('Foreign Certificate of Trust.docx','Minute format.docx')]


def other_data_locations():
    from .runtime_paths import user_data_directory
    candidates=[Path(__file__).resolve().parent/'data']
    try:candidates.append(user_data_directory())
    except OSError:pass
    return candidates


def locations(database):
    """Metadata inventory only. Other discovered environments are not opened implicitly."""
    database=Path(database).absolute();root=database.parent
    from .runtime_paths import application_directory
    app=application_directory()
    entries=[('Application installation / source',app,'Application'),('Executable / Python interpreter',Path(sys.executable).absolute(),'Application'),
             ('Main personal-data directory',root,'Managed personal data'),('Active SQLite database',database,'Managed personal data')]
    for suffix,label in (('-exhibits','Exhibits and attachments'),('-certificates','Certificates and protected sources'),('-minute-crests','Minutes crests'),('-files','Legacy uploaded documents')):
        entries.append((label,root/(database.stem+suffix),'Managed personal data'))
    for name in KNOWN:entries.append((name.replace('-',' ').title(),root/name,'Managed personal data'))
    entries.append(('Automatic Save / crash recovery / preserved generations',root/'.trustledger-session','Managed personal data — included in Clear, excluded from portable export'))
    entries.append(('Saved data-folder selection',location_file(),'User setting — path only'))
    entries.append(('Column / pane / window preferences',location_file().parent/'table-display.json','Independent user interface configuration'))
    from .runtime_paths import legacy_location_file
    from .startup_diagnostics import log_path
    entries.append(('Legacy remembered data-folder selection',legacy_location_file(),'Other user configuration — review separately'))
    entries.append(('Bounded startup diagnostics (no record values)',log_path().parent,'Technical logs — outside selected dataset'))
    for prefix in ('.trustledger-restore-','.trustledger-before-restore-','.trustledger-import-'):
        for path in root.parent.glob(prefix+'*'):
            entries.append(('Import transaction artifact — review exact path',path,'Temporary operation data; cleanup failures must be reviewed'))
    temporary=Path(tempfile.gettempdir()).absolute()
    transient=[]
    for prefix in ('trustledger-preview-','trustledger-portable-','trustledger-import-check-','trustledger-clear-check-'):
        for folder in temporary.glob(prefix+'*'):
            if folder.is_dir():transient.extend(files_under(folder))
    entries.append(('Temporary previews / export staging (TrustLedger folders only)',temporary,'Transient — excluded; separate handling'))
    for prefix in ('trustledger-preview-','trustledger-portable-','trustledger-import-check-','trustledger-clear-check-'):
        for path in temporary.glob(prefix+'*'):
            if path.is_dir():entries.append(('Temporary preview / export staging',path,'Transient — outside selected dataset; may remain after a crash'))
    for path in application_side_documents():entries.append(('Application-side personal/historical template — review separately',path,'External — consent required'))
    for path in root.parent.glob('TrustLedger-import-backup-*'):
        if path.is_dir():entries.append(('Earlier full import backup — select separately',path,'Other environment — not selected'))
    for path in other_data_locations():
        if path!=root and path.is_dir():entries.append(('Other TrustLedger data location — review separately',path,'Other environment — not selected'))
    # Unknown active-folder contents are visible too; they are never inferred disposable.
    for path in root.iterdir():
        if category(path,database).startswith('Unclassified'):entries.append(('Other data-folder content — review export/removal scope',path,'Unclassified or additional environment — consent required'))
    mapping={}
    if (root/'portable-reference-map.json').is_file():mapping=json.loads((root/'portable-reference-map.json').read_text())
    for value in sorted(set(external_references(database))|set(mapping)):
        mapped=mapping.get(value)
        path=safe_local_path(root/mapped) if mapped else Path(value)
        if mapped and not path.is_relative_to(root):raise ValueError('A restored external reference redirects outside the data folder.')
        entries.append(('External reference'+(' — restored copy' if mapped else ''),path,'Managed restored copy' if mapped else 'External — consent required'))
    result=[]
    for title,path,kind in entries:
        try:files=transient if path==temporary else files_under(path,True);size=sum(p.stat().st_size for p in files);error=''
        except (ValueError,OSError) as exc:files=[];size=0;error=str(exc)
        result.append(dict(title=title,path=str(path),kind=kind,files=len(files),bytes=size,error=error,exists=path.exists()))
    return result


def stable_files(database,allow_missing=False):
    rows=inventory(database,allow_missing=allow_missing);result={}
    for row in rows:
        path=Path(row['path'])
        if not row['managed'] and path.suffix.lower() in ('.py','.pyc','.exe','.dll','.so','.dylib','.bat'):
            raise ValueError('Application/source files were found in the selected data folder. Select a dedicated personal-data environment; these files were not copied or removed.')
        if path.name.startswith('~$') or path.name.startswith('.~lock.'):
            raise ValueError('Save and close document editors before exporting or removing data.')
        if path.name.endswith(('-wal','-shm','-journal')):continue
        result[row['relative']]={**row,'sha256':digest(path)}
    return result


def directories_under(folder):
    return sorted(p.relative_to(folder).as_posix() for p in Path(folder).rglob('*') if '.trustledger-session' not in p.relative_to(folder).parts and p.is_dir() and safe_local_path(p))


def restored_relative(relative,old_name,new_name):
    path=PurePosixPath(relative)
    if path.is_absolute() or '..' in path.parts or '\\' in relative or ':' in relative or not path.parts or path.as_posix()!=relative:raise ValueError('Unsafe restored directory or file path.')
    parts=list(path.parts)
    if parts[0]==old_name:parts[0]=new_name
    elif parts[0].startswith(Path(old_name).stem+'-'):parts[0]=Path(new_name).stem+parts[0][len(Path(old_name).stem):]
    return Path(*parts)


def snapshot_database(source,target,*,logical=True):
    deadline=time.monotonic()+60
    def progress(*args):
        if time.monotonic()>deadline:raise ValueError('Database is busy. Close other TrustLedger windows and retry.')
    with closing(read_db(source)) as db,closing(sqlite3.connect(target)) as backup:
        db.backup(backup,pages=256,progress=progress);check_db(backup)
        return logical_digest(backup) if logical else None


def validate_payload(folder,database_name):
    database=safe_local_path(folder/database_name)
    with closing(read_db(database)) as db:
        check_db(db)
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if db.execute('PRAGMA user_version').fetchone()[0] in (17,18,19) and {'records','identities'}.issubset(tables):
            required=set('asset_profiles audit_entries deletion_log exhibit_history exhibit_ids exhibit_links exhibits identities legacy_record_map minute_assets minute_history minute_participants minute_record_ids minute_resolutions minute_sequences minutes party_profiles record_removals records relationships schedule_entries schedule_history schedule_links schedules tax_identifiers trust_profiles'.split())
            if required-tables:raise ValueError('Incomplete Foundation dataset; missing tables: '+', '.join(sorted(required-tables)))
        if 'exhibits' in tables:
            from .record_refinement import managed_exhibit_path,claimed_by_another
            db.row_factory=sqlite3.Row
            for row in db.execute('SELECT * FROM exhibits'):
                if dict(row).get('file_mode')=='manual':continue
                path=managed_exhibit_path(folder/(database.stem+'-exhibits'),dict(row))
                if claimed_by_another(db,dict(row),path):raise ValueError('An Exhibit reference is unavailable; its matching file belongs to another record.')
                if not path.is_relative_to(folder) or not path.is_file() or digest(path)!=row['sha256']:raise ValueError('A managed Exhibit is missing or changed. Restore a complete matching tree before export.')
        if 'supporting_files' in tables:
            for name,sha in db.execute('SELECT stored_name,checksum FROM supporting_files'):
                path=safe_local_path(folder/(database.stem+'-files')/name)
                if not path.is_relative_to(folder) or not path.is_file() or digest(path)!=sha:raise ValueError('A legacy uploaded document is missing or changed.')
        for kind,table,history,column in (('Minute','minutes','minute_history','minute_id'),('Schedule','schedules','schedule_history','subject_id')):
            if table not in tables or history not in tables:continue
            expected={row[0] for row in db.execute("SELECT DISTINCT "+column+" FROM "+history+" WHERE action=?",(kind+' document updated',))}
            condition=" WHERE active=1 AND deleted_at=''" if kind=='Schedule' else ''
            for key,trust in db.execute('SELECT id,trust_id FROM '+table+condition):
                path=folder/(database.stem+'-files')/'compositions'/(kind.lower()+'-'+key+'.json')
                if not path.exists():
                    if key in expected:raise ValueError(kind+' Composer document is missing: '+str(path))
                    continue
                try:
                    from composer_prototype import model
                    document=model.read_draft(path)
                    if document.get(kind.lower()+'_id')!=key or document['trust_id']!=trust or document['kind']!=kind:raise ValueError('Composer parent mismatch')
                except (OSError,ValueError,TypeError,KeyError,AttributeError) as exc:raise ValueError(kind+' Composer document is damaged: '+str(path)) from exc
    for metadata in (folder/(database.stem+'-certificates')).glob('*/links.json'):
        if not (metadata.parent/'Certificate of Trust.docx').is_file():raise ValueError('A Certificate working master is missing.')


def bind_exported_filenames(source,snapshot):
    """Resolve machine-local file IDs into portable names in the COPY only."""
    from .record_refinement import managed_exhibit_path,claimed_by_another
    with closing(read_db(source)) as original,closing(sqlite3.connect(snapshot)) as copied,copied:
        if 'file_identity' not in {r[1] for r in original.execute('PRAGMA table_info(exhibits)')}:return
        original.row_factory=sqlite3.Row
        for raw in original.execute("SELECT * FROM exhibits WHERE file_mode='shared'"):
            row=dict(raw);path=managed_exhibit_path(source.parent/(source.stem+'-exhibits'),row)
            if claimed_by_another(original,row,path):raise ValueError('An Exhibit reference is unavailable; reconnect its intended file before export.')
            if path.is_file():copied.execute('UPDATE exhibits SET managed_name=?,file_identity=? WHERE id=?',(path.name,'',row['id']))


@contextmanager
def export_staging(destination):
    stage=Path(tempfile.mkdtemp(prefix='trustledger-portable-'))
    try:yield stage
    finally:
        try:
            safe_local_path(stage)
            for path in stage.rglob('*'):safe_local_path(path)
            shutil.rmtree(stage)
        except (OSError,ValueError) as exc:
            raise ValueError('Export staging cleanup failed; personal-data files remain at '+str(stage)+'. Selected ZIP location: '+str(destination)+'. '+str(exc)) from exc


def export_all(database,destination,*,additional_databases=(),external_files=(),settings_path=None):
    database=safe_local_path(Path(database));destination=safe_local_path(Path(destination))
    sources=[database,*map(lambda p:safe_local_path(Path(p)),additional_databases)]
    if len({p.parent for p in sources})!=len(sources):raise ValueError('Select each independent data folder only once.')
    for first in sources:
        if destination.is_relative_to(first.parent):raise ValueError('Save the portable ZIP outside every selected data folder, such as on a USB drive.')
        for second in sources:
            if first!=second and first.parent.is_relative_to(second.parent) and not export_exclusion(first.relative_to(second.parent),second):raise ValueError('Select separate, non-overlapping data environments.')
    if destination.exists():raise ValueError('Choose a new archive filename; existing exports are never replaced.')
    destination.parent.mkdir(parents=True,exist_ok=True)
    report=dict(format='TrustLedger personal data',format_version=FORMAT,application=VERSION,created=datetime.now(timezone.utc).isoformat(),environments=[],files={},external=[],warnings=[])
    # Work outside the source. No migration or persistent source backup is created.
    with export_staging(destination) as stage:
        for index,source in enumerate(sources):
            before=stable_files(source);all_directories=directories_under(source.parent)
            directories=[p for p in all_directories if not export_exclusion(Path(p)/'.directory',source)]
            excluded={name:export_exclusion(name,source) for name in before if export_exclusion(name,source)}
            report['warnings'].extend('Excluded from active dataset: '+str(source.parent/name)+' — '+reason for name,reason in excluded.items())
            recovery=source.parent/'.trustledger-session'
            if recovery.exists():report['warnings'].append('Excluded local recovery store: '+str(recovery)+'; working records and managed documents are included, older Save checkpoints are not portable.')
            if len(before)+len(directories)>MAX_FILES:raise ValueError('The selected data environment exceeds the file/directory limit.')
            base=stage/'environments'/str(index);base.mkdir(parents=True)
            logical=snapshot_database(source,base/source.name)
            for relative,row in before.items():
                if relative==source.name or relative in excluded:continue
                target=base/relative;target.parent.mkdir(parents=True,exist_ok=True)
                if target.suffix.lower()=='.sqlite3':snapshot_database(Path(row['path']),target)
                else:shutil.copyfile(row['path'],target)
            bind_exported_filenames(source,base/source.name)
            validate_payload(base,source.name)
            with closing(read_db(base/source.name)) as db:
                schema=db.execute('PRAGMA user_version').fetchone()[0]
                foundation='minutes' in {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            with closing(read_db(source)) as db:
                if logical_digest(db)!=logical:raise ValueError('Database changed during export; retry after closing other windows.')
            if stable_files(source)!=before or directories_under(source.parent)!=all_directories:raise ValueError('Personal files changed during export; retry after closing editors.')
            report['environments'].append(dict(id=str(index),source=str(source.parent),database=source.name,logical_sha256=logical,schema=schema,foundation=foundation,source_files=before,directories=directories,excluded_files=excluded))
        known_refs={p for source in sources for p in external_references(source)}|{str(p) for p in application_side_documents()}
        for value in sorted(set(map(str,external_files))):
            source=safe_local_path(Path(value))
            if any(source.is_relative_to(p.parent) and not export_exclusion(source.relative_to(p.parent),p) for p in sources):raise ValueError('This file is already inside a selected data environment.')
            if source.suffix.lower() in ('.exe','.dll','.py','.pyc','.bat','.so','.dylib'):raise ValueError('Application executables and source code are not portable personal documents.')
            if not source.is_file():raise ValueError('An approved external reference is unavailable: '+value)
            before=digest(source);target=stage/'external'/(uuid.uuid4().hex+'-'+source.name);target.parent.mkdir(exist_ok=True)
            shutil.copyfile(source,target)
            if digest(target)!=before or digest(source)!=before:raise ValueError('External file changed during export.')
            report['external'].append(dict(source=value,member=target.relative_to(stage).as_posix()))
        excluded=known_refs-set(map(str,external_files))
        report['warnings'].extend('External reference not included: '+p for p in sorted(excluded))
        report['warnings'].append('Paths embedded in prose, Word links or arbitrary archives are not rewritten or automatically followed. Review them separately.')
        if settings_path is not None and Path(settings_path).is_file():
            target=stage/'settings'/'original-location.json';target.parent.mkdir();shutil.copyfile(settings_path,target)
        for path in files_under(stage):report['files'][path.relative_to(stage).as_posix()]=dict(sha256=digest(path),bytes=path.stat().st_size)
        pending=destination.with_name(destination.name+'.pending-'+uuid.uuid4().hex)
        created=False
        try:
            with zipfile.ZipFile(pending,'x',compression=zipfile.ZIP_DEFLATED) as archive:
                for name in report['files']:archive.write(stage/name,name)
                archive.writestr('manifest.json',json.dumps(report,indent=2))
            verify_archive(pending)
            # Exclusive creation cannot overwrite an archive appearing during export.
            with pending.open('rb') as incoming,destination.open('xb') as outgoing:
                created=True;shutil.copyfileobj(incoming,outgoing);outgoing.flush();os.fsync(outgoing.fileno())
            verify_archive(destination)
        except BaseException as exc:
            if created:
                try:destination.unlink(missing_ok=True)
                except OSError as cleanup:raise ValueError('Incomplete export retained at '+str(destination)+': '+str(cleanup)) from exc
            raise
        finally:
            try:pending.unlink(missing_ok=True)
            except OSError as exc:raise ValueError('Temporary export archive retained at '+str(pending)+': '+str(exc)) from exc
    return report


def verify_archive(path):
    with zipfile.ZipFile(path) as archive:
        names=archive.namelist()
        if len(names)!=len(set(names)) or len(names)>MAX_FILES:raise ValueError('Duplicate or excessive archive entries.')
        if sum(i.file_size for i in archive.infolist())>MAX_BYTES:raise ValueError('Archive exceeds the 100 GiB safety limit.')
        for item in archive.infolist():
            parts=PurePosixPath(item.filename)
            if parts.is_absolute() or '..' in parts.parts or '\\' in item.filename or ':' in item.filename or item.filename!=parts.as_posix() or stat.S_ISLNK(item.external_attr>>16):raise ValueError('Unsafe archive pathname or symbolic link.')
        report=json.loads(archive.read('manifest.json'))
        if report.get('format')!='TrustLedger personal data' or report.get('format_version')!=FORMAT:raise ValueError('Unsupported portable archive format.')
        if set(names)!=set(report['files'])|{'manifest.json'}:raise ValueError('Archive manifest does not match its files.')
        for name,expected in report['files'].items():
            with archive.open(name) as stream:sha=stream_digest(stream)
            if sha!=expected['sha256'] or archive.getinfo(name).file_size!=expected['bytes']:raise ValueError('Archive checksum verification failed.')
        return report


def restore_file_plan(report,old_name,new_name):
    """Resolve archive members before extraction; preserve earlier settings snapshots."""
    plan={};claimed={}
    # Primary records retain their paths, including any previously restored files.
    for name in sorted(report['files'],key=lambda n:(not n.startswith('environments/0/'),n)):
        if name.startswith('environments/0/'):
            target=restored_relative(name.removeprefix('environments/0/'),old_name,new_name)
        elif name.startswith('environments/'):
            target=Path('preserved-environments')/name.removeprefix('environments/')
        elif name.startswith('external/'):
            target=Path('imported-external')/PurePosixPath(name).name
        else:target=Path('preserved-environments')/name
        key=target.as_posix().casefold();previous=claimed.get(key)
        if previous:
            same=report['files'][previous]['sha256']==report['files'][name]['sha256']
            if not same and name.startswith('settings/'):
                # A new path-only snapshot must not overwrite its preserved predecessor.
                target=target.with_name(target.stem+'-'+report['files'][name]['sha256']+target.suffix)
                key=target.as_posix().casefold();previous=claimed.get(key)
                same=previous and report['files'][previous]['sha256']==report['files'][name]['sha256']
            if previous:
                if same and target.as_posix()==plan[previous].as_posix():continue
                raise ValueError('Backup contains conflicting restored file paths. No destination records were replaced. Keep the backup and contact support.')
        claimed[key]=name;plan[name]=target
    for target in plan.values():
        if any(parent.as_posix().casefold() in claimed for parent in target.parents if parent!=Path('.')):
            raise ValueError('Backup contains a file/folder path conflict. No destination records were replaced.')
    for environment in report.get('environments',[]):
        for relative in environment.get('directories',[]):
            directory=restored_relative(relative,old_name,new_name) if environment['id']=='0' else Path('preserved-environments')/environment['id']/restored_relative(relative,'','')
            if directory.as_posix().casefold() in claimed:raise ValueError('Backup contains a file/folder path conflict. No destination records were replaced.')
    return plan



def tree_fingerprints(folder):
    return {p.relative_to(folder).as_posix():digest(p) for p in files_under(folder,True)}


def transaction_file(destination):
    return destination.parent/('.trustledger-import-control-'+hashlib.sha256(os.path.normcase(str(destination)).encode()).hexdigest()[:20]+'.json')


def remove_import_tree(path,parent,prefix):
    path=safe_local_path(Path(path));parent=safe_local_path(parent)
    if path.parent!=parent or not re.fullmatch(re.escape(prefix)+r'[0-9a-f]{32}',path.name):raise ValueError('Unsafe temporary import cleanup path: '+str(path))
    for child in path.rglob('*'):safe_local_path(child)
    if path.exists():shutil.rmtree(path)


def recover_restore(destination):
    """Finish or reverse only a specifically journaled, closed-dataset import."""
    destination=safe_local_path(Path(destination));control=transaction_file(destination)
    if not control.exists():return dict(warnings=[],retained_paths=[])
    state=json.loads(control.read_text());stage=safe_local_path(Path(state['stage']));old=safe_local_path(Path(state['old'])) if state.get('old') else None
    if state.get('destination')!=str(destination) or stage.parent!=destination.parent or not re.fullmatch(r'\.trustledger-restore-[0-9a-f]{32}',stage.name) or old and (old.parent!=destination.parent or not re.fullmatch(r'\.trustledger-before-restore-[0-9a-f]{32}',old.name)):
        raise ValueError('Invalid import transaction metadata; nothing was removed: '+str(control))
    if state['phase']!='verified' and old and old.exists():
        if tree_fingerprints(old)!=state['original']:raise ValueError('Prior import tree changed; retained for review: '+str(old))
        if destination.exists():
            if tree_fingerprints(destination)!=state['expected']:raise ValueError('Interrupted import destination changed; retained alongside '+str(old))
            destination.rename(stage)
        old.rename(destination)
    elif state['phase']=='prepared' and old is None and destination.exists() and not stage.exists():
        if tree_fingerprints(destination)!=state['expected']:raise ValueError('Interrupted import destination changed; retained for review: '+str(destination))
        destination.rename(stage)
    warnings=[];retained=[]
    for path,prefix in ((old,'.trustledger-before-restore-'),(stage,'.trustledger-restore-')):
        if path and path.exists():
            try:
                if path==old and any(state['original'].get(name)!=sha for name,sha in tree_fingerprints(path).items()):raise ValueError('Prior tree changed after verification')
                remove_import_tree(path,destination.parent,prefix)
            except (OSError,ValueError) as exc:
                retained.append(str(path));warnings.append('Temporary import data retained at '+str(path)+': '+str(exc))
    if not retained:
        try:control.unlink()
        except OSError as exc:retained.append(str(control));warnings.append('Import control file retained at '+str(control)+': '+str(exc))
    else:retained.append(str(control))
    retained_files=[]
    for name in retained:
        try:retained_files.extend(str(p) for p in files_under(Path(name),True))
        except (OSError,ValueError) as exc:warnings.append('Could not completely inventory retained path '+name+': '+str(exc))
    return dict(warnings=warnings,retained_paths=retained,retained_files=sorted(set(retained_files)))


def ensure_writer_closed(database):
    lock=database.parent/'.trustledger-session'/'writer.lock'
    if lock.exists():
        with lock.open('r+b') as stream:
            try:
                if os.name=='nt':
                    import msvcrt
                    msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1);stream.seek(0);msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
                else:
                    import fcntl
                    fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB);fcntl.flock(stream,fcntl.LOCK_UN)
            except OSError:raise ValueError('Close the dataset writer before import or removal.') from None
    if database.exists():
        with closing(sqlite3.connect(database,timeout=0)) as db:db.execute('BEGIN EXCLUSIVE');db.rollback()

def preserved_during_replacement(path,database):
    """Keep separately owned files and cosmetic preferences, never old managed content."""
    relative=path.relative_to(database.parent)
    if relative.as_posix()=='table-display.json':return 'Existing local interface preferences'
    if relative.parts[0]=='preserved-environments' or (len(relative.parts)>1 and relative.parts[0]=='backups' and re.fullmatch(r'before-portable-import-[0-9a-f]{32}',relative.parts[1])):return None
    if relative.parts[0]=='backups' and len(relative.parts)>1 and re.fullmatch(r'trustledger-\d{8}T\d{12}Z(?:\.sqlite3|-(?:exhibits|certificates|minute-crests|files)|\.files\.json)',relative.parts[1]):return None
    if category(path,database).startswith('Unclassified'):return 'Unrelated file or independent environment'
    if user_backup(relative,database):return 'Separately owned user backup/archive'
    return None


def verify_import_archive(archive_path):
    """Exercise the same complete staging validation before offering replacement."""
    before=digest(archive_path);report=verify_archive(archive_path)
    temporary=Path(tempfile.mkdtemp(prefix='trustledger-import-check-'))
    try:
        restore_all(archive_path,temporary/'dataset',expected_archive_sha256=before)
        if digest(archive_path)!=before:raise ValueError('The selected backup changed during verification.')
    finally:
        try:remove_import_tree_check(temporary)
        except (OSError,ValueError) as exc:raise ValueError('Import verification files retained at '+str(temporary)+': '+str(exc)) from exc
    return dict(report,verified_archive_sha256=before)


def remove_import_tree_check(path):
    safe_local_path(path)
    for child in path.rglob('*'):safe_local_path(child)
    shutil.rmtree(path)


def restore_all(archive_path,destination,*,replace=False,database_name=None,expected_archive_sha256=None):
    archive_path=safe_local_path(Path(archive_path));destination=safe_local_path(Path(destination))
    if destination.parent==destination.parent.parent:
        raise ValueError('Choose a data folder inside a writable local folder. Import needs to stage files beside it and cannot stage at a drive root.')
    if archive_path.is_relative_to(destination):raise ValueError('Keep the import archive outside the destination.')
    if expected_archive_sha256 and digest(archive_path)!=expected_archive_sha256:raise ValueError('The selected backup changed after verification. Verify it again before replacement.')
    report=verify_archive(archive_path);environments=report['environments']
    primary=environments[0]
    if primary['schema'] not in (14,15,16,17,18,19) or not primary['foundation']:raise ValueError('The primary environment is not compatible Foundation schema (14–19). Preserved legacy environments require their compatible application; no automatic migration is performed.')
    old_name=primary['database'];new_name=database_name or old_name
    if Path(new_name).name!=new_name or not new_name.endswith('.sqlite3'):raise ValueError('Invalid destination database name.')
    if Path(old_name).name!=old_name or not old_name.endswith('.sqlite3'):raise ValueError('Invalid archived database name.')
    plan=restore_file_plan(report,old_name,new_name)
    # Session machinery is local to a writer, never adopted from an archive.
    omitted=[member for member,relative in plan.items() if '.trustledger-session' in relative.parts or relative.parts[0] in ('backups','preserved-environments') and member.startswith('environments/0/') or member.startswith('settings/') or relative.name=='.trustledger-registry-location.json']
    plan={member:relative for member,relative in plan.items() if member not in omitted}
    recovered=recover_restore(destination)
    if recovered['retained_paths']:raise ValueError('Finish cleanup before another import: '+', '.join(recovered['retained_paths']))
    occupied=destination.exists() and any(destination.iterdir())
    if occupied and not replace:raise ValueError('Destination contains data. Explicit replacement approval is required, or choose an empty folder.')
    existing=None
    if occupied:
        from .data_transfer import selected_database
        try:
            existing=destination/json.loads((destination/'.trustledger-session'/'state.json').read_text())['database'] if cleared_marker(destination) else selected_database(destination)
        except ValueError:
            if (destination/CONFIG).exists() or list(destination.glob('*.sqlite3')):raise
        if existing:ensure_writer_closed(existing)
        if any(p.name.endswith(('-wal','-shm','-journal')) for p in files_under(destination)):raise ValueError('Close every other TrustLedger connection before replacing this dataset.')
    stage=destination.parent/('.trustledger-restore-'+uuid.uuid4().hex)
    from .session_recovery import atomic_json
    old=destination.parent/('.trustledger-before-restore-'+uuid.uuid4().hex) if occupied else None
    control=transaction_file(destination)
    state=dict(version=1,destination=str(destination),stage=str(stage),old=str(old) if old else None,phase='building',original=tree_fingerprints(destination) if occupied else {},expected={})
    # Activation and rollback rename whole directories on the same volume.
    # A ledger can be writable even when its parent cannot hold this journal.
    try:
        destination.parent.mkdir(parents=True,exist_ok=True)
        atomic_json(control,state)
    except PermissionError as exc:
        raise ValueError(
            'TrustLedger could not prepare the backup import in '+str(destination.parent)+'. '
            'Import needs permission to create temporary files beside the chosen data folder. '
            'Choose an empty folder inside a writable local folder you own. '
            'Existing records and the backup were left in place.'
        ) from exc
    historical=[];preserved=[];replaced=[]
    try:
        stage.mkdir()
        for environment in environments:
            if str(environment['id']) not in {str(i) for i in range(len(environments))}:raise ValueError('Invalid environment identifier.')
            base=stage if environment['id']=='0' else stage/'preserved-environments'/environment['id']
            for relative in environment.get('directories',[]):
                parts=PurePosixPath(relative).parts
                if '.trustledger-session' in parts or environment['id']=='0' and parts[0] in ('backups','preserved-environments'):continue
                relative=restored_relative(relative,old_name,new_name) if environment['id']=='0' else restored_relative(relative,'','')
                target=safe_local_path(base/relative)
                if not target.is_relative_to(stage):raise ValueError('Unsafe restored directory.')
                target.mkdir(parents=True,exist_ok=True)
        with zipfile.ZipFile(archive_path) as archive:
            for name,relative in plan.items():
                target=stage/relative
                safe_local_path(target)
                if not target.is_relative_to(stage):raise ValueError('Unsafe restored path.')
                target.parent.mkdir(parents=True,exist_ok=True)
                with archive.open(name) as source,target.open('xb') as output:shutil.copyfileobj(source,output)
        for member,relative in plan.items():
            if digest(stage/relative)!=report['files'][member]['sha256']:raise ValueError('Restored file differs from its verified archive: '+str(stage/relative))
        (stage/CONFIG).write_text(json.dumps(dict(database=new_name)))
        mapping={item['source']:'imported-external/'+PurePosixPath(item['member']).name for item in report['external']}
        existing_map=stage/'portable-reference-map.json'
        if existing_map.is_file():mapping={**json.loads(existing_map.read_text()),**mapping}
        existing_map.write_text(json.dumps(mapping,indent=2))
        validate_payload(stage,new_name)
        inventory(stage/new_name)  # refuse application/source layouts before activation
        with closing(read_db(stage/new_name)) as db:
            tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if db.execute('PRAGMA user_version').fetchone()[0] not in (14,15,16,17,18,19) or not {'records','identities','relationships','minutes'}.issubset(tables) or {'document_templates','administrative_actions'}.intersection(tables):raise ValueError('The restored primary database is incompatible; destination records were not replaced.')
        # Compare exact snapshot bytes, not Python-version-dependent SQL dump text.
        if digest(stage/new_name)!=report['files']['environments/0/'+old_name]['sha256']:raise ValueError('Restored database differs from its verified snapshot.')
        # Preserve pre-existing user backups, unrelated files, independent UI
        # preferences and additional environments in place, never in a new rollback.
        if occupied:
            for path in files_under(destination,True):
                relative=path.relative_to(destination);reason=preserved_during_replacement(path,existing or destination/new_name)
                if not reason:
                    replaced.append(str(path));continue
                preserved.append(dict(path=str(path),reason=reason))
                target=stage/relative
                if target.exists() and digest(target)!=digest(path) and relative.as_posix()!='table-display.json':raise ValueError('Import conflicts with a retained backup or unrelated file: '+str(path))
                target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,target)
                if existing and automatic_rollback(path,existing):historical.append(Path(*relative.parts[:2]).as_posix())
            if tree_fingerprints(destination)!=state['original']:raise ValueError('Destination changed during import; originals retained.')
        result=dict(database=str(destination/new_name),restored_files=len(plan),warnings=list(report['warnings']),external_mapping=mapping,previous_data_backup=None,historical_rollback_roots=sorted(set(historical)),retained_paths=[],preserved_files=preserved,replaced_files=replaced,replacement_scope=str(destination))
        result['warnings'].extend('Historical/local machinery not adopted from archive: '+name for name in omitted)
        (stage/'portable-restore-report.json').write_text(json.dumps(result,indent=2))
        from .session_recovery import sync_file
        for path in files_under(stage,True):sync_file(path)
        state.update(phase='prepared',expected=tree_fingerprints(stage));atomic_json(control,state)
        if occupied:destination.rename(old)
        elif destination.exists():destination.rmdir()
        stage.rename(destination)
        validate_payload(destination,new_name)
        if tree_fingerprints(destination)!=state['expected']:raise ValueError('Activated import failed verification.')
        state['phase']='verified';atomic_json(control,state)
    except BaseException as exc:
        try:cleanup=recover_restore(destination)
        except (OSError,ValueError) as recovery_error:raise ValueError(str(exc)+'; import recovery needs review: '+str(control)+'; '+str(recovery_error)) from exc
        if cleanup['retained_paths']:raise ValueError(str(exc)+'; retained temporary files: '+', '.join(cleanup['retained_paths'])) from exc
        raise
    cleanup=recover_restore(destination);result['warnings'].extend(cleanup['warnings']);result['retained_paths']=cleanup['retained_paths'];result['retained_files']=cleanup.get('retained_files',[])
    # Keep the returned/UI report authoritative if a report file cannot be updated.
    try:(destination/'portable-restore-report.json').write_text(json.dumps(result,indent=2))
    except OSError as exc:result['warnings'].append('Could not update import report at '+str(destination/'portable-restore-report.json')+': '+str(exc))
    return result


def preserved_backup(relative):
    relative=Path(relative)
    return relative.parts[0].casefold()=='backups' or '.zip' in [suffix.casefold() for suffix in relative.suffixes]


def user_backup(relative,database):
    relative=Path(relative)
    if relative.parts[0] in tuple(database.stem+s for s in ('-exhibits','-certificates','-minute-crests','-files'))+('imported-external',):return False
    return preserved_backup(relative)



def outside_scope_artifacts(root):
    # Discovery only: no sibling, temporary or external file is deleted by Clear.
    paths=set()
    for prefix in ('.trustledger-restore-','.trustledger-before-restore-','.trustledger-import-','TrustLedger-import-backup-'):
        paths.update(str(p) for p in root.parent.glob(prefix+'*'))
    for prefix in ('trustledger-preview-','trustledger-portable-','trustledger-import-check-','trustledger-clear-check-'):
        paths.update(str(p) for p in Path(tempfile.gettempdir()).glob(prefix+'*'))
    return sorted(paths)


def cleared_marker(root,database_name=None):
    try:
        state=json.loads((Path(root)/'.trustledger-session'/'state.json').read_text())
        name=state.get('database')
        return isinstance(name,str) and Path(name).name==name and name.endswith('.sqlite3') and state==dict(version=1,database=database_name or name,retired=True,active=False,cleared=True)
    except (OSError,ValueError,TypeError,AttributeError):return False


def clear_owned(path,database):
    """Ownership is confined to explicit active-dataset paths; never expand scope."""
    relative=path.relative_to(database.parent)
    if relative==Path('.'):return True
    top=relative.parts[0]
    if relative.as_posix()=='table-display.json':return False
    if relative.as_posix()=='.trustledger-session/state.json' and cleared_marker(database.parent,database.name):return False
    if '.zip' in [suffix.casefold() for suffix in path.suffixes]:
        # Ordinary user archives are protected. A ZIP imported as an attachment
        # is managed, but a recognizable Export Everything ZIP remains protected.
        if user_backup(relative,database) or top=='backups' or top=='preserved-environments':return False
        try:
            with zipfile.ZipFile(path) as archive:
                info=archive.getinfo('manifest.json')
                if info.file_size>8*1024*1024:return False # unknown/large manifests stay protected
                manifest=json.loads(archive.read(info))
                if isinstance(manifest,dict) and manifest.get('format')=='TrustLedger personal data':return False
        except KeyError:pass # a managed ordinary ZIP attachment, not an Export Everything archive
        except (OSError,ValueError,zipfile.BadZipFile):return False # uncertain archives are never deletion targets
    if top=='backups':
        return len(relative.parts)>1 and bool(re.fullmatch(r'before-portable-import-[0-9a-f]{32}|trustledger-\d{8}T\d{12}Z(?:\.sqlite3|-(?:exhibits|certificates|minute-crests|files)|\.files\.json)',relative.parts[1]))
    return not category(path,database).startswith('Unclassified')


def clear_target_path(path,database,relative=None):
    """Validate a proposed path independently of persisted plan metadata."""
    path=safe_local_path(Path(path));root=database.parent
    if path==root or not path.is_relative_to(root):raise ValueError('Removal target is outside the active managed dataset: '+str(path))
    if relative is not None and path.relative_to(root).as_posix()!=relative:raise ValueError('Removal plan redirects a target: '+str(path))
    for item in (path,*path.parents):
        try:attributes=getattr(item.lstat(),'st_file_attributes',0)
        except FileNotFoundError:continue
        if attributes & getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',0):raise ValueError('Removal target uses a redirected/reparse path: '+str(item))
    if path.resolve()!=path:raise ValueError('Removal target is not a direct normalized path: '+str(path))
    return path


def clear_inventory(database):
    """Inspect explicit managed roots, never independent directories or other drives."""
    root=database.parent;paths=[]
    if (root/'__init__.py').exists() or (root/'TrustLedger.exe').exists() or (root/'src').is_dir():raise ValueError('Clear requires a dedicated personal-data folder, outside application resources.')
    for path in root.iterdir():
        safe_local_path(path)
        if path.is_file():paths.append(path)
        elif path.name=='backups':
            for item in path.iterdir():
                safe_local_path(item)
                if item.is_file():paths.append(item)
                elif clear_owned(item/database.name,database):paths.extend(files_under(item,True))
                else:paths.append(item)
        elif not category(path,database).startswith('Unclassified'):paths.extend(files_under(path,True))
        else:paths.append(path)
    return [dict(path=str(path),relative=path.relative_to(root).as_posix(),category=category(path,database),managed=clear_owned(path,database),bytes=0 if path.is_dir() else path.stat().st_size) for path in sorted(set(paths))]


CLEAR_OPERATIONAL={CONFIG,'portable-restore-report.json','portable-reference-map.json','.trustledger-registry-location.json','table-display.json'}


def clear_target_rows(database):
    rows=clear_inventory(database)
    return rows,{row['relative']:digest(Path(row['path'])) for row in rows if row['managed'] and Path(row['relative']).parts[0]!='.trustledger-session'}


def meaningful_clear_files(database,rows=None):
    rows=clear_inventory(database) if rows is None else rows
    return {row['relative']:digest(Path(row['path'])) for row in rows if row['managed'] and row['relative']!=database.name and row['relative'] not in CLEAR_OPERATIONAL and not export_exclusion(row['relative'],database)}


def clear_reference_map(database):
    path=database.parent/'portable-reference-map.json'
    if not path.exists():return {}
    mapping=json.loads(path.read_text())
    if not isinstance(mapping,dict):raise ValueError('The restored document reference map is invalid.')
    for original,relative in mapping.items():
        if not isinstance(original,str) or not isinstance(relative,str):raise ValueError('The restored document reference map is invalid.')
        target=safe_local_path(database.parent/relative)
        if not target.is_relative_to(database.parent) or not target.is_file():raise ValueError('A mapped managed document is missing or outside the active dataset: '+str(target))
    return mapping


def portable_database_signature(database,target):
    # Normalize only machine-local Exhibit locators in a COPY. Keep audit,
    # identifiers and rowids (including Schedule presentation order) intact.
    from .session_recovery import check_database
    snapshot_database(database,target,logical=False);bind_exported_filenames(database,target)
    return check_database(target)


@contextmanager
def verified_clear_payload(database,archive_path):
    before=digest(archive_path);temporary=Path(tempfile.mkdtemp(prefix='trustledger-clear-check-'))
    try:
        try:
            result=restore_all(archive_path,temporary/'backup',database_name=database.name,expected_archive_sha256=before)
            restored=Path(result['database']);validate_payload(restored.parent,restored.name)
            state=dict(database=portable_database_signature(restored,temporary/'backup-normalized.sqlite3'),files=meaningful_clear_files(restored),references=clear_reference_map(restored))
        except (OSError,ValueError,sqlite3.Error,KeyError,TypeError) as exc:
            raise ValueError('Backup is incomplete or incompatible; clearing is blocked: '+str(exc)) from exc
        if digest(archive_path)!=before:raise ValueError('Backup changed during verification; clearing is blocked.')
        yield temporary,restored,state,before
        if digest(archive_path)!=before:raise ValueError('Backup changed during verification; clearing is blocked.')
    finally:
        try:remove_import_tree_check(temporary)
        except (OSError,ValueError) as exc:raise ValueError('Backup verification cleanup needs review; temporary files remain at '+str(temporary)+': '+str(exc)) from exc


def clear_plan(database,archive_path,*,include_archives=False,include_environments=False):
    if include_archives or include_environments:raise ValueError('Clear is limited to managed personal data in the active dataset. User backups and other environments cannot be added.')
    database=safe_local_path(Path(database));archive_path=safe_local_path(Path(archive_path));root=database.parent
    if archive_path.is_relative_to(root):raise ValueError('Keep the verified export outside the data directory before removal.')
    control=clear_target_path(root/'.trustledger-session'/'clear-plan.json',database)
    cached=json.loads(control.read_text()) if control.exists() else None
    with verified_clear_payload(database,archive_path) as (temporary,restored,backup_state,archive_sha):
        if cached and cached.get('clear_scope')==2 and cached.get('validation_version')==1 and cached.get('archive_sha256')==archive_sha:
            if cached.get('database')!=str(database) or cached.get('backup_state')!=backup_state:raise ValueError('Interrupted Clear verification no longer matches its backup; no further deletion was authorized.')
            if cached.get('settings')!=[] or cached.get('additional_databases')!=[] or cached.get('include_archives') is not False or cached.get('include_environments') is not False:raise ValueError('Removal plan attempts to expand the active managed dataset scope.')
            rows=clear_inventory(database);inventory={row['relative']:row for row in rows};expected={};targets=[]
            if not isinstance(cached.get('files'),list):raise ValueError('Invalid removal target list.')
            for row in cached['files']:
                if not isinstance(row,dict) or not isinstance(row.get('path'),str) or not isinstance(row.get('relative'),str):raise ValueError('Invalid removal target.')
                path=clear_target_path(row['path'],database,row['relative'])
                if row['relative'] in expected:raise ValueError('Duplicate removal target: '+str(path))
                expected[row['relative']]=row
                if not path.exists():
                    # Removed targets cannot authorize future deletion. A missing
                    # ZIP attachment may be recognized by the freshly restored
                    # backup, never by a cached ownership flag.
                    if not clear_owned(path,database) and row['relative'] not in backup_state['files']:raise ValueError('Unmanaged removal target: '+str(path))
                    continue
                if path==control.parent/'state.json' and cleared_marker(root,database.name):continue # protected completion marker, never deleted
                actual=inventory.get(row['relative'])
                if not clear_owned(path,database) or not actual or not actual['managed'] or not path.is_file():raise ValueError('Unmanaged or unexpected removal target: '+str(path))
                if ('managed' in row and row['managed'] is not True) or ('category' in row and row['category']!=actual['category']):raise ValueError('Removal target ownership metadata disagrees with current inventory: '+str(path))
                targets.append({**row,**actual})
            for row in rows:
                if not row['managed'] or Path(row['path'])==control:continue
                original=expected.get(row['relative'])
                if original is None or digest(Path(row['path']))!=original['sha256']:
                    raise ValueError('Managed files changed since interrupted Clear: '+row['path']+'. No further deletion was authorized. Restore a complete dataset or Export & Verify Current Data and confirm again.')
            # Ownership and descriptive metadata come from current inventory.
            return {**cached,'files':targets,'retained':[{**row,'reason':'Outside managed clearing targets — preserved'} for row in rows if not row['managed']]}
        # A new ZIP or legacy intent must establish full equivalence anew. This
        # permits an explicitly confirmed fresh plan only for a complete dataset.
        try:validate_payload(root,database.name)
        except (OSError,ValueError,sqlite3.Error) as exc:raise ValueError('Files changed or current managed dependencies are incomplete: '+str(exc)) from exc
        rows,before=clear_target_rows(database)
        if any(name.endswith(('-wal','-shm','-journal')) for name in before):raise ValueError('Close every other TrustLedger connection before removal.')
        if portable_database_signature(database,temporary/'current-normalized.sqlite3')!=backup_state['database']:
            raise ValueError('Records changed or backup SQLite contents differ from the current dataset. Export & Verify Current Data before clearing.')
        current_files=meaningful_clear_files(database,rows)
        mismatch=next((name for name,sha in current_files.items() if backup_state['files'].get(name)!=sha),None)
        if mismatch:raise ValueError('Files changed or backup managed files are missing or differ: '+mismatch+'. Export & Verify Current Data before clearing.')
        references=clear_reference_map(database)
        if any(backup_state['references'].get(key)!=value for key,value in references.items()):raise ValueError('Files changed: backup document references differ. Export & Verify Current Data before clearing.')
        if clear_target_rows(database)[1]!=before:raise ValueError('Managed files changed during verification. Export & Verify Current Data and retry.')
        targets=[];retained=[];unarchived=[]
        for row in rows:
            path=Path(row['path'])
            if not row['managed']:
                retained.append({**row,'reason':'Outside managed clearing targets — preserved'});continue
            row={**row,'sha256':None if path.name=='writer.lock' and '.trustledger-session' in path.parts else digest(path)}
            targets.append(row)
            if export_exclusion(row['relative'],database):unarchived.append(row['path'])
        return dict(clear_scope=2,validation_version=1,backup_state=backup_state,database=str(database),files=targets,retained=retained,settings=[],external=external_references(database),archive=str(archive_path),archive_sha256=archive_sha,include_archives=False,include_environments=False,additional_databases=[],unarchived_targets=unarchived)


def clear_all(database,archive_path,*,confirmation,include_archives=False,include_environments=False):
    if confirmation!='CLEAR ALL PERSONAL DATA':raise ValueError('Explicit final confirmation is required.')
    database=safe_local_path(Path(database));root=database.parent
    plan=clear_plan(database,archive_path,include_archives=include_archives,include_environments=include_environments)
    if plan.get('settings')!=[] or plan.get('additional_databases')!=[]:raise ValueError('Removal plan attempts to expand the active managed dataset scope.')
    for db in [database,*map(Path,plan['additional_databases'])]:ensure_writer_closed(db)
    from .session_recovery import atomic_json
    home=clear_target_path(root/'.trustledger-session',database);home.mkdir(exist_ok=True);control=home/'clear-plan.json'
    # Durable removal intent precedes any deletion; a crash must never resurrect
    # removed records from automatic recovery. The same reviewed plan is retryable.
    for db in [database,*map(Path,plan['additional_databases'])]:
        pointer=clear_target_path(db.parent/'.trustledger-session'/'state.json',database)
        if pointer.exists():
            state=json.loads(pointer.read_text());atomic_json(pointer,{**state,'retired':True,'active':False})
        elif db==database:atomic_json(pointer,dict(version=1,database=database.name,retired=True,active=False))
    active=[row for row in plan['files'] if Path(row['path']).relative_to(root).parts[0]!='.trustledger-session']
    # Recovery is removed last, including old retired/preserved generations.
    recovery=[]
    for folder in [home,*[Path(p).parent/'.trustledger-session' for p in plan['additional_databases']]]:
        for path in files_under(folder,True):
            if path!=control and clear_owned(path,database):recovery.append(dict(path=str(path),relative=path.relative_to(root).as_posix(),sha256=digest(path)))
    if not control.exists() or plan['archive_sha256']!=json.loads(control.read_text()).get('archive_sha256') or json.loads(control.read_text()).get('validation_version')!=1:
        plan['files']=active+recovery
        atomic_json(control,plan)
    targets=sorted(active,key=lambda r:Path(r['path']).suffix.lower()=='.sqlite3')+plan['settings']+sorted(recovery,key=lambda r:Path(r['path']).name=='state.json')
    failed=[];deleted=[]
    for index,row in enumerate(targets):
        try:
            path=clear_target_path(row['path'],database,row.get('relative'))
            if not clear_owned(path,database):raise ValueError('Target is no longer owned by the active managed dataset: '+str(path))
            if not path.exists():continue
            if not path.is_file():raise ValueError('Removal target is not a managed file: '+str(path))
            if row['sha256'] is not None and digest(path)!=row['sha256']:raise ValueError('File changed after confirmation')
            path.unlink();deleted.append(str(path))
        except (OSError,ValueError) as exc:
            failed=[dict(path=r['path'],error=str(exc) if r is row else 'Not attempted after removal failure') for r in targets[index:]];break
    if not failed:
        try:
            atomic_json(clear_target_path(home/'state.json',database),dict(version=1,database=database.name,retired=True,active=False,cleared=True))
            clear_target_path(control,database)
            if not clear_owned(control,database):raise ValueError('Clear intent is no longer a managed target.')
            control.unlink();deleted.append(str(control))
        except (OSError,ValueError) as exc:failed.append(dict(path=str(control),error=str(exc)))
    # Only ancestors of actual removal targets are candidates for empty-dir cleanup.
    directories={parent for name in deleted for parent in Path(name).parents if parent!=root and parent.is_relative_to(root)}
    for directory in sorted(directories,key=lambda p:len(p.parts),reverse=True):
        try:
            safe_local_path(directory)
            if directory.exists() and not any(directory.iterdir()):directory.rmdir()
        except (OSError,ValueError) as exc:failed.append(dict(path=str(directory),error=str(exc)))
    try:remaining=[dict(path=row['path'],category=row['category']) for row in clear_inventory(database)]
    except (OSError,ValueError) as exc:
        remaining=[dict(path=str(root),category='Managed targets could not be fully inventoried')];failed.append(dict(path=str(root),error=str(exc)))
    return dict(removed=len(deleted),deleted=deleted,failed=failed,retained=plan['retained'],remaining=remaining,external=plan['external'],archive=str(archive_path),archive_intact=Path(archive_path).is_file() and digest(archive_path)==plan['archive_sha256'],managed_remaining=[row for row in remaining if clear_owned(Path(row['path']),database)],complete=not failed and not any(clear_owned(Path(row['path']),database) for row in remaining),scope=str(root))


def clear_selected(databases,archive_path,*,confirmation,include_archives=False,include_environments=False):
    if confirmation!='CLEAR ALL PERSONAL DATA':raise ValueError('Explicit final confirmation is required.')
    databases=list(dict.fromkeys(map(Path,databases)))
    if len(databases)!=1:raise ValueError('Clear accepts only the current active dataset, not additional environments.')
    options=dict(include_archives=include_archives,include_environments=include_environments)
    for database in databases:
        if any(database!=other and (database.parent.is_relative_to(other.parent) or other.parent.is_relative_to(database.parent)) for other in databases):raise ValueError('Selected removal scopes overlap. Review and clear each independent environment separately.')
        plan=clear_plan(database,archive_path,**options)
        for selected in [database,*map(Path,plan['additional_databases'])]:ensure_writer_closed(selected)
    results=[]
    for database in databases:
        try:result=clear_all(database,archive_path,confirmation=confirmation,**options)
        except (OSError,ValueError) as exc:
            results.append(dict(database=str(database),failed=[dict(path=str(database),error=str(exc))],removed=0,complete=False));break
        results.append(dict(database=str(database),**result))
        if result['failed']:break
    return results
