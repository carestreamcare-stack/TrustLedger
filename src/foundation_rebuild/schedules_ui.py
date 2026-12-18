# SPDX-License-Identifier: MPL-2.0
"""One container/entry workflow over current authoritative trust records."""
from contextlib import closing
import sqlite3
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from .ui import Form, table, public_error
from .schedules import GROUP_TYPES,letters


class SchedulesPanel(ttk.Frame):
    def __init__(self,app,parent,preview_parent=None):
        super().__init__(parent);self.app=app
        from .runtime_paths import development_composer_enabled
        self.composer_mode=development_composer_enabled(app.registry)
        self.rows={};self.definitions={};self.pack(fill='both',expand=True)
        from .workspace import WrapToolbar,fit_panel_labels
        fit_panel_labels(self)
        bar=WrapToolbar(self);bar.pack(fill='x')
        self.choice=tk.StringVar();self.selector=ttk.Combobox(bar,textvariable=self.choice,state='readonly',width=13);self.selector.pack(side='left')
        self.selector.bind('<<ComboboxSelected>>',lambda e:self.show())
        for caption,callback in (('Add Schedule',lambda:self.definition()),('Edit Schedule',lambda:self.definition(True)),('Delete Schedule',self.delete)):
            ttk.Button(bar,text=caption,command=callback).pack(side='left',padx=4)
        files=WrapToolbar(self);files.pack(fill='x',pady=2)
        ttk.Button(files,text='Preview',command=self.preview).pack(side='left',padx=(0,5))
        if self.composer_mode:
            ttk.Button(files,text='Export Schedules (DOCX)',command=self.export_docx).pack(side='left',padx=(0,5))
        for caption,callback in (('Export Register (XLSX)',self.export),('Open File Location',self.open_location)):
            ttk.Button(files,text=caption,command=callback).pack(side='left',padx=(0,5))
        self.heading=tk.StringVar();ttk.Label(self,textvariable=self.heading,font=('Segoe UI',13,'bold'),wraplength=850).pack(anchor='w',pady=(10,3))
        self.semantic_note=ttk.Label(self,text='Current Administrative Schedules. Preserve schedules from executed instruments as documents or Exhibits with their original designations.',wraplength=850)
        self.semantic_note.pack(anchor='w',fill='x')
        filters=ttk.Frame(self)
        if not self.composer_mode:filters.pack(fill='x',pady=6)
        ttk.Label(filters,text='Search').pack(side='left');self.search=tk.StringVar();ttk.Entry(filters,textvariable=self.search).pack(side='left',fill='x',expand=True)
        self.search.trace_add('write',lambda *a:self.show())
        actions=WrapToolbar(self);actions.pack(fill='x')
        for caption,callback in ([] if self.composer_mode else [('Add Entry',self.add),('Edit Entry',self.edit),('Delete Entry',self.delete_entry),('View Linked Records',self.linked)]):
            ttk.Button(actions,text=caption,command=callback).pack(side='left',padx=(0,5))
        if preview_parent is not None:
            self.panes=ttk.Frame(self);self.panes.pack(fill='both',expand=True);directory=self.panes
        else:
            self.panes=ttk.Panedwindow(self,orient='horizontal');self.panes.pack(fill='both',expand=True)
            directory=ttk.Frame(self.panes);self.panes.add(directory,weight=2)
        from .registry_columns import columns,configure
        if self.composer_mode:
            self.tree=table(directory,{'identifier':('Schedule',90),'title':('Title',300),'created_at':('Date Added',170),'modified_at':('Last Changed',170)},view_key='Schedule Documents')
            self.tree.bind('<<TreeviewSelect>>',self.select_composition)
        else:
            self.tree=table(directory,{'description':('Description / Subject',280),'entry_date':('Entry date (entered)',120),'date_added':('Date Added',170),'notes':('Notes',260),**columns('related_minutes','related_exhibits','related_assets','related_entities')},view_key='Schedules')
            configure(self.tree,'entry',lambda:self.app.selected_trust)
        from .generated_preview import GeneratedPreview
        self.document_preview=GeneratedPreview(preview_parent if preview_parent is not None else self.panes,'Schedules — current saved records')
        if preview_parent is None:self.panes.add(self.document_preview,weight=3)
        from .list_order import enable_reordering
        if not self.composer_mode:enable_reordering(self.tree,self.reorder)
        self.tree.bind('<Double-1>',lambda e:self.edit())
        self.status=tk.StringVar();ttk.Label(self,textvariable=self.status,wraplength=850).pack(fill='x',side='bottom',before=self.panes)

    def select_composition(self,event=None):
        if self.tree.selection():
            key=self.tree.selection()[0]
            label=next((label for label,row in self.definitions.items() if row['id']==key),None)
            if label and self.choice.get()!=label:
                self.choice.set(label);row=self.definitions[label]
                self.heading.set('Schedule '+row['identifier']+(' — '+row['title'] if row['title'] else ''))
                self.refresh_document()

    def selected_schedule(self):return self.definitions.get(self.choice.get())
    def reorder(self,source,target):
        if self.tree.sort_column:
            self.status.set('Return to normal order from the table menu before changing presentation order.');return
        from .list_order import reordered
        keys=list(self.tree.get_children())
        try:
            self.app.registry.reorder_schedule_entries(self.selected_schedule()['id'],reordered(keys,keys.index(source),keys.index(target)))
            self.show(source);self.tree.focus(source);self.status.set('Presentation order saved.')
        except (ValueError,sqlite3.Error) as exc:self.status.set(public_error(exc))
    def move(self,direction):
        row=self.selected()
        if row:
            try:self.app.registry.move_schedule_entry(row['id'],direction);self.show(row['id'])
            except (ValueError,sqlite3.Error) as exc:self.status.set(public_error(exc))
    def selected(self):return self.rows.get(self.tree.selection()[0]) if self.tree.selection() else None
    def refresh(self):
        previous=self.selected_schedule();key=previous['id'] if previous else None
        definitions=self.app.registry.schedules(self.app.selected_trust) if self.app.selected_trust else []
        self.definitions={r['identifier']:r for r in definitions};self.selector.configure(values=tuple(self.definitions))
        self.choice.set(next((label for label,row in self.definitions.items() if row['id']==key),next(iter(self.definitions),'')));self.show()
    def show(self,select=None):
        if self.composer_mode:
            self.tree.delete(*self.tree.get_children());self.rows={}
            for row in self.definitions.values():
                self.tree.insert('','end',iid=row['id'],values=[row.get(c,'') for c in self.tree['columns']])
            row=self.selected_schedule()
            if row:self.tree.selection_set(row['id']);self.heading.set('Schedule '+row['identifier']+(' — '+row['title'] if row['title'] else ''))
            else:self.heading.set('Schedules')
            self.refresh_document();return
        definition=self.selected_schedule();selected=select or (self.tree.selection()[0] if self.tree.selection() else None)
        self.tree.delete(*self.tree.get_children());self.rows={}
        if not definition:self.heading.set('Schedules');self.refresh_document();return
        self.heading.set('SCHEDULE '+definition['identifier']+(' — '+definition['title'] if definition['title'] else ''))
        self.rows={r['id']:r for r in self.app.registry.schedule_view(definition['id'],search=self.search.get())}
        from .registry_columns import RegistryColumns
        references=RegistryColumns(self.app.registry,self.app.selected_trust)
        for row in self.rows.values():
            cells={**row,**references.values('entry',row['id'])}
            from .schedules import concise
            cells['description']=concise(row['description'])
            self.tree.insert('','end',iid=row['id'],values=[cells.get(c,'') for c in self.tree['columns']])
        if selected in self.rows:self.tree.selection_set(selected);self.tree.see(selected)
        self.app.event_generate('<<RegistryReferencesChanged>>',when='tail')
        self.refresh_document()

    def refresh_document(self):
        if self.app.selected_trust:
            from .schedule_report import schedule_report,report_blocks
            definition=self.selected_schedule()
            if not definition:self.document_preview.clear();return
            try:report=schedule_report(self.app.registry,self.app.selected_trust,schedule_id=definition['id'])
            except (OSError,ValueError) as exc:self.document_preview.clear();self.status.set(str(exc));return
            self.document_preview.show_blocks([dict(kind='heading',text=report['trust_name']),dict(text='Relationships evaluated as of '+report['as_of']),*report_blocks(report)])
        else:self.document_preview.clear()
    def definition(self,edit=False):
        if edit and self.composer_mode:return self.edit()
        if self.app.selected_trust and (not edit or self.selected_schedule()):
            if edit:
                from .ui import existing_form,focus_window
                key=self.selected_schedule()['id'];previous=existing_form(self.app,'ScheduleDefinition',lambda w:(getattr(w,'row',None) or {}).get('id')==key)
                if previous:return focus_window(previous)
            return ScheduleDefinition(self,self.selected_schedule() if edit else None)
    def add(self):
        if self.selected_schedule():return ScheduleEntryEditor(self.app,self.selected_schedule()['id'],panel=self)
    def edit(self):
        if self.composer_mode:
            if self.selected_schedule():
                from .demo_schedule_composer import open_composer
                try:return open_composer(self.app,self.selected_schedule()['id'])
                except (OSError,ValueError) as exc:self.status.set(str(exc))
            return
        if self.selected():
            from .ui import existing_form,focus_window
            key=self.selected()['id'];previous=existing_form(self.app,'ScheduleEntryEditor',lambda w:getattr(w,'key',None)==key)
            return focus_window(previous) if previous else ScheduleEntryEditor(self.app,self.selected_schedule()['id'],key,panel=self)
    def delete(self):
        definition=self.selected_schedule()
        if not definition:return
        if not messagebox.askyesno('Delete Schedule','Remove this Schedule from the current view? Underlying trust records and files will remain intact.',parent=self.app):return
        try:self.app.registry.delete_schedule(definition['id'],confirmed=True)
        except (ValueError,sqlite3.Error) as exc:self.status.set(public_error(exc));return
        self.refresh();self.status.set('Schedule removed. Underlying trust records retained.')
    def delete_entry(self):
        row=self.selected()
        if not row:return
        if not messagebox.askyesno('Delete Entry','Remove this presentation entry? Linked source records and files will remain intact.',parent=self.app):return
        try:self.app.registry.delete_schedule_entry(row['id'],confirmed=True)
        except (ValueError,sqlite3.Error) as exc:self.status.set(public_error(exc));return
        self.show();self.status.set('Entry removed. Linked records retained.')
    def linked(self):
        if self.selected():return LinkedScheduleRecords(self.app,self.app.selected_trust,self.selected()['links'])
    def preview(self):
        if self.app.selected_trust:
            from .ui import existing_form,focus_window
            previous=existing_form(self.app,'SchedulePreview',lambda w:getattr(w,'trust_id',None)==self.app.selected_trust)
            if previous:previous.refresh_report();return focus_window(previous)
            return SchedulePreview(self.app,self.app.selected_trust)
    def export_docx(self):
        from .schedule_export import ScheduleExport
        from .demo_composer_docx import schedules_docx,schedules_filename
        if not self.app.selected_trust or not self.definitions:return
        destination=filedialog.asksaveasfilename(parent=self.app,title='Export Schedules (DOCX)',initialdir=str(ScheduleExport(self.app.registry,self.app.selected_trust).export_directory()),initialfile=schedules_filename(self.app.registry,self.app.selected_trust),defaultextension='.docx',filetypes=[('Word document','*.docx')],confirmoverwrite=True)
        if destination:
            try:
                schedules_docx(self.app.registry,self.app.selected_trust,destination)
                self.status.set('Saved Schedules exported: '+str(destination))
                return destination
            except (OSError,ValueError) as exc:self.status.set(str(exc))

    def open_location(self):
        if self.app.selected_trust:
            from .platform_support import open_export_directory
            try:open_export_directory(self.app.registry,self.app.selected_trust)
            except OSError as exc:self.status.set(public_error(exc))
    def export(self):
        if not self.app.selected_trust:return
        from .schedule_export import ScheduleExport
        exporter=ScheduleExport(self.app.registry,self.app.selected_trust)
        try:
            path=filedialog.asksaveasfilename(parent=self.app,title='Export Register (XLSX)',initialdir=str(exporter.export_directory()),initialfile=exporter.export_filename(),defaultextension='.xlsx',filetypes=[('Excel workbook','*.xlsx')],confirmoverwrite=True)
            if path:exporter.export(path);self.status.set('Schedule register exported: '+path)
        except (OSError,ValueError,sqlite3.Error,ImportError) as exc:self.status.set(public_error(exc))


class ScheduleDefinition(Form):
    def __init__(self,panel,row=None):
        super().__init__(panel.app,'Edit Schedule' if row else 'Add Schedule');self.panel=panel;self.row=row;self.trust_id=panel.app.selected_trust
        identifier=row['identifier'] if row else letters(len(self.app.registry.schedules(self.trust_id))+1)
        ttk.Label(self.body,text='Schedule '+identifier+('' if row else ' (position assigned when saved)'),font=('Segoe UI',12,'bold')).pack(anchor='w')
        self.field('title','Title (optional)',row['title'] if row else '')
    def save(self):
        try:
            if self.row:self.app.registry.save_schedule(self.trust_id,self.values(),self.row['id'])
            else:self.app.registry.add_schedule(self.trust_id,self.vars['title'].get())
        except (ValueError,sqlite3.Error) as exc:self.status.set(public_error(exc));return
        self.destroy();self.panel.refresh()


class ScheduleEntryEditor(Form):
    def __init__(self,app,schedule_id,key=None,panel=None,owner=None):
        super().__init__(app,'Edit Schedule Entry' if key else 'Add Schedule Entry',owner=owner or app)
        self.schedule_id=schedule_id;self.key=key;self.panel=panel;definition=app.registry.schedule(schedule_id);self.trust_id=definition['trust_id']
        entry=app.registry.schedule_entry(key) if key else {};links=app.registry.schedule_links(key) if key else []
        self.notes_internal=not key or app.registry.schedule_notes_internal(key)
        self.child_editor=None;self.record_picker=None
        self.pairs=[(r['kind'],r['target_id']) for r in links]
        ttk.Label(self.body,text='Schedule '+definition['identifier']+(' — '+definition['title'] if definition['title'] else ''),wraplength=650).pack(anchor='w')
        ttk.Label(self.body,text='Description / Subject').pack(anchor='w',pady=(8,3))
        description=ttk.Frame(self.body);description.pack(fill='both',expand=True)
        self.texts['description']=tk.Text(description,height=12,width=65,wrap='word',undo=True,font=('Segoe UI',10))
        scroll=ttk.Scrollbar(description,command=self.texts['description'].yview);scroll.pack(side='right',fill='y')
        self.texts['description'].configure(yscrollcommand=scroll.set);self.texts['description'].pack(fill='both',expand=True)
        self.texts['description'].insert('1.0',entry.get('description',''));self.widgets['description']=self.texts['description']
        ttk.Label(self.body,text='LINKED RECORDS',font=('Segoe UI',10,'bold')).pack(anchor='w',pady=(12,4))
        bar=ttk.Frame(self.body);bar.pack(fill='x');self.link_buttons=[]
        for text,command in (('Link Existing Records',self.pick),('Remove Link',self.unlink),('Open Record',self.open)):
            button=ttk.Button(bar,text=text,command=command);button.pack(side='left',padx=(0,5));self.link_buttons.append(button)
        self.new_button=ttk.Menubutton(bar,text='Add New');self.new_button.pack(side='left')
        menu=tk.Menu(self.new_button,tearoff=False);self.new_button.configure(menu=menu)
        for caption,kind in (('Exhibit','exhibit'),('Minute','minute'),('Entity — Person','person'),('Entity — Organization','organization'),('Asset','asset')):
            menu.add_command(label=caption,command=lambda k=kind:self.new_record(k))
        self.tree=table(self.body,{'label':('Linked Record',480),'category':('Category',110)},sortable=False);self.tree.configure(height=5);self.tree.bind('<Double-1>',lambda e:self.open())
        from .list_order import enable_reordering
        enable_reordering(self.tree,self.reorder_links)
        ttk.Label(self.body,text='CLASSIFICATION',font=('Segoe UI',10,'bold')).pack(anchor='w',pady=(8,4))
        self.use_classification=tk.BooleanVar(value=entry.get('entry_kind')=='group')
        ttk.Checkbutton(self.body,text='Use Classification',variable=self.use_classification,command=self.mode_changed).pack(anchor='w')
        self.group_box=ttk.Frame(self.body);self.group_box.pack(fill='x')
        self.field('group_type','Classification Type',GROUP_TYPES.get(entry.get('group_type'),'Trust role'),choices=tuple(GROUP_TYPES.values()),readonly=True,parent=self.group_box)
        self.field('classification','Category','All current records',choices=('All current records',),readonly=True,parent=self.group_box)
        self.saved_classification=entry.get('classification','');self.update_classifications();self.vars['classification'].set(self.saved_classification or 'All current records')
        ttk.Label(self.body,text='ADDITIONAL INFORMATION',font=('Segoe UI',10,'bold')).pack(anchor='w',pady=(12,0))
        self.field('notes','Notes (internal administrative comments)' if self.notes_internal else 'Notes (preserved legacy content)',entry.get('notes',''),text=True);self.texts['notes'].configure(height=4)
        if not self.notes_internal:
            self.legacy_message=tk.StringVar(value='Legacy entry: existing Notes remain in formal output until deliberately converted.')
            ttk.Label(self.body,textvariable=self.legacy_message,wraplength=650).pack(fill='x')
            self.convert_button=ttk.Button(self.body,text='Copy legacy Notes to Description',command=self.copy_legacy_notes);self.convert_button.pack(anchor='w')
        self.field('entry_date','Date (optional, YYYY-MM-DD)',entry.get('entry_date',''))
        self.vars['group_type'].trace_add('write',lambda *a:self.update_classifications())
        self.save_button.configure(text='Save Entry');self.refresh_links();self.mode_changed()
        for button in self.save_button.master.winfo_children():
            if isinstance(button,ttk.Button) and button.cget('text')=='Cancel':button.configure(text='Close')
    def pick(self):
        if self.record_picker is not None and self.record_picker.winfo_exists():self.record_picker.lift();self.record_picker.grab_set();return self.record_picker
        self.record_picker=ScheduleRecordPicker(self);return self.record_picker
    def copy_legacy_notes(self):
        notes=self.texts['notes'].get('1.0','end-1c');description=self.texts['description'].get('1.0','end-1c')
        if notes and notes!=description and not description.endswith('\n\n'+notes):
            self.texts['description'].insert('end',('\n\n' if description else '')+notes)
        self.notes_internal=True;self.mode_changed()
    def stage_created(self,kind,key):
        if not self.winfo_exists():return
        self.add_references([dict(kind=kind,target_id=key)])
        self.status.set('Record saved separately; link staged until Save Entry. Closing this entry keeps the saved record.')
        from .editor_recovery import journal
        journal(self.app)
    def new_record(self,kind):
        if self.child_editor is not None and self.child_editor.winfo_exists():
            self.child_editor.lift();self.child_editor.grab_set();return self.child_editor
        self.app.select_trust(self.trust_id)
        if kind=='minute':
            from .minutes_ui import MinuteEditor
            child=MinuteEditor(self.app,owner=self,trust_id=self.trust_id);target='minute'
        elif kind=='exhibit':
            from .exhibits_ui import ExhibitEditor
            child=ExhibitEditor(self.app.exhibits_panel,owner=self,trust_id=self.trust_id);target='exhibit'
        else:
            from .ui import RecordEditor
            child=RecordEditor(self.app,kind=kind,owner=self);child.trust_id=self.trust_id;target='identity'
        from .relationships_ui import watch_created
        watch_created(self,child,lambda key:self.stage_created(target,key));self.child_editor=child
        return child
    def mode_changed(self):
        group=self.use_classification.get()
        for key in ('group_type','classification'):self.widgets[key].configure(state='readonly' if group else 'disabled')
        for button in self.link_buttons[:2]:button.configure(state='normal')
        if self.notes_internal and hasattr(self,'convert_button'):
            self.convert_button.configure(state='disabled')
            self.legacy_message.set('Description will be formal; Notes stay unchanged as internal comments when Save Entry is selected.')
        # Saved links remain visible and navigable when switching modes.
    def update_classifications(self):
        kind=next(k for k,v in GROUP_TYPES.items() if v==self.vars['group_type'].get())
        choices=['All current records',*self.app.registry.group_classifications(kind)]
        if self.saved_classification and self.saved_classification not in choices:choices.append(self.saved_classification)
        self.widgets['classification'].configure(values=choices);self.vars['classification'].set('All current records')
    def add_references(self,rows):
        for row in rows:
            pair=(row['kind'],row['target_id'])
            if pair not in self.pairs:self.pairs.append(pair)
        self.refresh_links()
    def refresh_links(self):
        from .schedules import ordered_links,RECORD_CATEGORIES
        self.tree.delete(*self.tree.get_children())
        rows=ordered_links([dict(kind=k,target_id=v) for k,v in self.pairs]);self.pairs=[(r['kind'],r['target_id']) for r in rows]
        with closing(self.app.registry.connect()) as db:
            for index,pair in enumerate(self.pairs):
                label=self.app.registry._schedule_target(db,*pair,self.trust_id)
                category='Asset' if pair[0]=='identity' and self.app.registry.get(pair[1])['kind']=='asset' else RECORD_CATEGORIES[pair[0]]
                self.tree.insert('','end',iid=str(index),values=(label,category))
    def reorder_links(self,source,target):
        from .list_order import reordered
        group=lambda kind:0 if kind in ('minute','resolution') else 2 if kind=='exhibit' else 1
        source=int(source);target=int(target)
        if group(self.pairs[source][0])!=group(self.pairs[target][0]):
            self.status.set('Keep actions, registry records and Exhibits in their presentation categories.');return
        self.pairs=reordered(self.pairs,source,target);self.refresh_links()
        self.tree.selection_set(str(target));self.tree.focus(str(target));self.tree.see(str(target))
        self.status.set('Save Entry to keep this order.')
    def unlink(self):
        if self.tree.selection():self.pairs.pop(int(self.tree.selection()[0]));self.refresh_links()
    def open(self):
        if self.tree.selection():
            result=open_record(self.app,self.trust_id,*self.pairs[int(self.tree.selection()[0])])
            self.child_editor=result
            result.bind('<Destroy>',lambda e:self.refresh_links() if e.widget is result and self.winfo_exists() else None,add='+')
            return result
    def save(self):
        if not self.winfo_exists():return
        try:
            values=self.values();group=self.use_classification.get()
            values['notes_internal']=self.notes_internal;values['entry_kind']='group' if group else 'record';values['group_type']=next(k for k,v in GROUP_TYPES.items() if v==values['group_type']);values['classification']='' if values['classification']=='All current records' else values['classification']
            self.key=self.app.registry.save_schedule_entry(self.schedule_id,values,self.key,self.pairs)
        except (ValueError,sqlite3.Error) as exc:self.status_label.configure(foreground='#982b24');self.status.set(public_error(exc));return
        if self.panel:self.panel.show(self.key)
        self.destroy()


class ScheduleRecordPicker(Form):
    def __init__(self,editor):
        super().__init__(editor.app,'Link Existing Records',owner=editor);self.editor=editor;self.rows={};self.sort_column=None;self.descending=False
        self.field('kind','Record Type','All Record Types',choices=('All Record Types','Entity','Asset','Relationship','Minute','Resolution','Exhibit'),readonly=True)
        self.field('search','Search');self.tree=table(self.body,{'label':('Name / Title',390),'record_type':('Record Type',100),'classification':('Classification / Category',170),'status':('Status',180)});self.tree.configure(height=9,selectmode='extended')
        for column in self.tree['columns']:self.tree.heading(column,command=lambda c=column:self.sort_by(c))
        from .ui import STATUS_COLORS
        for tag,color in STATUS_COLORS.items():self.tree.tag_configure(tag,foreground=color)
        ttk.Label(self.body,text='Entities appear once by default. Choose Relationship to reference a specific trust role. Links save with the entry.',wraplength=700).pack(anchor='w')
        self.save_button.configure(text='Add Selected')
        for button in self.save_button.master.winfo_children():
            if isinstance(button,ttk.Button) and button.cget('text')=='Cancel':button.configure(text='Close')
        for variable in self.vars.values():variable.trace_add('write',lambda *a:self.refresh())
        self.refresh()
        self.bind('<Map>',lambda event:self.widgets['search'].focus_set() if event.widget is self else None,add='+')
    def sort_by(self,column):
        self.descending=not self.descending if self.sort_column==column else False
        self.sort_column=column;self.refresh()
    def refresh(self):
        selected=set(self.tree.selection());focused=self.tree.focus()
        self.tree.delete(*self.tree.get_children());self.rows={};category=self.vars['kind'].get()
        kind={'All Record Types':None,'Entity':'identity','Asset':'identity','Relationship':'relationship','Minute':'minute','Resolution':'resolution','Exhibit':'exhibit'}[category]
        for row in self.app.registry.schedule_candidates(self.editor.trust_id,kind,self.vars['search'].get()):
            if category=='All Record Types' and row['kind']=='relationship':continue
            if category in ('Entity','Asset') and (row['record_type']=='Asset')!=(category=='Asset'):continue
            key=row['target_id'];self.rows[key]=row
        rows=sorted(self.rows.values(),key=lambda r:(r['label'].casefold(),r['kind'],r['target_id']))
        if self.sort_column:rows.sort(key=lambda r:r[self.sort_column].casefold(),reverse=self.descending)
        for row in rows:
            key=row['target_id'];self.tree.insert('','end',iid=key,values=tuple(row[k] for k in ('label','record_type','classification','status')),tags=(row['state'],))
        self.tree.selection_set([key for key in self.tree.get_children() if key in selected])
        if focused in self.rows:self.tree.focus(focused);self.tree.see(focused)
    def save(self):
        selected=set(self.tree.selection())
        if not selected:self.status.set('Select one or more records.');return
        try:self.editor.add_references([self.rows[key] for key in self.tree.get_children() if key in selected])
        except (ValueError,sqlite3.Error,OSError) as exc:self.status.set(public_error(exc));return
        self.destroy()


class SchedulePreview(Form):
    def __init__(self,app,trust_id):
        super().__init__(app,'Preview — Schedules',owner=app.grab_current());self.save_button.pack_forget()
        self.trust_id=trust_id
        ttk.Label(self.body,text='Read-only current saved-record report. Export XLSX to view page layout in a spreadsheet application.',wraplength=650).pack(anchor='w')
        frame=ttk.Frame(self.body);frame.pack(fill='both',expand=True)
        text=tk.Text(frame,wrap='word',width=86,height=25,font=('Segoe UI',11));scroll=ttk.Scrollbar(frame,command=text.yview);scroll.pack(side='right',fill='y');text.pack(fill='both',expand=True);text.configure(yscrollcommand=scroll.set)
        self.report_text=text;self.refresh_report()

    def refresh_report(self):
        from .schedule_report import schedule_report,report_blocks
        text=self.report_text;position=text.yview()[0];text.configure(state='normal');text.delete('1.0','end')
        report=schedule_report(self.app.registry,self.trust_id);text.tag_configure('heading',font=('Segoe UI',12,'bold'),spacing1=14,spacing3=6)
        text.insert('end',report['trust_name']+'\nRelationships evaluated as of '+report['as_of']+'\n','heading')
        for block in report_blocks(report):
            start=text.index('end-1c');text.insert('end',block['text']+'\n\n','heading' if block['kind']=='heading' else ())
            for a,b,color in block.get('spans',[]):
                text.tag_configure(color,foreground=color);text.tag_add(color,start+' + '+str(a)+' chars',start+' + '+str(b)+' chars')
        text.configure(state='disabled');text.yview_moveto(position)
    def save(self):self.destroy()


class ContinuityPreview(Form):
    def __init__(self,app,trust_id):
        super().__init__(app,'Continuity Summary',owner=app.grab_current())
        from .schedule_report import continuity_report
        self.trust_id=trust_id
        self.content=continuity_report(app.registry,trust_id)
        self.save_button.configure(text='Export Text')
        frame=ttk.Frame(self.body);frame.pack(fill='both',expand=True)
        detail=tk.Text(frame,wrap='word',width=82,height=24)
        scroll=ttk.Scrollbar(frame,command=detail.yview);scroll.pack(side='right',fill='y')
        detail.configure(yscrollcommand=scroll.set);detail.pack(fill='both',expand=True)
        detail.insert('1.0',self.content);detail.configure(state='disabled')

    def save(self):
        from pathlib import Path
        destination=filedialog.asksaveasfilename(parent=self,initialfile='Trust Continuity Summary.txt',
                                                  defaultextension='.txt',filetypes=[('Text files','*.txt')])
        if destination:
            try:
                Path(destination).write_text(self.content,encoding='utf-8')
            except OSError as exc:
                self.status.set(public_error(exc))
            else:
                self.status.set('Summary exported.')


def open_record(app,trust_id,kind,key):
    from .ui import existing_record_form,focus_window
    previous=existing_record_form(app,kind,key)
    if previous:
        if kind=='resolution':reveal_resolution(previous,key)
        if kind=='relationship' and hasattr(previous,'role_tree'):
            for index,row in enumerate(previous.role_items):
                if row.get('id')==key:
                    previous.role_tree.selection_set(str(index));previous.choose_role()
                    if previous.kind=='asset':previous.relationship_manager.show()
                    break
        return focus_window(previous,record_navigation=True)
    if kind=='schedule':
        from .runtime_paths import development_composer_enabled
        if development_composer_enabled(app.registry):
            from .demo_schedule_composer import open_composer
            return open_composer(app,key)
        app.select_trust(trust_id)
        return ScheduleDefinition(app.schedules_panel,app.registry.schedule(key))
    from .exhibits_ui import navigate,ExhibitEditor
    if kind=='exhibit':
        app.select_trust(trust_id);app.notebook.select(app.documents);app.document_tabs.select(app.exhibits_page);app.exhibits_panel.refresh(key)
        return ExhibitEditor(app.exhibits_panel,row=app.registry.get_exhibit(trust_id,key),owner=app.grab_current())
    if kind=='relationship':
        from .ui import RecordEditor
        rel=app.registry.get(key)
        editor=RecordEditor(app,app.registry.get(rel['target_id']),relationships=True,select_relationship=key,owner=app.grab_current())
        if editor.kind=='asset':editor.relationship_manager.show()
        return editor
    if kind=='identity':
        from .ui import RecordEditor
        return RecordEditor(app,app.registry.get(key),relationships=True,owner=app.grab_current())
    from .minutes_ui import MinuteEditor
    minute_id=key
    if kind=='resolution':
        with closing(app.registry.connect()) as db:minute_id=db.execute('SELECT minute_id FROM minute_resolutions WHERE id=?',(key,)).fetchone()[0]
    app.select_trust(trust_id)
    editor=MinuteEditor(app,minute_id,owner=app.grab_current(),trust_id=trust_id)
    if kind=='resolution':
        reveal_resolution(editor,key)
    return editor


def reveal_resolution(editor,key):
    index=next((i for i,row in enumerate(editor.resolutions) if row.get('id')==key),None)
    return editor.open_resolutions(index) if index is not None else None


class LinkedScheduleRecords(Form):
    def __init__(self,app,trust_id,links):
        super().__init__(app,'Linked Records',owner=app.grab_current());self.links=links;self.trust_id=trust_id
        self.save_button.configure(text='Open Record');self.tree=table(self.body,{'label':('Linked Record',580)})
        for i,row in enumerate(links):self.tree.insert('','end',iid=str(i),values=(row['label'],))
        self.tree.bind('<Double-1>',lambda e:self.save())
    def save(self):
        if self.tree.selection():
            row=self.links[int(self.tree.selection()[0])];return open_record(self.app,self.trust_id,row['kind'],row['target_id'])


class RelatedSchedules(Form):
    def __init__(self,app,kind,key,owner=None):
        super().__init__(app,'Related Schedules',owner=owner or app.grab_current());self.kind=kind;self.key=key
        self.save_button.configure(text='Open');self.tree=table(self.body,{'trust':('Trust',160),'schedule':('Schedule',180),'entry':('Entry',260),'status':('Status',80)})
        self.tree.bind('<Double-1>',lambda e:self.save())
        self.show()
    def show(self,select=None):
        self.tree.delete(*self.tree.get_children());self.rows=self.app.registry.schedule_references(self.kind,self.key)
        if self.kind=='identity':
            identity=self.app.registry.get(self.key)
            if identity and identity['kind']=='asset':
                combined={r['id']:r for r in self.rows}
                for relationship in self.app.registry.relationships(target_id=self.key):
                    for row in self.app.registry.schedule_references('relationship',relationship['id']):combined[row['id']]=row
                self.rows=list(combined.values())
        from .registry_columns import RegistryColumns
        projected=RegistryColumns(self.app.registry)
        for target,reasons in projected.references((self.kind,self.key)).items():
            if target[0]!='schedule':continue
            definition=self.app.registry.schedule(target[1])
            self.rows.append({**definition,'schedule_id':definition['id'],'description':'Composer document reference','included':True,'record_kind':'schedule'})
        for index,row in enumerate(self.rows):self.tree.insert('','end',iid=str(index),values=(self.app.registry.get(row['trust_id'])['name'],row['identifier']+(' — '+row['title'] if row['title'] else ''),row['description'],'Included' if row['included'] else 'Not included'))
    def save(self):
        if self.tree.selection():
            row=self.rows[int(self.tree.selection()[0])]
            if row.get('record_kind')=='schedule':
                child=open_record(self.app,row['trust_id'],'schedule',row['id'])
                if child is not None:
                    if child is not self.master:child.transient(self.master)
                    self.destroy()
                return child
            return ScheduleEntryEditor(self.app,row['schedule_id'],row['id'],owner=self,panel=self)


def ScheduleSearch(app):
    """Compatibility entry point; entry search now uses the single Registry."""
    view=app.open_global_registry();view.category.set('Schedule Entry');return view


