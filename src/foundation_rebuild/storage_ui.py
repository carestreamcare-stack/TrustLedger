# SPDX-License-Identifier: MPL-2.0
"""Compact storage inventory and explicitly requested offline portability actions."""
import json,queue,threading,sqlite3
from pathlib import Path
from datetime import datetime
import tkinter as tk
from tkinter import ttk,filedialog,messagebox
from . import personal_data as data
from .platform_support import DocumentOpenError,open_file_location


def open_folder(path):
    import os,sys,subprocess
    path=Path(path)
    if path.is_file():path=path.parent
    if not path.is_dir():raise DocumentOpenError('This location does not exist yet. Nothing was created.')
    if sys.platform=='win32':os.startfile(path)
    elif sys.platform=='darwin':
        subprocess.Popen(['/usr/bin/open',str(path)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    else:
        try:
            process=subprocess.Popen(['xdg-open',str(path.resolve())],stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            status=process.wait(timeout=.5)
        except subprocess.TimeoutExpired:
            return
        except OSError as exc:
            raise DocumentOpenError('Install xdg-open and configure a desktop file manager to open this folder.') from exc
        if status:
            raise DocumentOpenError('The desktop file manager could not open this folder.')


def size_text(size):
    for unit in ('B','KiB','MiB','GiB','TiB'):
        if size<1024:return f'{size:,.1f} {unit}'
        size/=1024


class StorageDetails(tk.Toplevel):
    def __init__(self,owner,transfer=None):
        super().__init__(owner);self.owner=owner;self.database=owner.registry.path;self.busy=False;self.rows=[];self.previous_grab=self.grab_current()
        self.title('Advanced Details');self.geometry('1000x650');self.transient(owner);self.grab_set()
        self.protocol('WM_DELETE_WINDOW',self.close)
        ttk.Label(self,text='Your current storage locations',font=('Segoe UI',13,'bold')).pack(anchor='w',padx=12,pady=8)
        ttk.Label(self,text='Select a location to view its complete path, open its folder or copy the path. Counts overlap; they are not additive.',wraplength=940).pack(anchor='w',padx=12)
        frame=ttk.Frame(self);frame.pack(fill='both',expand=True,padx=12,pady=8)
        self.tree=ttk.Treeview(frame,columns=('category','kind','files','bytes'),show='headings',selectmode='browse')
        for name,title,width in (('category','Location',330),('kind','Belongs to',320),('files','Files',65),('bytes','Storage',100)):
            self.tree.heading(name,text=title);self.tree.column(name,width=width)
        scroll=ttk.Scrollbar(frame,orient='vertical',command=self.tree.yview);self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side='left',fill='both',expand=True);scroll.pack(side='right',fill='y')
        self.tree.bind('<<TreeviewSelect>>',self.show_path);self.tree.bind('<Double-1>',lambda event:self.open_selected())
        self.path=tk.Text(self,height=3,wrap='word');self.path.pack(fill='x',padx=12);self.path.configure(state='disabled')
        controls=ttk.Frame(self);controls.pack(fill='x',padx=12,pady=5)
        ttk.Button(controls,text='Open Folder',command=self.open_selected).pack(side='left')
        ttk.Button(controls,text='Copy Path',command=self.copy_selected).pack(side='left',padx=8)
        self.status=tk.StringVar();ttk.Label(self,textvariable=self.status,wraplength=950).pack(fill='x',padx=12,pady=6)
        bar=ttk.Frame(self);bar.pack(fill='x',padx=12,pady=8)
        self.actions=[]
        if transfer is not None:
            ttk.Button(bar,text='Include another data set…',command=transfer.add_data_set).pack(side='left',padx=4)
            ttk.Button(bar,text='Include other documents…',command=transfer.add_files).pack(side='left',padx=4)
            ttk.Button(bar,text='Choose import destination…',command=transfer.choose_destination).pack(side='left',padx=4)
            ttk.Button(bar,text='Backup / operation details',command=transfer.show_operation_details).pack(side='left',padx=4)
        ttk.Button(bar,text='Close',command=self.close).pack(side='right')
        self.run(lambda:data.locations(self.database),self.display)

    def close(self):
        if self.busy:self.status.set('Please wait for the current operation to finish.');return
        previous=self.previous_grab
        self.destroy()
        if previous is not None and previous.winfo_exists():previous.grab_set();previous.focus_set()

    def run(self,function,success,failure=None):
        if self.busy:return
        self.busy=True;self.status.set('Working locally…');results=queue.Queue()
        for button in self.actions:button.configure(state='disabled')
        def work():
            try:results.put((True,function()))
            except Exception as exc:results.put((False,str(exc)))
        threading.Thread(target=work,daemon=True).start()
        def poll():
            if not self.winfo_exists():return
            try:ok,value=results.get_nowait()
            except queue.Empty:self.after(80,poll);return
            self.busy=False
            for button in self.actions:button.configure(state='normal')
            if ok:success(value)
            elif failure:failure(value)
            else:self.status.set(value);messagebox.showerror('Operation did not complete',value,parent=self)
        self.after(80,poll)

    def display(self,rows):
        self.rows=rows
        for index,row in enumerate(rows):self.tree.insert('','end',iid=str(index),values=(row['title'],row['kind'],row['files'],size_text(row['bytes'])))
        self.status.set('Managed documents are separate files. Registry, history and legacy working-document content are in SQLite; no accounting engine is present.')
        if rows:self.tree.selection_set('0');self.show_path()

    def selected(self):
        selected=self.tree.selection();return self.rows[int(selected[0])] if selected else None

    def show_path(self,event=None):
        row=self.selected();self.path.configure(state='normal');self.path.delete('1.0','end')
        if row:self.path.insert('1.0',row['path']+('\n'+row['error'] if row['error'] else '')+('' if row['exists'] else '\nNot present yet'))
        self.path.configure(state='disabled')

    def copy_selected(self):
        row=self.selected()
        if row:self.clipboard_clear();self.clipboard_append(row['path']);self.status.set('Complete path copied.')

    def open_selected(self):
        row=self.selected()
        if row:
            try:open_folder(row['path'])
            except OSError as exc:messagebox.showerror('Open Folder',str(exc),parent=self)



def confirm_operation(parent,title,text,proceed,cancel,extra=None):
    dialog=tk.Toplevel(parent);dialog.title(title);dialog.transient(parent);dialog.grab_set()
    if len(text)>1600:
        dialog.geometry('720x540')
        area=ttk.Frame(dialog,padding=12);area.pack(fill='both',expand=True)
        body=tk.Text(area,wrap='word',height=16);scroll=ttk.Scrollbar(area,command=body.yview)
        body.configure(yscrollcommand=scroll.set);body.pack(side='left',fill='both',expand=True);scroll.pack(side='right',fill='y')
        body.insert('1.0',text);body.configure(state='disabled')
    else:ttk.Label(dialog,text=text,wraplength=560,padding=16).pack(fill='x')
    result=tk.BooleanVar(value=False)
    def accept():result.set(True);dialog.destroy()
    bar=ttk.Frame(dialog,padding=12);bar.pack(fill='x')
    ttk.Button(bar,text=cancel,command=dialog.destroy).pack(side='left')
    if extra:
        def optional():dialog.destroy();parent.after_idle(extra[1])
        ttk.Button(bar,text=extra[0],command=optional).pack(side='left',padx=8)
    ttk.Button(bar,text=proceed,command=accept).pack(side='right')
    dialog.protocol('WM_DELETE_WINDOW',dialog.destroy);parent.wait_window(dialog);parent.grab_set()
    return result.get()


class StorageWindow(StorageDetails):
    """Three ordinary actions; technical storage controls are opt-in."""
    def __init__(self,owner):
        tk.Toplevel.__init__(self,owner)
        self.owner=owner;self.database=owner.registry.path;self.busy=False;self.previous_grab=self.grab_current()
        self.export_databases=[];self.export_files=[];self.import_destination=self.database.parent
        self.backup_path=None;self.operation_details='No backup operation in this session.'
        from .runtime_paths import documents_directory
        try:self.export_folder=documents_directory()
        except OSError:self.export_folder=Path.home()
        self.title('Backup & Transfer');self.geometry('700x650');self.transient(owner);self.grab_set()
        self.protocol('WM_DELETE_WINDOW',self.close)
        ttk.Label(self,text='Backup & Transfer',font=('Segoe UI',15,'bold'),padding=16).pack(anchor='w')
        ttk.Label(self,text='Save a verified backup, restore a backup, or separately remove verified personal data.\nYour application stays installed.',wraplength=600).pack(fill='x',padx=16)
        bar=ttk.Frame(self,padding=16);bar.pack(fill='x');self.actions=[]
        for text,command in (('Export Everything',self.export),('Import Everything',self.restore),('Clear Personal Data',self.clear)):
            button=ttk.Button(bar,text=text,command=command);button.pack(side='left',padx=(0,10));self.actions.append(button)
        self.status=tk.StringVar(value='Backups contain your current records and saved managed documents. Documents kept elsewhere may need separate inclusion in Advanced Details.')
        ttk.Label(self,textvariable=self.status,wraplength=600,padding=(16,8)).pack(fill='x')
        self.reveal_button=ttk.Button(self,text='Open Export Folder',command=self.reveal_backup);self.reveal_button.pack(anchor='w',padx=16,pady=8)
        self.refresh_backup_location()
        self.bind('<FocusIn>',lambda event:self.refresh_backup_location(),add='+')
        from .runtime_paths import application_directory
        locations=ttk.LabelFrame(self,text='File Locations',padding=10);locations.pack(fill='x',padx=16,pady=8)
        self.primary_locations={'personal':self.database.parent.resolve(),'application':application_directory()}
        self.location_buttons={}
        for key,title,caption in (('personal','My Personal Data','Open Personal Data Folder'),('application','Application Files','Open Application Folder')):
            ttk.Label(locations,text=title,font=('Segoe UI',10,'bold')).pack(anchor='w',pady=(5,0))
            ttk.Label(locations,text=str(self.primary_locations[key]),wraplength=640,justify='left').pack(fill='x')
            controls=ttk.Frame(locations);controls.pack(fill='x',pady=(3,6))
            opened=ttk.Button(controls,text=caption,command=lambda k=key:self.open_primary_location(k));opened.pack(side='left')
            copied=ttk.Button(controls,text='Copy Path',command=lambda k=key:self.copy_primary_location(k));copied.pack(side='left',padx=8)
            self.location_buttons[key]=(opened,copied)
        bottom=ttk.Frame(self,padding=16);bottom.pack(side='bottom',fill='x')
        advanced=ttk.Button(bottom,text='Advanced Details',command=self.open_advanced);advanced.pack(side='left');self.actions.append(advanced)
        ttk.Button(bottom,text='Close',command=self.close).pack(side='right')

    def open_advanced(self):return StorageDetails(self.owner,transfer=self)

    def open_primary_location(self,key):
        try:open_folder(self.primary_locations[key])
        except OSError as exc:messagebox.showerror('Open Folder',str(exc),parent=self)

    def copy_primary_location(self,key):
        self.clipboard_clear();self.clipboard_append(str(self.primary_locations[key]));self.status.set('Complete path copied.')

    def add_data_set(self):
        chosen=filedialog.askopenfilenames(parent=self.grab_current() or self,title='Include other saved TrustLedger data',filetypes=[('TrustLedger database','*.sqlite3')])
        self.export_databases=list(dict.fromkeys([*self.export_databases,*map(Path,chosen)]))
        self.operation_details='Additional selected data sets:\n'+'\n'.join(map(str,self.export_databases))

    def add_files(self):
        chosen=filedialog.askopenfilenames(parent=self.grab_current() or self,title='Include other personal documents')
        self.export_files=list(dict.fromkeys([*self.export_files,*map(Path,chosen)]))
        self.operation_details='Additional selected documents (copied with your permission):\n'+'\n'.join(map(str,self.export_files))

    def choose_destination(self):
        chosen=filedialog.askdirectory(parent=self.grab_current() or self,title='Choose Import Destination')
        if chosen:
            self.import_destination=Path(chosen)
            self.operation_details='Import destination: '+str(self.import_destination)
            self.status.set('Import Everything will restore and open this folder, then use it on future launches: '+str(self.import_destination))

    def save_removal_report(self):
        if not getattr(self,'removal_report',False):return
        parent=self.grab_current() or self
        path=filedialog.asksaveasfilename(parent=parent,title='Save Removal Report',defaultextension='.json',filetypes=[('JSON report','*.json')])
        if not path:return
        try:
            target=data.safe_local_path(Path(path))
            if target.is_relative_to(self.database.parent):raise ValueError('Choose a report location outside the cleared data folder.')
            with target.open('x',encoding='utf-8') as stream:stream.write(self.operation_details)
        except (OSError,ValueError) as exc:messagebox.showerror('Removal Report',str(exc),parent=parent)

    def show_operation_details(self):
        previous=self.grab_current() or self
        dialog=tk.Toplevel(previous);dialog.title('Advanced Operation Details');dialog.transient(previous);dialog.grab_set()
        view=tk.Text(dialog,width=100,height=24,wrap='word');view.pack(fill='both',expand=True,padx=10,pady=10)
        view.insert('1.0',self.operation_details);view.configure(state='disabled')
        if getattr(self,'removal_report',False):ttk.Button(dialog,text='Save Removal Report',command=self.save_removal_report).pack(pady=4)
        ttk.Button(dialog,text='Close',command=dialog.destroy).pack(pady=8)
        self.wait_window(dialog)
        if previous.winfo_exists():previous.grab_set();previous.focus_set()

    def failed(self,value):
        self.resume_session()
        self.operation_details=str(value)
        if 'unclassified' in value.lower():text='The destination contains other files TrustLedger cannot safely replace. Existing files were preserved. Choose an empty destination in Advanced Details.'
        else:text=str(value)
        self.status.set(text);messagebox.showerror('Operation did not complete',text,parent=self)

    def export(self,on_success=None):
        destination=filedialog.asksaveasfilename(parent=self.grab_current() or self,title='Save TrustLedger Backup',initialdir=str(self.export_folder),initialfile=datetime.now().strftime('TrustLedger-Backup-%Y-%m-%d_%H%M.zip'),defaultextension='.zip',filetypes=[('ZIP archive','*.zip')])
        if not destination:return
        if Path(destination).suffix.lower()!='.zip':self.failed('Choose a backup filename ending in .zip. Existing files were not changed.');return
        def done(report):
            self.backup_path=Path(destination);self.export_folder=self.backup_path.parent;self.refresh_backup_location()
            omitted=[w for w in report['warnings'] if w.startswith(('External reference not included:','Other saved data not included:','Excluded '))]
            self.operation_details=json.dumps(report,indent=2)
            text='Backup Successfully Created\n'+self.backup_path.name
            if omitted:text+='\nSome separately stored files or datasets were not included ('+str(len(omitted))+'). Review Advanced Details before treating this as your complete personal archive.'
            self.status.set(text)
            if on_success:on_success(report)
        # Finish deferred layout writes before the archive's stable-file inventory.
        self.owner.update_idletasks()
        workspace=getattr(self.owner,'workspace',None)
        if workspace is not None:workspace.flush()
        def flush_tables(widget):
            if getattr(widget,'view',None) and getattr(widget,'initialized_widths',None):widget.save_preferences(automatic=True)
            for child in widget.winfo_children():flush_tables(child)
        flush_tables(self.owner)
        def create():
            report=data.export_all(self.database,Path(destination),additional_databases=self.export_databases,external_files=self.export_files,settings_path=data.location_file())
            selected={self.database.parent,*[p.parent for p in self.export_databases]}
            report['warnings'].extend('Other saved data not included: '+str(p) for p in data.other_data_locations() if p not in selected and p.is_dir())
            return report
        self.run(create,done,self.failed)

    def refresh_backup_location(self):
        file_exists=self.backup_path is not None and self.backup_path.is_file()
        folder=self.backup_path.parent if self.backup_path else self.export_folder
        self.reveal_button.configure(text='Show Exported Backup' if file_exists else 'Open Export Folder',state='normal' if folder.is_dir() else 'disabled')

    def reveal_backup(self):
        self.refresh_backup_location()
        try:
            if self.backup_path and self.backup_path.is_file():open_file_location(self.backup_path)
            else:open_folder(self.backup_path.parent if self.backup_path else self.export_folder)
        except OSError as exc:messagebox.showerror('Open Export Location',str(exc),parent=self)

    def pause_session(self):
        session=getattr(self.owner,'session',None)
        if session is None or session.closed:return
        session.checkpoint(force=True)
        session.close()
        # Keep the barrier on this Registry until the replacement is opened.
        self.owner.registry.session=session

    def resume_session(self):
        session=getattr(self.owner,'session',None)
        if session is not None and session.closed and self.database.exists():
            from .session_recovery import Session
            self.owner.session=Session(self.database).start(self.owner.registry)

    def restore(self):
        archive=filedialog.askopenfilename(parent=self,title='Select TrustLedger Backup to Import',filetypes=[('ZIP archive','*.zip')])
        if not archive:return
        destination=self.import_destination
        def verified(report):
            if not report.get('environments') or report['environments'][0].get('schema') not in (14,15,16,17,18,19) or not report['environments'][0].get('foundation'):
                self.failed('This backup needs a compatible historical TrustLedger application. Existing data has not changed.');return
            if getattr(self.owner,'development_mode',False) and destination!=self.database.parent:
                self.failed('The development launcher retains its current data folder. Start source with --data-dir to use a different empty destination.');return
            occupied=destination.exists() and any(destination.iterdir())
            if occupied and destination!=self.database.parent:
                self.failed('Choose an empty import destination. The selected folder contains existing files; nothing was replaced.');return
            notice='Replace the entire active personal dataset at '+str(destination)+'? All existing records, Composer documents, managed attachments, generated files and identified automatic backup copies will be replaced. No records are merged. Local layout preferences, unrelated files and separately owned user backups remain. Temporary rollback protects a failed import and is removed after verified success. You may optionally Export & Verify Current Data first; a new backup is not required.'
            if occupied:
                protected=[str(p) for p in data.files_under(destination,True) if data.preserved_during_replacement(p,self.database)]
                if protected:notice+='\n\nExcluded from replacement (local preferences or separately owned files/environments):\n'+'\n'.join(protected)
            if occupied and not confirm_operation(self,'Import Everything',notice,'Replace Everything','Cancel',extra=('Export & Verify Current Data',lambda:self.export(on_success=lambda exported:verified(report)))):
                self.status.set('Import canceled. Your existing data was kept.');return
            # Same-folder replacement already has explicit consent and retains the
            # complete prior tree (including its manual checkpoint) in rollback.
            if destination!=self.database.parent and hasattr(self.owner,'resolve_session') and not self.owner.resolve_session():return
            try:self.pause_session()
            except (OSError,ValueError,sqlite3.Error) as exc:self.failed(str(exc));return
            self.run(lambda:data.restore_all(archive,destination,replace=occupied,database_name=self.database.name,expected_archive_sha256=report.get('verified_archive_sha256')),done,self.failed)
        def done(report):
            self.operation_details=json.dumps(report,indent=2)
            if destination!=self.database.parent:
                from .runtime_paths import remember_data_directory
                try:remember_data_directory(destination)
                except (OSError,ValueError) as exc:
                    self.failed('The verified restored copy is at '+str(destination)+'. The active dataset was not switched because its location could not be remembered: '+str(exc));return
            details='The complete active dataset was replaced and verified; no previous records were merged. The restored dataset will now open. No permanent automatic rollback was created. The selected ZIP was not changed.'
            if report.get('preserved_files'):details+='\nSeparately owned files and local interface preferences were retained; exact paths are in operation details.'
            if report.get('retained_paths'):details+='\nCleanup needs review. Temporary personal-data copies remain at:\n'+'\n'.join(report['retained_paths'])
            if report.get('warnings'):details+='\nReview Advanced operation details for excluded material or cleanup warnings.'
            messagebox.showinfo('Backup Successfully Imported',details,parent=self)
            self.owner.reopen_database=Path(report['database']);self.owner.destroy()
        self.run(lambda:data.verify_import_archive(archive),verified,self.failed)

    def clear(self):return ClearDataDialog(self)


class ClearDataDialog(tk.Toplevel):
    """Removal never shares an export/import prompt or an ambiguous Yes/No action."""
    def __init__(self,transfer):
        super().__init__(transfer);self.transfer=transfer;self.plan=None;self.archive=None;self.completed=False
        self.title('Clear Personal Data');self.geometry('680x350');self.transient(transfer);self.grab_set()
        self.protocol('WM_DELETE_WINDOW',self.keep)
        ttk.Label(self,text='Clear Personal Data',font=('Segoe UI',14,'bold'),padding=16).pack(anchor='w')
        self.explanation=ttk.Label(self,text="This will remove TrustLedger's personal records, attachments, recovery files, and managed generated documents from the current data folder.\n\nYour saved backup ZIPs, files outside this folder, and the TrustLedger application will not be deleted.",wraplength=620);self.explanation.pack(fill='x',padx=16)
        self.message=tk.StringVar(value='A current verified backup outside this folder is required. Click Clear Personal Data to select it.')
        ttk.Label(self,textvariable=self.message,wraplength=620,padding=16).pack(fill='x')
        self.bottom=ttk.Frame(self,padding=16);self.bottom.pack(side='bottom',fill='x')
        self.keep_button=ttk.Button(self.bottom,text='Keep My Data',command=self.keep);self.keep_button.pack(side='left')
        self.remove_button=ttk.Button(self.bottom,text='Clear Personal Data',command=self.remove);self.remove_button.pack(side='right')
        if transfer.backup_path:self.verify(transfer.backup_path)

    def save_report(self):self.transfer.save_removal_report()

    def keep(self):
        if self.transfer.busy:return
        if self.completed:self.transfer.owner.destroy();return
        self.transfer.status.set('Removal canceled. Nothing was removed.')
        self.destroy();self.transfer.grab_set()

    def select_backup(self):
        selected=filedialog.askopenfilename(parent=self,title='Select TrustLedger Backup for Verification',filetypes=[('ZIP archive','*.zip')])
        if selected:self.verify(Path(selected))

    def verify(self,archive):
        self.plan=None;self.archive=Path(archive);self.remove_button.configure(state='disabled')
        try:
            if not self.review_changes():return
        except (OSError,ValueError,sqlite3.Error) as exc:self.message.set(str(exc));self.remove_button.configure(state='normal');return
        self.message.set('Verifying the backup for the current data folder…')
        def ready(plan):
            self.plan=plan;self.remove_button.configure(text='Clear Personal Data',command=self.remove,state='normal')
            self.message.set('Verified backup: '+self.archive.name+'\nClick Clear Personal Data to remove the managed data in this folder. Backup ZIPs, unrelated files and interface preferences will remain.')
            self.transfer.operation_details=json.dumps(plan,indent=2)
        def failed(value):
            unavailable=not Path(archive).is_file()
            self.archive=None;self.message.set('Backup verification did not complete. Nothing was removed. '+str(value));self.transfer.operation_details=str(value)
            self.remove_button.configure(text='Export & Verify Current Data' if unavailable or self.outdated(value) else 'Clear Personal Data',command=self.export_current if unavailable or self.outdated(value) else self.remove,state='normal')
        self.transfer.run(lambda:data.clear_plan(self.transfer.database,self.archive),ready,failed)

    @staticmethod
    def outdated(value):return any(word in str(value).lower() for word in ('records changed','files changed','managed data changed'))

    def export_current(self):
        self.plan=None
        self.transfer.export(on_success=lambda report:self.verify(self.transfer.backup_path))

    def review_changes(self):
        # Clear checks the current working dataset against the verified ZIP; an
        # older manual Save is not a prerequisite for deliberately clearing it.
        owner=self.transfer.owner;session=getattr(owner,'session',None)
        if session is not None and not session.closed:
            from . import editor_recovery
            editor_recovery.journal(owner);session.checkpoint(force=True)
        return True

    def remove(self):
        if self.transfer.busy:return
        if self.plan is None:
            self.select_backup();return
        try:
            if not self.review_changes():return
            data.clear_plan(self.transfer.database,self.archive)
            self.transfer.pause_session()
        except (OSError,ValueError,sqlite3.Error) as exc:
            self.plan=None;self.message.set(str(exc))
            if self.outdated(exc) or self.archive is None or not self.archive.is_file():self.remove_button.configure(text='Export & Verify Current Data',command=self.export_current,state='normal')
            return
        self.remove_button.configure(state='disabled');self.keep_button.configure(state='disabled')
        def show_results(results):
            self.completed=True;self.transfer.removal_report=True
            self.transfer.operation_details=json.dumps(dict(removal=results),indent=2)
            failures=[row for result in results for row in result.get('failed',[])]
            failures.extend(dict(path=row['path'],error='Managed file remains') for result in results for row in result.get('managed_remaining',[]) if row['path'] not in {f['path'] for f in failures})
            complete=all(result.get('complete') for result in results)
            self.explanation.pack_forget()
            text=('TrustLedger’s managed personal data was cleared from the current data folder.' if complete else 'Some managed files could not be removed.\n'+failures[0]['path']+': '+failures[0].get('error',''))
            if len(failures)>1:text+='\n'+str(len(failures))+' remaining targets are listed in Operation Details and the removal report.'
            text+='\nYour saved backup ZIPs, unrelated files, interface preferences and the application were preserved.'
            self.message.set(text);self.keep_button.configure(text='Close TrustLedger',state='normal',command=self.transfer.owner.destroy)
            self.remove_button.pack_forget()
            if not hasattr(self,'report_button'):
                self.report_button=ttk.Button(self.bottom,text='Save Removal Report',command=self.save_report);self.report_button.pack(side='right')
                ttk.Button(self.bottom,text='Operation Details',command=self.transfer.show_operation_details).pack(side='right',padx=8)
            if failures:self.remove_button.configure(text='Retry Clear',state='normal');self.remove_button.pack(side='right',padx=8)
        def failed(value):show_results([dict(complete=False,failed=[dict(path=str(self.transfer.database.parent),error=str(value))])])
        self.transfer.run(lambda:data.clear_selected([self.transfer.database],self.archive,confirmation='CLEAR ALL PERSONAL DATA'),show_results,failed)
