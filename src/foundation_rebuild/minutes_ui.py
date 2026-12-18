# SPDX-License-Identifier: MPL-2.0
"""The Minutes section and ordinary editing dialogs inside Documents."""
import tkinter as tk
import sqlite3
from copy import deepcopy
from tkinter import ttk, simpledialog, filedialog
from .minute_export import MinuteExport, MinutesLedgerExport
from .platform_support import open_document,open_export_directory
from .minute_crest import MinuteCrest
from .ui import Form, ROLE_LABELS, display, table, public_error, OrganizationHint, STATUS_COLORS, relationship_state
from .minutes import MINUTE_FIELDS, minute_notes, participant_capacities, relationship_title, relationship_text, participant_description
from datetime import date

RELATIONSHIP_HELP="Relationships are based on the Minute's action date. Roles that begin later or ended earlier won't automatically appear as active."

VOID_HELP='VOID retires this numbered record without deleting or renumbering it. Restore keeps its original number.'


class MinutesPanel(ttk.LabelFrame):
    def __init__(self,app,parent,preview_parent=None):
        super().__init__(parent,text='',padding=4); self.app=app
        self.pack(fill='both',expand=True); self.rows={}; self.sort=('sequence',False)
        from .workspace import WrapToolbar,fit_panel_labels
        fit_panel_labels(self)
        bar=WrapToolbar(self); bar.pack(fill='x')
        self.open_ledger_button=ttk.Button(bar,text='Preview',command=self.open_ledger); self.open_ledger_button.pack(side='left')
        self.export_ledger_button=ttk.Button(bar,text='Export Minute Book (DOCX)',command=self.export_ledger); self.export_ledger_button.pack(side='left',padx=6)
        ttk.Button(bar,text='Open File Location',command=self.ledger_location).pack(side='left',padx=6)
        bar=WrapToolbar(self); bar.pack(fill='x',pady=(2,0))
        self.add_button=ttk.Button(bar,text='Add Minute',command=self.add); self.add_button.pack(side='left')
        self.edit_button=ttk.Button(bar,text='Edit Minute',command=self.edit); self.edit_button.pack(side='left',padx=6)
        self.export_button=ttk.Button(bar,text='Export Selected Minute (DOCX)',command=self.export); self.export_button.pack(side='left')
        self.delete_button=ttk.Button(bar,text='Delete Minute',command=self.delete);self.delete_button.pack(side='left',padx=6)
        self.void_button=ttk.Button(bar,text='VOID Minute',command=self.void);self.void_button.pack(side='left')
        self.void_hint=OrganizationHint(self.void_button,VOID_HELP)
        crest_bar=WrapToolbar(self); crest_bar.pack(fill='x',pady=(2,0))
        self.crest_status=tk.StringVar(); ttk.Label(crest_bar,textvariable=self.crest_status).pack(side='left')
        self.crest_button=ttk.Button(crest_bar,text='Choose Crest',command=self.choose_crest); self.crest_button.pack(side='left',padx=6)
        self.clear_crest_button=ttk.Button(crest_bar,text='Remove Crest',command=self.clear_crest); self.clear_crest_button.pack(side='left')
        filters=ttk.Frame(self); filters.pack(fill='x',pady=(6,0))
        ttk.Label(filters,text='Search').pack(side='left'); self.search=tk.StringVar()
        ttk.Entry(filters,textvariable=self.search).pack(side='left',fill='x',expand=True,padx=(5,0))
        self.find_button=ttk.Button(filters,text='Find Resolution',command=self.find_resolution); self.find_button.pack(side='left',padx=(6,0))
        if preview_parent is not None:
            self.panes=ttk.Frame(self);self.panes.pack(fill='both',expand=True);directory=self.panes
        else:
            self.panes=ttk.Panedwindow(self,orient='horizontal');self.panes.pack(fill='both',expand=True)
            directory=ttk.Frame(self.panes);self.panes.add(directory,weight=2)
        from .registry_columns import columns,configure
        self.tree=table(directory,{'number':('Minute',125),'action_date':('Date of Action',115),'subject':('Subject',230),'status':('Status',80),'date_added':('Date Added',170),**columns('related_exhibits','related_schedules','related_assets','related_entities')},view_key='Minutes')
        configure(self.tree,'minute',lambda:self.app.selected_trust)
        from .generated_preview import GeneratedPreview
        self.preview=GeneratedPreview(preview_parent if preview_parent is not None else self.panes,'Minutes — Minute Book')
        if preview_parent is None:self.panes.add(self.preview,weight=3)
        self.tree.configure(height=4)
        for column in ('number','action_date','subject','status'):
            self.tree.heading(column,command=lambda c=column:self.sort_by(c))
        self.tree.bind('<<TreeviewSelect>>',lambda event:self.buttons(),add='+')
        self.tree.bind('<Double-1>',lambda event:self.edit())
        self.void_explanation=ttk.Label(self,wraplength=600,justify='left')
        self.status=tk.StringVar(); self.status_label=ttk.Label(self,textvariable=self.status,wraplength=600); self.status_label.pack(anchor='w')
        self.status.trace_add('write',lambda *args:self.status_label.configure(foreground=STATUS_COLORS['advisory'] if self.status.get().startswith(('Resolution numbers','Number conversion')) else STATUS_COLORS['recorded'] if self.status.get().startswith(('Minute marked','Minute restored','Minute exported','Minute Book exported','Opened current','Crest copied','Crest removed')) else STATUS_COLORS['missing']))
        self.search.trace_add('write',lambda *args:self.refresh())

    def selected(self):
        selection=self.tree.selection(); return self.rows.get(selection[0]) if selection else None

    def buttons(self):
        selected=self.selected()
        for button in (self.open_ledger_button,self.export_ledger_button): button.configure(state='normal' if self.app.selected_trust and self.app.registry.minutes_for_trust(self.app.selected_trust) else 'disabled')
        if selected and selected['is_void'] and selected['void_reason'].strip():
            self.void_explanation.configure(text='Minute '+selected['number']+' — VOID\nExplanation: '+selected['void_reason'])
            self.void_explanation.pack(before=self.status_label,anchor='w',fill='x',pady=(0,5))
        else: self.void_explanation.pack_forget()
        self.find_button.configure(state='normal' if self.app.selected_trust else 'disabled')
        self.add_button.configure(state='normal' if self.app.selected_trust else 'disabled')
        self.edit_button.configure(state='normal' if selected else 'disabled')
        self.export_button.configure(state='normal' if selected else 'disabled')
        self.delete_button.configure(state='normal' if selected else 'disabled')
        trust=self.app.selected_trust
        exists=bool(trust and MinuteCrest(self.app.registry,trust).path.is_file())
        self.crest_status.set('Minutes crest (optional): '+('Selected' if exists else 'None'))
        self.crest_button.configure(state='normal' if trust else 'disabled')
        self.clear_crest_button.configure(state='normal' if exists else 'disabled')
        self.void_button.configure(state='normal' if selected else 'disabled',text='Restore Minute' if selected and selected['is_void'] else 'VOID Minute')

    def refresh(self):
        selected=self.tree.selection(); trust=self.app.selected_trust
        if getattr(self,'trust_id',None)!=trust:
            self.trust_id=trust; self.search.set(''); self.status.set('')
        rows=self.app.registry.minutes_for_trust(trust,self.search.get()) if trust else []
        key,reverse=self.sort
        rows.sort(key=lambda r:r['sequence'] if key=='sequence' else r['is_void'] if key=='status' else r[key].casefold(),reverse=reverse)
        self.rows={r['id']:r for r in rows}; self.tree.delete(*self.tree.get_children())
        from .registry_columns import RegistryColumns
        references=RegistryColumns(self.app.registry,trust)
        for row in rows:
            cells=dict(number=row['number'],action_date=row['action_date'],subject=row['subject'],status='VOID' if row['is_void'] else 'Active',**references.values('minute',row['id']))
            self.tree.insert('','end',iid=row['id'],values=[cells.get(c,'') for c in self.tree['columns']])
        if selected and self.tree.exists(selected[0]): self.tree.selection_set(selected[0])
        self.buttons()
        self.app.event_generate('<<RegistryReferencesChanged>>',when='tail')
        from .generated_preview import minute_blocks
        try:
            if trust and self.app.registry.minutes_for_trust(trust):self.preview.show_blocks(minute_blocks(MinutesLedgerExport(self.app.registry,trust).document_data()))
            else:self.preview.clear('No Minutes recorded for this trust.' if trust else 'Choose a trust to preview its saved document.')
        except (OSError,ValueError,sqlite3.Error) as exc:self.preview.clear('Preview unavailable: '+public_error(exc))

    def select(self,key):
        if self.tree.exists(key): self.tree.selection_set(key); self.tree.see(key)
        self.buttons()

    def sort_by(self,key):
        key='sequence' if key=='number' else key
        self.sort=(key,not self.sort[1] if key==self.sort[0] else False); self.refresh()

    def add(self):
        if self.app.selected_trust: return MinuteEditor(self.app)

    def edit(self):
        selected=self.selected()
        if selected:
            from .ui import existing_form,focus_window
            previous=existing_form(self.app,'MinuteEditor',lambda w:getattr(w,'minute_id',None)==selected['id'])
            try:return focus_window(previous,record_navigation=True) if previous else MinuteEditor(self.app,selected['id'])
            except (OSError,ValueError,sqlite3.Error) as exc:self.status.set(public_error(exc));return None

    def void(self):
        selected=self.selected()
        if not selected: return
        void=not selected['is_void']
        reason=simpledialog.askstring('VOID Minute',VOID_HELP+'\n\nOptional explanation (blank is allowed):',parent=self.app) if void else ''
        if reason is None: return
        try: self.app.registry.set_minute_void(self.app.selected_trust,selected['id'],void,reason)
        except (ValueError,OSError,sqlite3.Error) as exc:
            self.status.set(public_error(exc)); return
        self.refresh(); self.select(selected['id']); self.status.set('Minute marked VOID.' if void else 'Minute restored. Its original number is retained.')

    def delete(self):
        selected=self.selected()
        if selected:
            from .correction_ui import RemovalDialog
            return RemovalDialog(self.app,self.app.selected_trust,'minute',selected['id'],after=lambda warnings:(self.refresh(),self.status.set('Minute removed. Its numbers and deletion history remain reserved.')))

    def export(self):
        selected=self.selected()
        if not selected: return
        try:
            exporter=MinuteExport(self.app.registry,self.app.selected_trust,selected['id'])
            path=filedialog.asksaveasfilename(parent=self.app,title='Export Selected Minute (DOCX)',initialdir=str(exporter.export_directory()),initialfile=exporter.export_filename(),defaultextension='.docx',confirmoverwrite=True,filetypes=[('Word document','*.docx')])
            if not path: return
            exporter.export(path,overwrite=True)
            self.status.set('Minute exported (saved content) to '+path)
            return path
        except (ValueError,OSError,sqlite3.Error) as exc: self.status.set(public_error(exc))

    def open_ledger(self):
        if not self.app.selected_trust: return
        try:
            path=MinutesLedgerExport(self.app.registry,self.app.selected_trust).preview()
            open_document(path); self.status.set('Opened current generated Minute Book. Edit records in TrustLedger, then open again for an updated view.')
            return path
        except (ValueError,OSError,sqlite3.Error) as exc: self.status.set(public_error(exc))

    def export_ledger(self):
        if not self.app.selected_trust: return
        try:
            exporter=MinutesLedgerExport(self.app.registry,self.app.selected_trust)
            path=filedialog.asksaveasfilename(parent=self.app,title='Export Minute Book (DOCX)',initialdir=str(exporter.export_directory()),initialfile=exporter.export_filename(),defaultextension='.docx',confirmoverwrite=True,filetypes=[('Word document','*.docx')])
            if not path: return
            exporter.export(path,overwrite=True)
            self.status.set('Minute Book exported (saved content) to '+path)
            return path
        except (ValueError,OSError,sqlite3.Error) as exc: self.status.set(public_error(exc))

    def ledger_location(self):
        if not self.app.selected_trust:return
        try:open_export_directory(self.app.registry,self.app.selected_trust)
        except OSError as exc:self.status.set(public_error(exc))

    def find_resolution(self):
        if self.app.selected_trust: return ResolutionSearch(self)

    def choose_crest(self):
        if not self.app.selected_trust: return
        source=filedialog.askopenfilename(parent=self.app,title='Choose this trust’s Minutes crest',filetypes=[('PNG / JPEG images','*.png *.jpg *.jpeg'),('PNG images','*.png'),('JPEG images','*.jpg *.jpeg')])
        if not source: return
        try:
            MinuteCrest(self.app.registry,self.app.selected_trust).select(source)
            self.buttons(); self.status.set('Crest copied for this trust’s future Minutes exports. The original image is unchanged.')
        except (ValueError,OSError,sqlite3.Error) as exc: self.status.set(public_error(exc))

    def clear_crest(self):
        if not self.app.selected_trust: return
        try:
            MinuteCrest(self.app.registry,self.app.selected_trust).clear()
            self.buttons(); self.status.set('Crest removed for this trust’s future Minutes exports. Existing exports are unchanged.')
        except (ValueError,OSError,sqlite3.Error) as exc: self.status.set(public_error(exc))


class MinuteEditor(Form):
    def __init__(self,app,minute_id=None,owner=None,*,trust_id=None):
        from .runtime_paths import development_composer_enabled
        composer_mode=development_composer_enabled(app.registry);composition=None
        if composer_mode and minute_id:
            from .demo_minute_composer import load
            composition=load(app.registry,trust_id or app.selected_trust,minute_id)
        super().__init__(app,'Edit Minute' if minute_id else 'Add Minute',owner=owner,workspace=composer_mode)
        self.trust_id=trust_id or app.selected_trust; self.minute_id=minute_id
        from .runtime_paths import development_composer_enabled
        self.composer_mode=development_composer_enabled(app.registry)
        existing=app.registry.get_minute(self.trust_id,minute_id) if minute_id else None
        self.resolutions=[dict(r) for r in existing['resolutions']] if existing else []
        self.participants=[dict(r) for r in existing['participants']] if existing else []
        trust=app.registry.get(self.trust_id)
        titlebar=ttk.Frame(self.body);titlebar.pack(fill='x',pady=(0,4))
        ttk.Label(titlebar,text=trust['name'],font=('Segoe UI',12,'bold'),wraplength=570).pack(side='left')
        self.number_label=tk.StringVar(value='Minute '+existing['number'] if existing else 'Numbers are confirmed when you Save Minute.')
        ttk.Label(titlebar,textvariable=self.number_label).pack(side='left',padx=12)
        self.pages=ttk.Notebook(self.body)
        related=ttk.Frame(self.pages) if self.composer_mode else self.body
        self.related_page=related
        if self.composer_mode:ttk.Label(related,text='References and retained associations. Double-click to open the original record.',wraplength=560).pack(anchor='w',pady=4)
        self.exhibits_button=ttk.Button(related,text='Linked Exhibits',command=self.linked_exhibits,state='normal')
        
        if not self.composer_mode:self.exhibits_button.pack(anchor='w',pady=(0,6))
        from .schedules_ui import RelatedSchedules
        self.schedules_button=ttk.Button(related,text='Related Schedules',state='normal' if minute_id else 'disabled',command=lambda:RelatedSchedules(self.app,'minute',self.minute_id,owner=self))
        
        if not self.composer_mode:self.schedules_button.pack(anchor='w',pady=(0,6))
        self.save_button.configure(text='Save Minute')
        from .minute_export_history import show as show_exports
        self.export_history_button=ttk.Button(self.save_button.master,text='Export History',command=lambda:show_exports(self),state='normal' if minute_id else 'disabled');self.export_history_button.pack(side='left',padx=4)
        for button in self.save_button.master.winfo_children():
            if isinstance(button,ttk.Button) and button.cget('text')=='Cancel': button.configure(text='Close')
        self.pending_exhibits=[]
        from .relationships_ui import new_exhibit
        if not self.composer_mode:ttk.Button(related,text='Add New Exhibit',command=lambda:new_exhibit(self)).pack(anchor='w',pady=3)
        self.direct_links=app.registry.direct_asset_minutes('minute',minute_id) if minute_id else []
        self.direct_links_base=app.registry.direct_asset_minutes('minute',minute_id,state=True) if minute_id else {}
        from .relationships_ui import DirectLinks
        self.asset_links=DirectLinks(related,self,'minute',readonly=self.composer_mode)
        self.is_void=bool(existing and existing['is_void'])
        self.pages.pack(fill='both',expand=True)
        details=ttk.Frame(self.pages,padding=4 if self.composer_mode else 8); people=ttk.Frame(self.pages,padding=8); resolutions=ttk.Frame(self.pages,padding=8)
        self.pages.add(details,text='Composer' if self.composer_mode else 'Details')
        administration=ttk.Frame(details,padding=(0,3)) if self.composer_mode else details
        if self.composer_mode:self.pages.add(related,text='Related Records')
        else:self.pages.add(people,text='Attendees / Signatories');self.pages.add(resolutions,text='Resolutions')
        metadata=ttk.Frame(details);metadata.pack(fill='x') if self.composer_mode else None
        for index,(key,caption) in enumerate((('action_date','Date of Action (YYYY-MM-DD) *'),('time','Time (optional)'),('location','Location (optional)'),('subject','Subject (optional)'))):
            parent=details
            if self.composer_mode:
                column={'action_date':0,'time':1,'location':2,'subject':3}[key]
                parent=ttk.Frame(metadata);parent.grid(row=0,column=column,sticky='ew',padx=(0,6));metadata.columnconfigure(column,weight=3 if key=='subject' else 1)
            self.field(key,caption,(existing or {}).get(key,''),parent=parent)
        if self.composer_mode:
            self.show_administration=tk.BooleanVar(value=False)
            def administration_visibility():
                if self.show_administration.get():administration.pack(fill='x',after=metadata)
                else:administration.pack_forget()
            admin_toggle=ttk.Checkbutton(titlebar,text='Notes / Administration',variable=self.show_administration,command=administration_visibility);admin_toggle.pack(side='right')
        notes_parent=details
        if self.composer_mode:
            notes_parent=administration
        self.field('notes','Notes (internal):' if self.composer_mode else 'Notes:',minute_notes(existing or {}),text=True,parent=notes_parent)
        self.texts['notes'].pack_configure(fill='both',expand=not self.composer_mode)
        if self.composer_mode:self.texts['notes'].configure(height=2)
        # The shared Form canvas normally grows only in width. Let this editor's
        # notebook and Notes also consume spare vertical space, retaining scrolling.
        if not self.composer_mode:
            body_item=self.canvas.find_all()[0]
            self.canvas.bind('<Configure>',lambda e:self.canvas.itemconfigure(body_item,height=max(e.height,self.body.winfo_reqheight())),add='+')
        if existing and existing['business']:
            ttk.Label(administration,text='Previous Business Conducted text is included in Notes. Save consolidates it; Cancel leaves the saved record unchanged.',wraplength=530).pack(anchor='w',pady=5)
        if not existing:
            self.field('abbreviation','Number suffix for new Minutes in this trust (optional)',app.registry.minute_settings(self.trust_id)['abbreviation'],parent=notes_parent if self.composer_mode else details)
        self.people_trees={}
        if not self.composer_mode:
            ttk.Label(people,text='Use Existing. All applicable relationships in this trust are recorded with the participant.',wraplength=550).pack(anchor='w')
            from .list_order import enable_reordering
            for kind,caption in (('attendee','Attendees'),('signatory','Signatories')):
                frame=ttk.LabelFrame(people,text=caption,padding=6); frame.pack(fill='both',expand=True,pady=6)
                buttons=ttk.Frame(frame); buttons.pack(fill='x')
                ttk.Button(buttons,text='Add '+('Attendee' if kind=='attendee' else 'Signatory'),command=lambda k=kind:self.add_person(k)).pack(side='left')
                ttk.Button(buttons,text='Edit Description',command=lambda k=kind:self.edit_capacity(k)).pack(side='left',padx=5)
                ttk.Button(buttons,text='Open Entity',command=lambda k=kind:self.open_participant(k)).pack(side='left',padx=3)
                ttk.Button(buttons,text='Remove',command=lambda k=kind:self.remove_person(k)).pack(side='left')
                tree=table(frame,{'name':('Name',250),'capacity':('Relationships / Description',300)},sortable=False); tree.configure(height=3); self.people_trees[kind]=tree
                enable_reordering(tree,lambda source,target,k=kind:self.reorder_people(k,source,target))
                tree.bind('<Double-1>',lambda e,k=kind:self.open_participant(k));tree.bind('<Return>',lambda e,k=kind:self.open_participant(k))
            ttk.Button(resolutions,text='Edit Resolutions',command=self.open_resolutions).pack(anchor='w')
        self.refresh_people(); self.refresh_resolutions()
        if self.composer_mode:
            from .demo_minute_composer import MinuteComposer,load,starting
            doc=composition
            self.composer=MinuteComposer(self,details,doc if doc is not None else starting(app.registry,self.trust_id,existing,self.participants,self.resolutions))
            self.composer.text.configure(height=10,width=52)
            self.bind('<Control-s>',app.manual_save);self.bind('<Command-s>',app.manual_save)
        self.save_button.configure(command=lambda:self.save(confirm=True))
        self.bind('<Control-Return>',lambda e:self.save(confirm=True))
        self.metadata_area=administration if self.composer_mode else details
        self.administrative_dates=ttk.Label(self.metadata_area)
        self.administrative_dates.pack(anchor='w')
        self.show_administrative_dates(existing)
        if self.composer_mode:self.pages.bind('<<NotebookTabChanged>>',lambda event:self.asset_links.refresh() if self.pages.select()==str(self.related_page) else None,add='+')

    def show_administrative_dates(self,row):
        from datetime import datetime
        if row:
            local=lambda value:datetime.fromisoformat(value).astimezone().strftime('%Y-%m-%d %H:%M:%S %Z')
            self.administrative_dates.configure(text='Date Recorded: '+local(row['created_at'])+'    Last Modified: '+local(row['modified_at']))
        else:self.administrative_dates.configure(text='Date Recorded: assigned on first Save')

    def export_composition(self):
        """Export the current draft without silently applying administrative edits."""
        from .minute_export import document_bytes
        from .demo_minute_composer import body_blocks
        from .minute_crest import MinuteCrest
        values=self.values()
        if self.minute_id:
            minute=self.app.registry.get_minute(self.trust_id,self.minute_id)
            from .completeness import status
            minute['_color']=status(self.app.registry,'minute',self.minute_id)[0]
        else:
            settings=self.app.registry.minute_settings(self.trust_id)
            minute=dict(number=str(settings['next_minute']).zfill(3)+(' (draft)'),is_void=0,void_reason='')
        minute={**minute,**{k:values.get(k,'') for k in ('action_date','time','location','subject')},'_composition_blocks':body_blocks(self.composer.current(),self.composer.resolver)}
        try:
            exporter=MinuteExport(self.app.registry,self.trust_id,self.minute_id)
            exporter.export_draft=True
            minute['_composition_blocks'].insert(0,dict(text='DRAFT — Uncommitted document version',kind='section',spans=[]))
            data=document_bytes(self.app.registry.get(self.trust_id),minute,MinuteCrest(self.app.registry,self.trust_id).read())
            destination=filedialog.asksaveasfilename(parent=self,title='Export Minute DOCX',initialdir=str(exporter.export_directory()),initialfile='Minute '+minute['number']+'.docx',defaultextension='.docx',filetypes=[('Word document','*.docx')],confirmoverwrite=True)
            if not destination:return
            # Reuse all existing protected-path/overwrite/lock checks and atomic output.
            exporter.document_data=lambda:data
            return exporter.export(destination,overwrite=True)
        except (ValueError,OSError,sqlite3.Error) as exc:self.save_feedback(public_error(exc))

    def export_saved(self):
        if not self.save(confirm=True):return
        exporter=MinuteExport(self.app.registry,self.trust_id,self.minute_id)
        destination=filedialog.asksaveasfilename(parent=self,title='Export Saved Minute DOCX',initialdir=str(exporter.export_directory()),initialfile=exporter.export_filename(),defaultextension='.docx',filetypes=[('Word document','*.docx')],confirmoverwrite=True)
        if not destination:return
        try:return exporter.export(destination,overwrite=True)
        except (ValueError,OSError,sqlite3.Error) as exc:self.save_feedback(public_error(exc))

    def linked_exhibits(self):
        if not self.minute_id:
            from .relationships_ui import choose_staged_exhibit
            return choose_staged_exhibit(self)
        from .exhibits_ui import LinkedExhibits
        if self.minute_id:return LinkedExhibits(self.app,self.trust_id,'minute',self.minute_id)

    def refresh_people(self):
        if getattr(self,'composer',None) is not None:self.composer.refresh_library();self.composer.text.refresh_references();self.composer.show_section()
        for kind,tree in self.people_trees.items():
            tree.delete(*tree.get_children())
            for i,row in enumerate(self.participants):
                if row['kind']==kind:
                    entity=self.app.registry.get(row['entity_id'])
                    tree.insert('','end',iid=str(i),values=(entity['name'] if entity else row['name'],participant_description(row)))

    def add_person(self,kind):
        if getattr(self,'composer',None) is not None:return self.composer.edit_minute_section(kind)
        value=self.vars['action_date'].get()
        try:
            if date.fromisoformat(value).isoformat()!=value: raise ValueError()
        except ValueError:
            ttk.Style(self).configure('MinuteDateRequired.TEntry',fieldbackground='#ffe1df')
            self.widgets['action_date'].configure(style='MinuteDateRequired.TEntry')
            self.pages.select(0); self.widgets['action_date'].focus_set()
            self.save_feedback("Enter the Minute's Date of Action to determine which registered relationships were effective.")
            return
        self.widgets['action_date'].configure(style='TEntry')
        return ParticipantPicker(self,kind)

    def reorder_people(self,kind,source,target):
        from .list_order import reordered
        slots=[i for i,row in enumerate(self.participants) if row['kind']==kind]
        rows=reordered([self.participants[i] for i in slots],slots.index(int(source)),slots.index(int(target)))
        for index,row in zip(slots,rows):self.participants[index]=row
        self.refresh_people();tree=self.people_trees[kind]
        tree.selection_set(target);tree.focus(target);tree.see(target)
        self.save_feedback('Save Minute to keep this order.')

    def edit_capacity(self,kind):
        selected=self.people_trees[kind].selection()
        if selected and getattr(self,'composer',None) is not None:
            from .demo_minute_composer import token
            from composer_prototype.model import reference
            return self.composer.edit_minute_member(kind,reference('participant',token(self.participants[int(selected[0])])))
        if selected:return self.minute_child(ParticipantEditor,int(selected[0]))

    def open_participant(self,kind):
        selected=self.people_trees[kind].selection()
        if not selected:return
        from .relationships_ui import open_target
        child=open_target(self.app,('identity',self.participants[int(selected[0])]['entity_id']))
        if child:child.bind('<Destroy>',lambda e:self.refresh_people() if e.widget is child and self.winfo_exists() else None,add='+')
        return child

    def remove_person(self,kind):
        selected=self.people_trees[kind].selection()
        if selected: self.participants.pop(int(selected[0])); self.refresh_people()

    def save_feedback(self,text,success=False):
        self.status_label.configure(foreground='#19733b' if success else '#982b24')
        self.status.set(text)

    def refresh_resolutions(self):
        if getattr(self,'composer',None) is not None:self.composer.refresh_library();self.composer.text.refresh_references()
        child=getattr(self,'resolutions_window',None)
        if child is not None and child.winfo_exists():child.refresh_rows()

    def resolution_buttons(self):
        child=getattr(self,'resolutions_window',None)
        if child is not None and child.winfo_exists():child.buttons()

    def void_resolution(self,index=None):
        child=getattr(self,'resolutions_window',None)
        if index is None:index=child.row_index(self.resolutions) if child is not None and child.winfo_exists() else None
        if index is None:return
        row=self.resolutions[index];void=not row.get('is_void')
        reason=simpledialog.askstring('VOID Resolution',VOID_HELP+'\n\nOptional explanation (blank is allowed):',parent=child if child is not None and child.winfo_exists() else self) if void else ''
        if reason is None:return
        row.update(is_void=int(void),void_reason=reason)
        self.refresh_resolutions();self.save_feedback('Save Minute to keep these changes.')

    def resolution_numbers(self):
        next_number=self.app.registry.next_resolution_number(self.trust_id,self.minute_id); numbers=[]
        for row in self.resolutions:
            if row.get('id'): numbers.append(row['number'])
            else: numbers.append(next_number); next_number+=1
        return numbers

    def remove_resolution(self,index=None):
        # Retained for protected historical deletion callers, never automatic.
        if index is None:return
        row=self.resolutions[index]
        def removed(warnings):
            self.resolutions.remove(row);self.refresh_resolutions()
            self.save_feedback('Resolution removed. Other numbers are unchanged.',success=True)
        if not row.get('id'):removed([]);return
        from .correction_ui import RemovalDialog
        return RemovalDialog(self.app,self.trust_id,'resolution',row['id'],owner=self,after=removed)

    def minute_child(self,cls,index=None):
        if cls is ResolutionEditor:return self.open_resolutions(index,add=index is None)
        from .ui import existing_form,focus_window
        from .demo_minute_composer import token
        key=token(self.participants[index])
        previous=existing_form(self.app,cls.__name__,lambda child:getattr(child,'editor',None) is self and getattr(child,'record_key',None)==key)
        return focus_window(previous) if previous else cls(self,index)

    def open_resolutions(self,index=None,add=False):
        from .ui import focus_window
        child=getattr(self,'resolutions_window',None)
        if child is None or not child.winfo_exists():
            child=ResolutionEditor(self,index);self.resolutions_window=child
        elif index is not None:child.select_resolution(index)
        if add:child.add_resolution()
        focus_window(child);return child

    def add_resolution(self):return self.open_resolutions(add=True)
    def edit_resolution(self):return self.open_resolutions()

    def confirm_update(self):
        from .storage_ui import confirm_operation
        return confirm_operation(self,'Update Existing Minute?','Update Existing Minute? Saving will replace the current working version. Previously exported documents will remain unchanged.','Save Changes','Cancel')

    def save(self,confirm=False):
        if getattr(self,'needs_reload',False): return
        if confirm and self.minute_id:
            from .editor_recovery import snapshot
            if (snapshot(self)!=getattr(self,'draft_initial',None) or getattr(self,'composer_structure_changed',False)) and not self.confirm_update():return
        values=self.values(); fields={key:values.get(key,'') for key in MINUTE_FIELDS if key not in ('is_void','void_reason')}
        fields['business']=''  # Legacy text is shown in Notes and consolidated only on explicit Save.
        committed=False;pending_people=self.participants;pending_resolutions=self.resolutions
        try:
            key=self.app.registry.save_minute(self.trust_id,fields,self.resolutions,self.participants,self.minute_id,values.get('abbreviation') if not self.minute_id else None,related_assets=self.direct_links if set(self.direct_links)!=set(self.direct_links_base) else None,related_base=self.direct_links_base,staged_exhibits=self.pending_exhibits,**({'composition':dict(doc=self.composer.current(),participants=self.participants,resolutions=self.resolutions)} if getattr(self,'composer',None) is not None else {}))
            if not self.minute_id and getattr(self,'created_callback',None):self.created_callback(key);self.created_callback=None
            self.minute_id=key; self.pending_exhibits=[]; committed=True
            self.direct_links_base=self.app.registry.direct_asset_minutes('minute',key,state=True);self.direct_links=list(self.direct_links_base);self.asset_links.refresh()
            self.composer_structure_changed=False
            saved=self.app.registry.get_minute(self.trust_id,key)
            self.show_administrative_dates(saved)
            self.resolutions=[dict(r) for r in saved['resolutions']]; self.participants=[dict(r) for r in saved['participants']]
            if getattr(self,'composer',None) is not None:
                from .demo_minute_composer import load,document_path,reference_mapping,rebase
                mapping=reference_mapping(pending_people,pending_resolutions,saved)
                self.composer.text.history=rebase(self.composer.text.history,mapping);self.composer.text.future=rebase(self.composer.text.future,mapping)
                from composer_prototype.editor import CompositionText
                CompositionText.clipboard_fragment=rebase(CompositionText.clipboard_fragment,mapping)
                for attr in ('keys','nodes','labels'):setattr(self.composer.selection,attr,rebase(getattr(self.composer.selection,attr),mapping))
                doc=load(self.app.registry,self.trust_id,key);cursor=self.composer.text.index('insert')
                if doc['nodes']!=self.composer.text.nodes():self.composer.text.load(doc['nodes'],cursor=cursor)
                self.composer.section_bindings=deepcopy(doc.get('minute_sections',{}));self.composer.remember_sections(doc['nodes'])
                self.composer.doc=doc;self.composer.path=document_path(self.app.registry,key);self.composer.saved=self.composer.current();self.composer.refresh_library();self.composer.text.refresh_references()
                self.composer.records_saved()
            self.is_void=bool(saved['is_void']); self.number_label.set('Minute '+saved['number'])
            if 'abbreviation' in self.widgets: self.widgets['abbreviation'].configure(state='disabled')
            self.exhibits_button.configure(state='normal')
            self.schedules_button.configure(state='normal')
            self.export_history_button.configure(state='normal')
            self.refresh_people(); self.refresh_resolutions(); self.app.refresh(); self.app.minutes_panel.select(key)
            numbers=', '.join(str(r['number']) for r in self.resolutions)
            self.save_feedback('Saved Minute '+saved['number']+('. Confirmed resolutions: '+numbers if numbers else '.'),success=True)
            if hasattr(self,'draft_initial'):
                from .editor_recovery import snapshot
                self.draft_initial=snapshot(self)
            return key
        except (ValueError,OSError,sqlite3.Error) as exc:
            if committed:
                self.needs_reload=True
                self.save_button.configure(state='disabled')
                self.save_feedback('Minute saved. Close and reopen it to reload the confirmed numbers before making further changes.')
            else: self.save_feedback(public_error(exc))


class MinuteChild(Form):
    def __init__(self,editor,title):
        self.editor=editor;composer=getattr(editor,'composer',None)
        self.composer_cursor=composer.text.index('insert') if composer is not None else None
        super().__init__(editor.app,title);self.transient(editor)
        self.protocol('WM_DELETE_WINDOW',self.destroy)

    def apply_staged(self,callback):
        composer=getattr(self.editor,'composer',None)
        if composer is not None:composer.structured_change(callback)
        else:callback()
        self.editor.status.set('Save Minute to keep these changes.')

    def row_index(self,rows):
        from .demo_minute_composer import token
        return next((i for i,row in enumerate(rows) if token(row)==self.record_key),None)

    def destroy(self):
        if getattr(self,'_destroying',False):return
        super().destroy()
        try:
            if self.editor.winfo_exists():
                self.editor.grab_set();composer=getattr(self.editor,'composer',None)
                if composer is not None and self.composer_cursor is not None:
                    composer.text.mark_set('insert',self.composer_cursor);composer.text.focus_set()
        except tk.TclError:pass


class ResolutionEditor(MinuteChild):
    """One visible list/text editor over the parent Minute's existing staged rows."""
    def __init__(self,editor,index=None):
        super().__init__(editor,'Resolutions — '+editor.number_label.get());self.index=None;self.record_key=None;self.loading=False;self.pending_new=set()
        editor.resolutions_window=self
        bar=ttk.Frame(self.body);bar.pack(fill='x')
        ttk.Button(bar,text='Add Resolution',command=self.add_resolution).pack(side='left')
        self.remove_button=ttk.Button(bar,text='Remove / VOID',command=self.remove_selected);self.remove_button.pack(side='left',padx=5)
        self.links_button=ttk.Button(bar,text='Linked Exhibits',command=lambda:self.links('exhibit'));self.links_button.pack(side='left',padx=3)
        self.schedules_button=ttk.Button(bar,text='Related Schedules',command=lambda:self.links('schedule'));self.schedules_button.pack(side='left',padx=3)
        self.tree=table(self.body,{'number':('Resolution',100),'text':('Text',380),'status':('Status',110)},sortable=False);self.tree.configure(height=4)
        self.tree.bind('<<TreeviewSelect>>',self.selected);self.tree.bind('<Delete>',self.delete_selected)
        self.selection_label=ttk.Label(self.body,takefocus=True);self.selection_label.pack(anchor='w',pady=4)
        self.numbering_hint=OrganizationHint(self.selection_label,'Resolutions start at 1 within this Minute. Unsaved numbers are previews; Save confirms the permanent numbers. VOID never deletes or renumbers a resolution. Refer to a resolution using its parent Minute and local number.')
        self.field('text','Resolution text (optional)','',text=True);self.texts['text'].configure(height=6)
        self.explanation=ttk.Label(self.body,wraplength=630);self.explanation.pack(anchor='w')
        self.save_button.configure(text='Done')
        ttk.Label(self.body,text='Changes are staged in this Minute until Save Minute.',wraplength=630).pack(anchor='w',pady=5)
        self.refresh_rows();self.select_resolution(index if index is not None else 0)

    def refresh_rows(self):
        if self.loading:return
        from .demo_minute_composer import token
        self.loading=True
        try:
            self.tree.delete(*self.tree.get_children())
            for i,(row,number) in enumerate(zip(self.editor.resolutions,self.editor.resolution_numbers())):
                self.tree.insert('','end',iid=token(row),values=(number,' '.join(row.get('text','').split())[:160],'VOID' if row.get('is_void') else 'VOID (Minute)' if self.editor.is_void else 'Active'))
            if self.record_key and self.tree.exists(self.record_key):self.tree.selection_set(self.record_key)
        finally:self.loading=False
        self.buttons()

    def buttons(self):
        i=self.row_index(self.editor.resolutions) if self.record_key else None;row=self.editor.resolutions[i] if i is not None else None
        self.remove_button.configure(state='normal' if row else 'disabled',text='Restore Resolution' if row and row.get('is_void') else 'VOID Resolution' if row and row.get('id') else 'Remove Resolution')
        for button in (self.links_button,self.schedules_button):button.configure(state='normal' if row and row.get('id') else 'disabled')
        self.explanation.configure(text=('VOID — '+row.get('void_reason','')) if row and row.get('is_void') else '')

    def stage_text(self):
        if self.record_key is None:return
        i=self.row_index(self.editor.resolutions)
        if i is None:return
        value=self.texts['text'].get('1.0','end-1c');row=self.editor.resolutions[i];self.pending_new.discard(self.record_key)
        if value!=row.get('text',''):
            self.apply_staged(lambda:row.update(text=value));self.refresh_rows()

    def select_resolution(self,index,stage=True):
        from .demo_minute_composer import token
        if stage:self.stage_text()
        if not self.editor.resolutions:
            self.record_key=None;self.index=None;self.texts['text'].delete('1.0','end');self.texts['text'].configure(state='disabled');self.selection_label.configure(text='No Resolutions. Use Add Resolution.');self.buttons();return
        index=max(0,min(index,len(self.editor.resolutions)-1));row=self.editor.resolutions[index];self.record_key=token(row);self.index=index
        self.tree.selection_set(self.record_key);self.tree.focus(self.record_key);self.tree.see(self.record_key)
        self.texts['text'].configure(state='normal');self.texts['text'].delete('1.0','end');self.texts['text'].insert('1.0',row.get('text',''));self.texts['text'].edit_reset()
        self.selection_label.configure(text='Resolution '+str(self.editor.resolution_numbers()[index])+(' (preview)' if not row.get('id') else ''));self.buttons()

    def selected(self,event=None):
        if self.loading:return
        keys=self.tree.selection()
        if keys and keys[0]!=self.record_key:
            from .demo_minute_composer import token
            i=next((i for i,row in enumerate(self.editor.resolutions) if token(row)==keys[0]),None)
            if i is not None:self.select_resolution(i)

    def add_resolution(self):
        self.stage_text()
        self.apply_staged(lambda:self.editor.resolutions.append(dict(text='')))
        self.refresh_rows();self.select_resolution(len(self.editor.resolutions)-1,stage=False);self.pending_new.add(self.record_key);self.texts['text'].focus_set()

    def delete_selected(self,event=None):
        i=self.row_index(self.editor.resolutions) if self.record_key else None
        # Delete must never restore an already VOID historical record.
        if i is not None and not self.editor.resolutions[i].get('is_void'):self.remove_selected()
        return 'break'

    def remove_selected(self):
        self.stage_text();i=self.row_index(self.editor.resolutions) if self.record_key else None
        if i is None:return
        row=self.editor.resolutions[i]
        if row.get('id'):self.apply_staged(lambda:self.editor.void_resolution(i))
        else:self.apply_staged(lambda:self.editor.resolutions.remove(row))
        self.refresh_rows();self.select_resolution(min(i,len(self.editor.resolutions)-1),stage=False)

    def links(self,kind):
        i=self.row_index(self.editor.resolutions) if self.record_key else None
        if i is None or not self.editor.resolutions[i].get('id'):return
        key=self.editor.resolutions[i]['id']
        if kind=='exhibit':
            from .exhibits_ui import LinkedExhibits
            return LinkedExhibits(self.app,self.editor.trust_id,'resolution',key)
        from .schedules_ui import RelatedSchedules
        return RelatedSchedules(self.app,'resolution',key,owner=self)

    def save(self):
        if self.record_key and self.row_index(self.editor.resolutions) is None:
            self.status.set('This Resolution was removed from the staged Minute. Copy any pending text before Cancel.');return
        self.stage_text();self.editor.refresh_resolutions();self.destroy()

    def destroy(self):
        if getattr(self,'_destroying',False):return
        # Cancel abandons only this window's current, never-kept new draft.
        # Existing rows and edits already staged by selection remain in the Minute.
        if self.editor.winfo_exists() and self.record_key in self.pending_new:
            index=self.row_index(self.editor.resolutions)
            if index is not None:
                row=self.editor.resolutions[index]
                if not row.get('id') and not row.get('text',''):self.apply_staged(lambda:self.editor.resolutions.remove(row))
            self.pending_new.discard(self.record_key)
        if getattr(self.editor,'resolutions_window',None) is self:self.editor.resolutions_window=None
        super().destroy()


class ParticipantEditor(MinuteChild):
    def __init__(self,editor,index):
        super().__init__(editor,'Edit Participant');self.index=index;row=editor.participants[index]
        from .demo_minute_composer import token
        self.record_key=token(row)
        ttk.Label(self.body,text='Entity: '+row['name']).pack(anchor='w')
        title,_,description=relationship_title(row)
        self.field('recorded_relationships','Recorded Relationships / Title',title);self.registered=self.vars['recorded_relationships']
        ttk.Button(self.body,text='Refresh Current Relationships from Registry',command=lambda:self.registered.set(', '.join(display(r,ROLE_LABELS) for r in participant_capacities(self.app.registry,editor.trust_id,row['entity_id'],editor.vars['action_date'].get())))).pack(anchor='w',pady=5)
        hint=ttk.Label(self.body,text='Historical snapshot (i)',takefocus=True);hint.pack(anchor='w',pady=5)
        self.history_hint=OrganizationHint(hint,'These relationships were recorded with this Minute. Correct this snapshot here when necessary. Later Registry changes do not silently update it; editing this field does not change Registry appointments.')
        self.field('extra_description','Additional Description (optional)',description)
        self.representations={'None':None};self.represented=tk.StringVar(value='None')
        if row['kind']=='signatory':
            for entity in self.app.registry.directory(kind='organization'):
                roles=participant_capacities(self.app.registry,editor.trust_id,entity['id'],editor.vars['action_date'].get())
                if roles:self.representations[entity['name']+' ['+entity['id'][:8]+']']=(entity['id'],entity['name'],', '.join(display(role,ROLE_LABELS) for role in roles))
            if row.get('represented_id'):
                for name,value in list(self.representations.items()):
                    if value and value[0]==row['represented_id']:del self.representations[name]
                self.representations[row['represented_name']+' ['+row['represented_id'][:8]+']']=(row['represented_id'],row['represented_name'],row['represented_capacity'])
        self.represented.set(next((name for name,value in self.representations.items() if value and value[0]==row.get('represented_id')),'None'))
        representation=ttk.Frame(self.body)
        if len(self.representations)>1:
            representation.pack(fill='x');ttk.Label(representation,text='Signing on behalf of (optional)').pack(anchor='w',pady=(8,3))
            self.representation_control=ttk.Combobox(representation,textvariable=self.represented,values=tuple(self.representations),state='readonly');self.representation_control.pack(fill='x')
            self.representation_control.bind('<<ComboboxSelected>>',lambda e:self.vars['represented_capacity'].set((self.representations.get(self.represented.get()) or ('','',''))[2]))
        self.field('represented_capacity','Represented capacity',row.get('represented_capacity',''),parent=representation)

    def save(self):
        index=self.row_index(self.editor.participants)
        if index is None:self.status.set('This participation was removed from the staged Minute. Close this editor.');return
        representation=self.representations.get(self.represented.get())
        def apply():
            row=self.editor.participants[index];row['capacity']=relationship_text(self.registered.get(),self.vars['extra_description'].get())
            if row['kind']=='signatory':row.update(represented_id=representation[0] if representation else None,represented_name=representation[1] if representation else '',represented_capacity=self.vars['represented_capacity'].get() if representation else '')
            self.editor.refresh_people()
        self.apply_staged(apply);self.destroy()


class ParticipantPicker(MinuteChild):
    def __init__(self,editor,kind):
        super().__init__(editor,'Add Attendee' if kind=='attendee' else 'Add Signatory'); self.kind=kind
        bar=ttk.Frame(self.body); bar.pack(fill='x')
        ttk.Label(bar,text='Use Existing - Select Entity').pack(side='left')
        self.relationship_hint=ttk.Label(bar,text='Relationships (i)',takefocus=True)
        self.relationship_hint.pack(side='right')
        self.relationship_tip=None
        self.relationship_hint.bind('<Enter>',self.show_relationship_help)
        self.relationship_hint.bind('<FocusIn>',self.show_relationship_help)
        for event in ('<Leave>','<FocusOut>','<Destroy>'):
            self.relationship_hint.bind(event,self.hide_relationship_help)
        ttk.Label(self.body,text='Entity').pack(anchor='w',pady=(8,0))
        self.search=tk.StringVar(); ttk.Entry(self.body,textvariable=self.search).pack(fill='x',pady=8)
        self.tree=table(self.body,{'name':('Name',190),'kind':('Type',100),'relationships':('Relationships',330)}); self.tree.configure(height=7)
        for tag,color in STATUS_COLORS.items(): self.tree.tag_configure(tag,foreground=color)
        self.registered=tk.StringVar()
        ttk.Label(self.body,text='Registered Relationships').pack(anchor='w',pady=(8,3))
        self.registered_label=ttk.Label(self.body,textvariable=self.registered,wraplength=510); self.registered_label.pack(anchor='w')
        self.represented=tk.StringVar(value='None'); self.organization_roles=tk.StringVar(); self.organizations={'None':None}
        if kind=='signatory':
            for org in self.app.registry.directory(kind='organization'):
                roles=participant_capacities(self.app.registry,editor.trust_id,org['id'],editor.vars['action_date'].get())
                if not roles: continue
                caption=org['name']; index=2
                while caption in self.organizations: caption=org['name']+' ('+str(index)+')'; index+=1
                self.organizations[caption]=(org,', '.join(dict.fromkeys(display(r,ROLE_LABELS) for r in roles)))
            if len(self.organizations)>1:
                ttk.Label(self.body,text='Signing on behalf of (optional)').pack(anchor='w',pady=(8,3))
                ttk.Combobox(self.body,textvariable=self.represented,values=list(self.organizations),state='readonly').pack(fill='x')
                ttk.Label(self.body,textvariable=self.organization_roles,wraplength=510).pack(anchor='w')
            self.represented.trace_add('write',lambda *args:self.organization_roles.set(self.organizations[self.represented.get()][1] if self.organizations.get(self.represented.get()) else ''))
        self.field('extra_description','Additional Description (optional)')
        self.tree.bind('<<TreeviewSelect>>',self.suggest_capacity)
        self.suggested_entity=None
        self.search.trace_add('write',lambda *args:self.refresh()); self.refresh()

    def show_relationship_help(self,event=None):
        self.hide_relationship_help()
        self.relationship_tip=tk.Toplevel(self); self.relationship_tip.overrideredirect(True)
        ttk.Label(self.relationship_tip,text=RELATIONSHIP_HELP,wraplength=380,padding=8,relief='solid').pack()
        self.relationship_tip.geometry(f'+{self.relationship_hint.winfo_rootx()}+{self.relationship_hint.winfo_rooty()+25}')

    def hide_relationship_help(self,event=None):
        if self.relationship_tip:
            self.relationship_tip.destroy(); self.relationship_tip=None

    def relationship_summary(self,entity_id):
        action_date=self.editor.vars['action_date'].get()
        active=participant_capacities(self.app.registry,self.editor.trust_id,entity_id,action_date)
        roles=self.app.registry.relationships(trust_id=self.editor.trust_id,target_id=entity_id,rel_type='role')
        labels=[display(role,ROLE_LABELS)+(' (start date unrecorded)' if any(r['label'].casefold()==role.casefold() and not (r['start_date'] or r['effective_date']) for r in roles) else '') for role in active]
        for role in self.app.registry.relationships(trust_id=self.editor.trust_id,target_id=entity_id,rel_type='role'):
            if role['label'].casefold() in {label.casefold() for label in active}: continue
            start=role.get('start_date') or role.get('effective_date') or ''; end=role.get('end_date') or ''
            detail=('begins '+start) if start and start>action_date else ('ended '+end) if end and end<action_date else 'not applicable on this date'
            labels.append(display(role['label'],ROLE_LABELS)+' ('+detail+'; not active)')
        return ', '.join(dict.fromkeys(labels))

    def suggest_capacity(self,event=None):
        selected=self.tree.selection()
        if not selected or selected[0]==self.suggested_entity: return
        self.suggested_entity=selected[0]
        choices=participant_capacities(self.app.registry,self.editor.trust_id,selected[0],self.editor.vars['action_date'].get())
        choices=list(dict.fromkeys(display(role,ROLE_LABELS) for role in choices))
        self.registered.set(', '.join(choices))
        roles=self.app.registry.relationships(trust_id=self.editor.trust_id,target_id=selected[0],rel_type='role')
        self.registered_label.configure(foreground=STATUS_COLORS['missing'] if choices and any(not (r['start_date'] or r['effective_date']) for r in roles) else STATUS_COLORS['recorded'])
        self.vars['extra_description'].set('')

    def refresh(self):
        self.tree.delete(*self.tree.get_children()); self.rows={}
        for row in self.app.registry.directory(search=self.search.get()):
            if row['kind'] not in ('person','organization','trust') or self.kind=='signatory' and row['kind']!='person': continue
            self.rows[row['id']]=row; self.tree.insert('','end',iid=row['id'],values=(row['name'],row['kind'].title(),self.relationship_summary(row['id'])),tags=(relationship_state(self.app.registry.relationships(trust_id=self.editor.trust_id,target_id=row['id'],rel_type='role'),self.editor.vars['action_date'].get()),))

    def save(self):
        selected=self.tree.selection()
        if not selected: self.status.set('Select a Registry identity.'); return
        # Selection events can still be queued when Save is pressed immediately.
        description=self.vars['extra_description'].get()
        if selected[0]!=self.suggested_entity:
            initial=self.suggested_entity is None
            self.suggest_capacity()
            if initial and description: self.vars['extra_description'].set(description)
        row=self.rows[selected[0]]
        if any(r['kind']==self.kind and r['entity_id']==row['id'] for r in self.editor.participants):
            self.status.set('Already selected. Edit the existing participant description instead.'); return
        participant=dict(entity_id=row['id'],kind=self.kind,capacity=relationship_text(self.registered.get(),self.vars['extra_description'].get()),name=row['name'])
        represented=self.organizations.get(self.represented.get())
        if represented:
            org,roles=represented; participant.update(represented_id=org['id'],represented_name=org['name'],represented_capacity=roles)
        self.editor.participants.append(participant)
        self.editor.refresh_people(); self.destroy()



class ResolutionSearch(tk.Toplevel):
    """Search the existing resolution rows, always with their parent Minute."""
    def __init__(self,panel):
        super().__init__(panel.app); self.panel=panel; self.app=panel.app; self.trust_id=self.app.selected_trust
        self.title('Find Resolution'); self.transient(self.app);self.geometry('850x460')
        body=ttk.Frame(self,padding=12);body.pack(fill='both',expand=True)
        ttk.Label(body,text=self.app.registry.get(self.trust_id)['name']).pack(anchor='w')
        self.search=tk.StringVar();ttk.Label(body,text='Find Resolution').pack(anchor='w')
        entry=ttk.Entry(body,textvariable=self.search);entry.pack(fill='x');entry.focus_set()
        footer=ttk.Frame(body);footer.pack(side='bottom',fill='x')
        self.open_button=ttk.Button(footer,text='Open Minute',command=self.open_result);self.open_button.pack(side='right')
        self.detail=tk.StringVar();ttk.Label(body,textvariable=self.detail,wraplength=790,justify='left').pack(side='bottom',anchor='w',fill='x')
        self.tree=table(body,{'minute':('Minute',110),'number':('Resolution',85),'date':('Date of Action',110),'text':('Description',320),'status':('Status',70)})
        self.tree.bind('<<TreeviewSelect>>',lambda event:self.details())
        self.tree.bind('<Double-1>',lambda event:self.open_result());self.tree.bind('<Return>',lambda event:self.open_result())
        self.bind('<Escape>',lambda event:self.destroy());self.search.trace_add('write',lambda *args:self.refresh());self.refresh()

    def refresh(self):
        selected=self.tree.selection();self.tree.delete(*self.tree.get_children())
        self.rows={r['id']:r for r in self.app.registry.find_resolutions(self.trust_id,self.search.get())}
        for key,row in self.rows.items():
            self.tree.insert('','end',iid=key,values=(row['minute_number'],row['number'],row['action_date'],' '.join(row['text'].split())[:140],row['status']))
        if selected and self.tree.exists(selected[0]):self.tree.selection_set(selected[0])
        self.details()

    def details(self):
        selected=self.tree.selection();row=self.rows.get(selected[0]) if selected else None
        self.detail.set(('Minute '+row['minute_number']+', Resolution '+str(row['number'])+' — '+row['text']+('\nExplanation: '+(row['void_reason'] or row['minute_void_reason']) if row['status']=='VOID' and (row['void_reason'] or row['minute_void_reason']) else '')) if row else '')

    def open_result(self):
        selected=self.tree.selection();row=self.rows.get(selected[0]) if selected else None
        if not row:return
        self.app.select_trust(self.trust_id);self.app.notebook.select(self.app.documents);self.app.document_tabs.select(self.app.minutes_page)
        self.panel.search.set('');self.panel.refresh();self.panel.select(row['minute_id'])
        from .ui import existing_record_form
        editor=existing_record_form(self.app,'minute',row['minute_id']) or MinuteEditor(self.app,row['minute_id'],trust_id=self.trust_id)
        index=next(i for i,r in enumerate(editor.resolutions) if r['id']==row['id'])
        editor.open_resolutions(index)
        self.destroy();return editor
