# SPDX-License-Identifier: MPL-2.0
"""Single source/frozen entry point; worker dispatch precedes GUI/database imports."""
import argparse
import json
from pathlib import Path
import sys


STARTUP_LOCATION='.trustledger-registry-location.json'


def show_startup_error(title,message,*,parent):
    if sys.platform=='win32':
        # A parentless native message needs no visible, blank Tk owner window.
        import ctypes
        ctypes.windll.user32.MessageBoxW(None,message,title,0x10|0x2000)
    else:
        from tkinter import messagebox
        messagebox.showerror(title,message,parent=parent)


def setup_lock():
    """Only one first-run setup per configuration; no database or record locks."""
    if sys.platform!='win32':return None
    import ctypes,hashlib
    from .runtime_paths import location_file
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.CreateMutexW.argtypes=[ctypes.c_void_p,ctypes.c_bool,ctypes.c_wchar_p]
    kernel.CreateMutexW.restype=ctypes.c_void_p
    name='Local\\TrustLedgerSetup-'+hashlib.sha256(str(location_file()).casefold().encode()).hexdigest()
    handle=kernel.CreateMutexW(None,False,name)
    if not handle:raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error()==183:
        kernel.CloseHandle.argtypes=[ctypes.c_void_p];kernel.CloseHandle(handle)
        return 0
    return handle


def startup_folder(base):
    """A path-only bookmark keeps the same launcher usable beside retained files."""
    from .runtime_paths import safe_local_path
    base=safe_local_path(base);marker=base/STARTUP_LOCATION
    if not marker.exists():return base
    relative=json.loads(marker.read_text(encoding='utf-8'))['directory']
    if not isinstance(relative,str) or not relative or Path(relative).anchor or any(p in ('.','..') for p in Path(relative).parts):
        raise ValueError('The saved registry location is invalid. Existing files were preserved.')
    return safe_local_path(base/relative)


def fresh_destination(folder):
    """Only a safely absent active registry can offer new/import; never recover implicitly."""
    from .runtime_paths import safe_local_path
    from .data_transfer import CONFIG
    if folder.exists():
        if not folder.is_dir():raise ValueError('The registry location is not a folder. Existing files were preserved.')
        for path in folder.iterdir():
            safe_local_path(path)
            if path.name=='.trustledger-session' and path.is_dir():
                if not any(path.iterdir()):continue
                state_path=path/'state.json'
                if state_path.exists() and json.loads(state_path.read_text(encoding='utf-8')).get('retired'):continue
                raise ValueError('Recovery data remains without its working registry. Restore its complete dataset; nothing was initialized.')
            if path.name==CONFIG or path.suffix.lower() in ('.sqlite3','.sqlite','.db') or path.name.endswith(('-wal','-shm','-journal')):
                from .personal_data import cleared_marker,clear_owned
                state=folder/'.trustledger-session'/'state.json'
                if cleared_marker(folder) and not clear_owned(path,folder/json.loads(state.read_text())['database']):continue
                raise ValueError('Registry files remain but the active registry is unavailable. Restore a complete matching dataset; nothing was initialized or replaced.')
            companion=path.name.endswith(('-certificates','-exhibits','-minute-crests','-files')) or path.name in ('backups','exports','preserved-environments','imported-external','personal-templates','generated-previews','glossary')
            # A completed Clear intentionally retains backups; keep them in place
            # without generating another nested Registry folder.
            retired=folder/'.trustledger-session'/'state.json'
            if path.name=='backups' and path.is_dir():continue
            if companion and path.is_dir() and retired.is_file() and json.loads(retired.read_text()).get('retired'):
                from .personal_data import clear_owned
                if all(not clear_owned(p,folder/json.loads(retired.read_text())['database']) for p in path.rglob('*') if p.is_file()):continue
            if companion and (not path.is_dir() or any(p.is_file() for p in path.rglob('*'))):
                raise ValueError('Managed documents remain without their registry. Restore a complete matching dataset; nothing was initialized or replaced.')
    return folder


def main(argv=None):
    args=list(sys.argv[1:] if argv is None else argv)
    if args==['--reset-configuration']:
        from .runtime_paths import reset_configuration
        reset_configuration();return 0
    if args and args[0]=='--preview-worker':
        from .preview_render import main as render_main
        render_main(args[1:]);return
    parser=argparse.ArgumentParser(description='TrustLedger local desktop application')
    parser.add_argument('--data-dir',type=Path,help='Explicit local working data directory')
    parser.add_argument('--import-data',type=Path,help='Copy a closed existing Foundation data directory into an empty --data-dir')
    parser.add_argument('--version',action='store_true')
    parser.add_argument('--development',action='store_true',help='Open source-tree data; offer new registry or backup import when safely absent')
    options=parser.parse_args(args)
    from .runtime_paths import VERSION,BUILD_ID,selected_user_directory,remember_data_directory,safe_local_path,development_data_directory
    if options.version:
        if sys.stdout:print('TrustLedger '+VERSION+' '+BUILD_ID)
        return
    from .startup_diagnostics import record
    record('startup_started')
    import tkinter as tk
    from tkinter import ttk,filedialog,messagebox
    from .data_transfer import CONFIG,validate_data_tree,import_data_tree
    root=tk.Tk();root.withdraw();startup_report=None;setup_handle=None;session=None
    try:
        if options.development:
            if options.data_dir or options.import_data:raise ValueError('Development startup uses its source-tree data folder; do not combine it with import or --data-dir.')
            folder=development_data_directory()
        elif options.data_dir:folder=safe_local_path(options.data_dir)
        else:
            from .runtime_paths import existing_production_directory
            from .data_locations import choose_initial_directory,validate_location
            folder=existing_production_directory()
            if folder is None:
                setup_handle=setup_lock()
                if setup_handle==0:
                    record('setup_already_open');return
                record('data_folder_dialog_requested')
                folder=choose_initial_directory(root)
            if folder is None:return
            validate_location(folder)
        base_folder=folder;folder=startup_folder(folder)
        from .personal_data import recover_restore
        cleanup=recover_restore(folder)
        if cleanup['warnings']:startup_report='Import cleanup needs review:\n'+'\n'.join(cleanup['warnings'])
        from .session_recovery import Session,DIRECTORY
        clear_pending=(folder/DIRECTORY/'clear-plan.json').exists()
        if clear_pending and options.import_data:raise ValueError('Personal-data removal was interrupted. Restart normally and choose Import Everything with the verified ZIP, or resume the original removal plan.')
        state_path=folder/DIRECTORY/'state.json'
        if state_path.exists() and not clear_pending:
            state=json.loads(state_path.read_text(encoding='utf-8'))
            name=state['database']
            if Path(name).name!=name or not name.endswith('.sqlite3'):raise ValueError('Invalid recovery database name.')
            if not state.get('retired'):session=Session(folder/name)
        from .personal_data import cleared_marker
        cleared=cleared_marker(folder)
        expected=folder/(json.loads(state_path.read_text())['database'] if cleared else ('registry.sqlite3' if options.development else 'trustledger.sqlite3'))
        missing=clear_pending or cleared or (not expected.exists() and not (folder/CONFIG).exists() and not list(folder.glob('*.sqlite3')))
        if missing and not options.import_data:
            original_folder=folder
            if not clear_pending:folder=fresh_destination(folder)
        if options.development and not missing:
            from .backend import SCHEMA_VERSION
            database,_=validate_data_tree(folder,allow_missing_exhibits=True)
            if database.name!='registry.sqlite3':raise ValueError('The selected database is not the expected development registry. Existing files were preserved.')
        elif options.import_data:
            if not options.data_dir:raise ValueError('Import requires an explicit destination --data-dir.')
            database,backup=import_data_tree(options.import_data,folder)
        elif not missing:
            from .backend import SCHEMA_VERSION
            database,_=validate_data_tree(folder,allow_missing_exhibits=True)
        else:
            choice=tk.StringVar(value='cancel');dialog=tk.Toplevel(root);dialog.title('Welcome to TrustLedger')
            ttk.Label(dialog,text=('Personal-data removal was interrupted. Restore a verified backup or cancel. Remaining records have not been opened.' if clear_pending else 'No personal registry was found. You can start fresh or restore a backup.'),wraplength=580,padding=16).pack()
            if folder!=original_folder:
                ttk.Label(dialog,text='Remaining files will stay untouched. Your new or restored registry will use:\n'+str(folder),wraplength=580,padding=(16,0)).pack()
            selected_source=tk.StringVar()
            def choose(value):
                if clear_pending and value=='new':return
                if value=='zip':
                    source=filedialog.askopenfilename(parent=dialog,title='Select TrustLedger Backup to Import',filetypes=[('ZIP archive','*.zip')])
                    if not source:return
                    selected_source.set(source)
                choice.set(value);dialog.destroy()
            for caption,value in (('Start New Registry','new'),('Import Everything','zip'),('Cancel','cancel')):ttk.Button(dialog,text=caption,command=lambda v=value:choose(v),state='disabled' if clear_pending and value=='new' else 'normal').pack(side='left',padx=10,pady=12)
            dialog.protocol('WM_DELETE_WINDOW',lambda:choose('cancel'));dialog.wait_window()
            if choice.get()=='cancel':return
            if choice.get()=='zip':
                from .personal_data import restore_all
                report=restore_all(Path(selected_source.get()),folder,replace=folder.exists() and any(folder.iterdir()),database_name=expected.name)
                database=Path(report['database'])
                startup_report='Backup Successfully Imported. Your records and saved documents were restored and verified.'
            else:
                folder.mkdir(parents=True,exist_ok=True)
                remaining=[p for p in folder.iterdir() if p.name!='.trustledger-session']
                recovery=folder/'.trustledger-session'/'state.json'
                from .personal_data import clear_owned,files_under
                if expected.exists() or any(clear_owned(p,expected) for suffix in ('-exhibits','-certificates','-minute-crests','-files') for p in files_under(folder/(expected.stem+suffix))) or (recovery.exists() and not json.loads(recovery.read_text(encoding='utf-8')).get('retired')):
                    raise ValueError('Data folder changed. Existing files were not replaced.')
                database=expected
        from .registry import Registry
        if database.exists():
            import sqlite3
            from contextlib import closing
            from .backend import SCHEMA_VERSION
            with closing(sqlite3.connect(database.as_uri()+'?mode=ro',uri=True)) as existing:
                previous=existing.execute('PRAGMA user_version').fetchone()[0]
            if previous!=SCHEMA_VERSION:
                if previous not in (14,15,16,17,18):raise ValueError('This registry requires migration through its compatible application. Existing records were not changed.')
                session=session or Session(database)  # Lock before an approved migration can write.
                # Backup is created and verified before presenting migration approval.
                pending=Registry.__new__(Registry);pending.path=database
                backup=pending.backup_for_migration()
                with closing(sqlite3.connect(backup.as_uri()+'?mode=ro',uri=True)) as saved:
                    if saved.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('Migration backup verification failed. Existing registry retained.')
                issues=pending.backup_file_report['exhibit_issues']
                disclosure=('\nAvailable files were copied and verified. '+str(len(issues))+' Exhibit reference(s) are missing, modified or unresolved; this is not a complete document backup. Details: '+str(backup.with_suffix('.files.json'))) if issues else '\nAvailable managed files were copied and verified.'
                if not messagebox.askyesno('Registry Update',
                    'A verified SQLite backup was created at:\n'+str(backup)+disclosure+'\n\nUpdate this registry for the corrected application? Permanent identities, records and history will be preserved. Cancel keeps the existing database unchanged.',parent=root):return
        session=session or Session(database)
        registry=Registry(database,data_root=folder)
        session.start(registry)
        if folder!=base_folder and (not (base_folder/STARTUP_LOCATION).exists() or startup_folder(base_folder)!=folder):
            import os,tempfile
            with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=base_folder,prefix='.registry-location-',delete=False) as stream:
                json.dump(dict(directory=str(folder.relative_to(base_folder))),stream);bookmark=Path(stream.name)
            os.replace(bookmark,base_folder/STARTUP_LOCATION)
        if not options.development and not (folder/CONFIG).exists():
            with (folder/CONFIG).open('x',encoding='utf-8') as stream:json.dump(dict(database=database.name),stream)
        if not options.development and not options.data_dir:remember_data_directory(folder)
        root.destroy();root=None
        from .ui import RegistryApp
        while True:
            app=RegistryApp(registry);app.development_mode=options.development
            app.title('TrustLedger '+VERSION+' — '+BUILD_ID)
            app.bind('<Map>',lambda event:record('main_window_visible') if event.widget is app else None,add='+')
            if startup_report:
                app.update_idletasks();messagebox.showinfo('Restoration verified',startup_report,parent=app);startup_report=None
            app.mainloop()
            reopened=getattr(app,'reopen_database',None)
            if not reopened:break
            session=Session(reopened)
            registry=Registry(reopened,data_root=reopened.parent)
            session.start(registry)
    except Exception as exc:
        diagnostic=record('startup_failed',exc)
        if root is None:root=tk.Tk();root.withdraw()
        detail='\n\nTechnical startup log: '+str(diagnostic) if diagnostic else '\n\nThe technical startup log could not be written.'
        show_startup_error('TrustLedger could not open',str(exc)+detail,parent=root)
        return 1
    finally:
        if session is not None and not session.closed:session.release()
        if root is not None:root.destroy()
        if setup_handle:
            import ctypes
            ctypes.windll.kernel32.CloseHandle.argtypes=[ctypes.c_void_p]
            ctypes.windll.kernel32.CloseHandle(setup_handle)


if __name__=='__main__':main()
