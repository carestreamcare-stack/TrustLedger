# SPDX-License-Identifier: MPL-2.0
"""Explicit verified copies of closed data trees; never open a source with Registry."""
from contextlib import closing
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import uuid
from .runtime_paths import safe_local_path

SUPPORTED=(5,6,7,8,9,10,11,12,13,14,15,16,17,18,19)
CONFIG='trustledger-data.json'


def manifest(folder):
    result={}
    for path in sorted(folder.rglob('*')):
        safe_local_path(path)
        if path.is_file():
            if path.name.startswith('~$') or path.name.endswith(('-wal','-shm','-journal')):
                raise ValueError('Close TrustLedger and document editors before copying the data folder.')
            result[path.relative_to(folder).as_posix()]=hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def selected_database(folder):
    config=folder/CONFIG
    if config.exists():
        name=json.loads(config.read_text(encoding='utf-8'))['database']
        if Path(name).name!=name or not name.endswith('.sqlite3'):raise ValueError('Invalid database selection in the data folder.')
        return folder/name
    candidates=list(folder.glob('*.sqlite3'))
    if len(candidates)!=1:raise ValueError('Choose a data folder containing exactly one working .sqlite3 database, rather than a backups folder.')
    return candidates[0]


def validate_data_tree(folder,*,required_schema=None,allow_missing_exhibits=False):
    folder=safe_local_path(Path(folder))
    if not folder.is_dir():raise ValueError('The selected data folder is unavailable.')
    contents={} if allow_missing_exhibits else manifest(folder)
    database=selected_database(folder);safe_local_path(database)
    # URI mode=ro prevents creation or schema changes during inspection.
    with closing(sqlite3.connect(database.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        version=db.execute('PRAGMA user_version').fetchone()[0]
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        incompatible={'document_templates','document_revisions','administrative_actions','supporting_files'}
        if version not in SUPPORTED or not {'records','identities','relationships'}.issubset(tables) or (version>=8 and 'minutes' not in tables) or incompatible.intersection(tables):
            raise ValueError('This is not a supported Foundation Rebuild database (schemas 5–19). Original-application databases are preserved and cannot be imported here.')
        if required_schema is not None and version!=required_schema:
            raise ValueError('This development registry requires migration. Startup has not changed it. Create and verify a complete database and companion-file backup, then obtain owner approval before migrating.')
        if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok' or db.execute('PRAGMA foreign_key_check').fetchall():raise ValueError('The selected database failed integrity verification.')
        if 'exhibits' in tables:
            from .record_refinement import managed_exhibit_path,claimed_by_another
            db.row_factory=sqlite3.Row
            for row in db.execute('SELECT * FROM exhibits'):
                if allow_missing_exhibits:continue  # Startup validates SQLite; Exhibit status is independent.
                if dict(row).get('file_mode')=='manual':continue
                path=managed_exhibit_path(folder/(database.stem+'-exhibits'),dict(row))
                if claimed_by_another(db,dict(row),path):raise ValueError('An Exhibit reference is unavailable; its matching file belongs to another record.')
                if not path.is_relative_to(folder) or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=row['sha256']:raise ValueError('An Exhibit is missing or differs from its recorded checksum. Restore a matching data tree before import.')
    # A Certificate manifest without its master is an incomplete companion tree.
    for metadata in (folder/(database.stem+'-certificates')).glob('*/links.json'):
        if not (metadata.parent/'Certificate of Trust.docx').is_file():raise ValueError('A Certificate master is missing from its companion folder.')
    return database,contents


def import_data_tree(source,destination):
    source=safe_local_path(Path(source));destination=safe_local_path(Path(destination))
    if source==destination or source.is_relative_to(destination) or destination.is_relative_to(source):raise ValueError('Choose separate source and destination directories.')
    if destination.exists() and any(destination.iterdir()):raise ValueError('Destination already contains records or files. Import never replaces an existing data directory.')
    database,original=validate_data_tree(source)
    destination.parent.mkdir(parents=True,exist_ok=True)
    stage=destination.parent/('.trustledger-import-'+uuid.uuid4().hex)
    try:
        shutil.copytree(source,stage)
        if manifest(stage)!=original or manifest(source)!=original:raise ValueError('Source changed during import; original retained.')
        validate_data_tree(stage)
        (stage/CONFIG).write_text(json.dumps(dict(database=database.name),indent=2),encoding='utf-8')
        if destination.exists():
            if any(destination.iterdir()):raise ValueError('Destination changed during import; nothing was replaced.')
            destination.rmdir()
        stage.rename(destination)
        if manifest(source)!=original:raise ValueError('Source changed; the selected copy is retained for review at '+str(destination))
        return destination/database.name,None
    except BaseException as exc:
        if stage.exists():
            try:
                from .personal_data import remove_import_tree
                remove_import_tree(stage,destination.parent,'.trustledger-import-')
            except (OSError,ValueError) as cleanup:raise ValueError(str(exc)+'; temporary copy retained at '+str(stage)+': '+str(cleanup)) from exc
        raise
