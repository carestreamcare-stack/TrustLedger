# SPDX-License-Identifier: MPL-2.0
"""Explicit data-folder selection and verified copy-and-switch; no record migration."""
from pathlib import Path
import json
from .runtime_paths import safe_local_path,application_directory,remember_data_directory,user_data_directory


def validate_location(folder):
    folder=safe_local_path(Path(folder));application=application_directory()
    if folder==folder.parent:raise ValueError('Choose a data folder inside a writable local folder.')
    if folder==application or folder.is_relative_to(application):raise ValueError('Choose a personal-data folder outside the application directory.')
    if any(p in ('.test-tmp','test_fixtures') for p in folder.parts):raise ValueError('Choose a production data folder outside development test fixtures.')
    for parent in (folder,*folder.parents):
        if parent.suffix.lower()=='.app' or ((parent/'runtime_paths.py').is_file() and (parent/'registry.py').is_file()):
            raise ValueError('Choose a personal-data folder outside the application source or bundle.')
    if folder.exists() and not folder.is_dir():raise ValueError('Choose a directory, not a file.')
    return folder


def choose_initial_directory(owner):
    import tkinter as tk
    from tkinter import ttk,filedialog,messagebox
    dialog=tk.Toplevel(owner);dialog.title('TrustLedger Data Folder')
    # A transient follows its parent's withdrawn state on Windows. Startup's
    # owner is deliberately hidden; only use transience for a visible owner.
    if owner.winfo_viewable():dialog.transient(owner)
    dialog.grab_set()
    ttk.Label(dialog,text='Choose where TrustLedger will keep your records and documents.',padding=16,wraplength=560).pack()
    try:initial=str(user_data_directory())
    except OSError:initial=''
    selected=tk.StringVar(value=initial);result=[]
    ttk.Entry(dialog,textvariable=selected,width=72).pack(fill='x',padx=16)
    ttk.Label(dialog,textvariable=selected,wraplength=560,padding=(16,6)).pack(fill='x')
    if not initial:ttk.Label(dialog,text='The suggested local data folder is unavailable. Choose an accessible folder.',wraplength=560,padding=(16,6)).pack(fill='x')
    def browse():
        chosen=filedialog.askdirectory(parent=dialog,title='Choose TrustLedger Data Folder')
        if chosen:selected.set(chosen)
    def accept():
        try:
            if not selected.get().strip():raise ValueError('Choose a writable folder for your TrustLedger records.')
            folder=validate_location(selected.get())
            import tempfile
            try:
                folder.mkdir(parents=True,exist_ok=True)
                with tempfile.TemporaryFile(dir=folder):pass
            except OSError as exc:raise ValueError('TrustLedger cannot write to this location. Choose another folder or check its permissions.') from exc
        except (OSError,ValueError) as exc:messagebox.showerror('Data Folder',str(exc),parent=dialog);return
        result.append(folder);dialog.destroy()
    bar=ttk.Frame(dialog,padding=16);bar.pack(fill='x')
    ttk.Button(bar,text='Choose Folder',command=browse).pack(side='left')
    ttk.Button(bar,text='Cancel',command=dialog.destroy).pack(side='right')
    ttk.Button(bar,text='Use This Folder',command=accept).pack(side='right',padx=8)
    dialog.wait_window();return result[0] if result else None


def copy_data_folder(database,destination):
    """Copy a verified complete tree; retain the explicitly selected source."""
    from .data_transfer import import_data_tree,validate_data_tree,manifest
    from .backend import SCHEMA_VERSION
    database=Path(database);destination=validate_location(destination)
    if destination==database.parent or destination.is_relative_to(database.parent) or database.parent.is_relative_to(destination):
        raise ValueError('Choose a separate destination, outside the current data folder.')
    current,_=validate_data_tree(database.parent,required_schema=SCHEMA_VERSION)
    if current!=database:raise ValueError('The selected registry differs from the active registry. Nothing was switched.')
    copied,backup=import_data_tree(database.parent,destination)
    validate_data_tree(destination,required_schema=SCHEMA_VERSION)
    # import_data_tree only normalizes the path-free database selector.
    expected=manifest(database.parent);actual=manifest(destination)
    expected.pop('trustledger-data.json',None);actual.pop('trustledger-data.json',None)
    if actual!=expected:raise ValueError('Copied data did not match. The original folder was retained; the selected folder was not changed.')
    remember_data_directory(destination)
    return copied,backup


def change_data_folder(app):
    from tkinter import filedialog,messagebox
    if getattr(app,'development_mode',False):
        messagebox.showinfo('Development Data Folder','The development launcher stays isolated in its existing data folder. Use the installed application for production data-folder selection.',parent=app);return
    if app.grab_current():
        messagebox.showinfo('Change Data Folder','Close any open editors and document windows before changing the data folder.',parent=app);return
    destination=filedialog.askdirectory(parent=app,title='Choose an Empty TrustLedger Data Folder')
    if not destination:return
    try:destination=validate_location(destination)
    except (OSError,ValueError) as exc:messagebox.showerror('Change Data Folder',str(exc),parent=app);return
    if not messagebox.askyesno('Change Data Folder','Copy your complete current dataset to:\n'+str(destination)+'\n\nYour original folder will remain intact; no additional automatic backup is created. Close external document editors first. Existing destination files will never be replaced. TrustLedger will reopen the verified copy.',parent=app):return
    if hasattr(app,'resolve_session') and not app.resolve_session():return
    session=getattr(app,'session',None)
    if session is not None:session.close()
    try:database,backup=copy_data_folder(app.registry.path,destination)
    except Exception as exc:
        if session is not None:
            from .session_recovery import Session
            app.session=Session(app.registry.path).start(app.registry)
        messagebox.showerror('Data Folder Unchanged',str(exc),parent=app);return
    messagebox.showinfo('Data Folder Changed','Verified copy ready. The previous folder remains intact. No additional automatic backup was created.',parent=app)
    app.reopen_database=database;app.destroy()
