# SPDX-License-Identifier: MPL-2.0
"""Milestone 1: a selected trust, its people/roles and its assets."""
import sqlite3
import tkinter as tk
from datetime import date
from tkinter import messagebox, ttk, filedialog
from .certificate import Certificate, CertificateError
from .platform_support import open_document, open_file_location, DocumentOpenError
from .registry import Registry, RelationshipExists
from .backend import CATEGORIES, TIN_TYPES, DeletionBlocked, DeletionReviewChanged, CONTINUITY_STATES

from .minutes import ROLE_LABELS

ASSOCIATIONS={'ownership':'Ownership','custody':'Custody','unspecified':'Unspecified'}
from .help_content import HINTS
DATE_HELP=HINTS['dates']
ORGANIZATION_HELP='Businesses, associations, LLCs, corporations, PMAs, and similar organizations.'


STATUS_COLORS={'recorded':'#19733b','missing':'#982b24','advisory':'#996300'}


def existing_form(app,name,matches):
    """Locate a live view by purpose and stable record identity, not its title."""
    pending=list(app.winfo_children())
    while pending:
        widget=pending.pop();pending.extend(widget.winfo_children())
        if type(widget).__name__==name and matches(widget):return widget
    return None


def focus_window(window,*,record_navigation=False):
    """Restore a view while respecting an existing modal grab."""
    if window.state() in ('iconic','withdrawn'):window.deiconify()
    window.lift()
    try:modal=window.grab_current()
    except (KeyError,tk.TclError):return window
    if record_navigation and modal is not None and modal is not window:
        # A real child dialog must finish before its parent can close. A separate
        # record window (notably ScheduleComposer) may instead be only a WM
        # transient descendant. Detach that source's WM ownership before raising
        # its ancestor; reversing the transient relationship would create a loop.
        if not str(modal).startswith(str(window)+'.'):
            source=modal.winfo_toplevel();ancestor=source;seen=set()
            while str(ancestor) not in seen:
                seen.add(str(ancestor));parent=str(ancestor.transient())
                if not parent:break
                if parent==str(window):source.transient(window._root());break
                ancestor=window.nametowidget(parent)
            window.record_return_owner=source
            window.grab_set();modal=window
    target=modal.winfo_toplevel() if modal is not None and modal.winfo_exists() else window
    if target.state() in ('iconic','withdrawn'):target.deiconify()
    target.lift();target.focus_set();return window


def existing_record_form(app,kind,key):
    """Shared lookup for the established record-navigation entry points."""
    if kind=='relationship':
        row=app.registry.get(key)
        if not row:return None
        kind,key='identity',row['target_id']
    if kind=='resolution':
        from contextlib import closing
        with closing(app.registry.connect()) as db:row=db.execute('SELECT minute_id FROM minute_resolutions WHERE id=?',(key,)).fetchone()
        if not row:return None
        kind,key='minute',row[0]
    identities={'identity':('RecordEditor',lambda w:getattr(w,'identity',{}).get('id')),
                'minute':('MinuteEditor',lambda w:getattr(w,'minute_id',None)),
                'exhibit':('ExhibitEditor',lambda w:(getattr(w,'row',None) or {}).get('id')),
                'entry':('ScheduleEntryEditor',lambda w:getattr(w,'key',None))}
    identities['schedule']=('ScheduleComposer',lambda w:getattr(w,'schedule_id',None))
    if kind not in identities:return None
    name,identity=identities[kind];return existing_form(app,name,lambda w:identity(w)==key)


def relationship_state(rows,on_date=None):
    if not rows: return ''
    today=on_date or date.today().isoformat()
    if any(not (r.get('start_date') or r.get('effective_date')) for r in rows): return 'missing'
    if any(not r.get('active',1) or (r.get('start_date') or r.get('effective_date') or '')>today or r.get('end_date') and r['end_date']<today for r in rows): return 'advisory'
    return 'recorded'


class OrganizationHint:
    """The single owner-requested Organization explanation; no glossary system."""
    def __init__(self,widget,text=ORGANIZATION_HELP):
        self.text=text; self.widget=widget; self.tip=None; self.job=None
        widget.bind('<Enter>',self.schedule,add='+'); widget.bind('<FocusIn>',self.schedule,add='+')
        for event in ('<Leave>','<FocusOut>','<Destroy>'): widget.bind(event,self.hide,add='+')
    def schedule(self,event=None):
        self.hide(); self.job=self.widget.after(400,self.show)
    def show(self):
        if self.job:self.widget.after_cancel(self.job)
        self.job=None
        if not self.widget.winfo_exists() or not self.text: return
        self.tip=tk.Toplevel(self.widget); self.tip.overrideredirect(True)
        ttk.Label(self.tip,text=self.text,wraplength=360,padding=10,relief='solid').pack()
        self.tip.update_idletasks()
        x=min(self.widget.winfo_rootx(),self.widget.winfo_screenwidth()-self.tip.winfo_reqwidth()-10)
        y=min(self.widget.winfo_rooty()+25,self.widget.winfo_screenheight()-self.tip.winfo_reqheight()-10)
        self.tip.geometry(f'+{max(0,x)}+{max(0,y)}')
    def hide(self,event=None):
        if self.job:
            self.widget.after_cancel(self.job); self.job=None
        if self.tip: self.tip.destroy(); self.tip=None

def display(value,choices): return choices.get(value,value)
def stored(value,choices): return next((key for key,label in choices.items() if label.casefold()==value.casefold()),value.strip())

def table(parent,columns,view_key=None,sortable=True):
    area=ttk.Frame(parent); area.pack(fill='both',expand=True,pady=8)
    area.rowconfigure(0,weight=1); area.columnconfigure(0,weight=1)
    from .table_display import RecordTable
    tree=RecordTable(area,columns=tuple(columns),show='headings',selectmode='browse')
    for key,(title,width) in columns.items():
        tree.heading(key,text=title); tree.column(key,width=width,minwidth=80)
    tree.grid(row=0,column=0,sticky='nsew')
    scroll=ttk.Scrollbar(area,command=tree.yview); scroll.grid(row=0,column=1,sticky='ns')
    horizontal=ttk.Scrollbar(area,orient='horizontal',command=tree.xview); horizontal.grid(row=1,column=0,sticky='ew')
    def vertical(*args):scroll.set(*args);tree.changed()
    def sideways(*args):horizontal.set(*args);tree.changed()
    tree.configure(yscrollcommand=vertical,xscrollcommand=sideways)
    if view_key or len(columns)>1:
        owner=parent
        while owner.master is not None and not type(owner).__module__.startswith('foundation_rebuild'):owner=owner.master
        tree.sortable=sortable
        tree.enable_preferences(view_key or type(owner).__name__+':'+','.join(columns))
        tree.display_footer=ttk.Frame(area)
        tree.display_footer.grid(row=2,column=0,columnspan=2,sticky='ew')
    return tree


class Form(tk.Toplevel):
    def __init__(self,app,title,owner=None,*,workspace=False):
        return_focus=(app.focus_get() or owner.focus_lastfor()) if owner else None
        super().__init__(owner or app); self.app=app
        from .editing import install_text_editing
        install_text_editing(app)
        self.title(title); self.transient(owner or app); self.grab_set()
        if owner:
            self.bind('<Map>',lambda event:self.focus_set() if event.widget is self else None,add='+')
        def return_to_owner(event):
            if event.widget is not self:return
            # Tk variable traces retain their Python dialog callbacks after
            # widget destruction unless explicitly removed.
            for variable in getattr(self,'vars',{}).values():
                for modes,callback in variable.trace_info():
                    try:variable.trace_remove(modes,callback)
                    except tk.TclError:pass
            try:
                target=getattr(self,'record_return_owner',owner or app)
                while target is not app and (not target.winfo_exists() or getattr(target,'_destroying',False)):target=target.master
                if target.winfo_exists() and not getattr(target,'_destroying',False) and self.grab_current() in (None,self,target,owner):
                    if target.state() in ('iconic','withdrawn'):target.deiconify()
                    target.lift()
                    if target is not app:target.grab_set()
                    (return_focus if target is owner and return_focus and return_focus.winfo_exists() else target).focus_set()
            except tk.TclError:pass  # Parent/application may itself be closing.
        self.bind('<Destroy>',return_to_owner,add='+')
        self.vars={}; self.texts={}; self.widgets={}
        bottom=ttk.Frame(self,padding=6 if workspace else 12); bottom.pack(side='bottom',fill='x')
        self.status=tk.StringVar()
        self.status_label=ttk.Label(bottom,textvariable=self.status,foreground='#982b24',wraplength=450)
        self.status_label.pack(fill='x',pady=(0,5))
        if workspace:
            def feedback_layout(*args):
                if self.status.get():self.status_label.pack(fill='x',pady=(0,4),before=self.save_button)
                else:self.status_label.pack_forget()
            self.status.trace_add('write',feedback_layout)
            self.status_label.pack_forget()
        self.save_button=ttk.Button(bottom,text='Save',command=self.save); self.save_button.pack(side='right')
        ttk.Button(bottom,text='Cancel',command=self.destroy).pack(side='right',padx=8)
        self.canvas=tk.Canvas(self,highlightthickness=0)
        scroll=ttk.Scrollbar(self,command=self.canvas.yview); scroll.pack(side='right',fill='y')
        self.canvas.pack(fill='both',expand=True); self.canvas.configure(yscrollcommand=scroll.set)
        self.body=ttk.Frame(self if workspace else self.canvas,padding=8 if workspace else 16)
        if workspace:
            # A document workspace owns its inner scrollbars. Do not constrain it
            # to a canvas window's requested height or scroll the whole editor.
            self.canvas.pack_forget();scroll.pack_forget();self.body.pack(fill='both',expand=True)
        item=self.canvas.create_window((0,0),window=self.body,anchor='nw') if not workspace else None
        self.body.bind('<Configure>',lambda e:self.canvas.configure(scrollregion=self.canvas.bbox('all')))
        self.canvas.bind('<Configure>',lambda e:self.canvas.itemconfigure(item,width=e.width) if item is not None else None)
        def wheel(event):
            if event.widget.winfo_class() not in ('Text','Treeview','TCombobox') and event.delta:
                self.canvas.yview_scroll(-1 if event.delta>0 else 1,'units'); return 'break'
        if not workspace:self.bind('<MouseWheel>',wheel)
        self.bind('<Escape>',lambda e:self.destroy()); self.bind('<Control-Return>',lambda e:self.save())
        job=self.after_idle(self.fit)
        def cancel(event):
            if event.widget is self:
                try: self.after_cancel(job)
                except tk.TclError: pass
        self.bind('<Destroy>',cancel,add='+')

    def field(self,key,caption,value='',choices=None,text=False,parent=None,readonly=False):
        parent=parent or self.body
        ttk.Label(parent,text=caption).pack(anchor='w',pady=(8,3))
        if text:
            control=tk.Text(parent,height=3,width=48,wrap='word',undo=True,font=('Segoe UI',10))
            control.insert('1.0',value); self.texts[key]=control
        else:
            variable=tk.StringVar(value=value); self.vars[key]=variable
            control=ttk.Combobox(parent,textvariable=variable,values=choices,state='readonly' if readonly else 'normal') if choices else ttk.Entry(parent,textvariable=variable)
        control.pack(fill='x'); self.widgets[key]=control
        return control

    def values(self):
        return {**{k:v.get() for k,v in self.vars.items()},**{k:t.get('1.0','end-1c') for k,t in self.texts.items()}}

    def destroy(self):
        self._destroying=True
        super().destroy()
        app=getattr(self,'app',None)
        session=getattr(app,'session',None)
        if session is not None and not session.closed and not getattr(app,'restoring_editors',False):
            from .editor_recovery import journal
            journal(app)

    def fit(self):
        self.update_idletasks()
        from .editor_recovery import register
        register(self)
        if type(self).__name__=='ImportReview':
            from .editor_recovery import journal
            journal(self.app)
        width=min(max(560,self.body.winfo_reqwidth()+40),self.winfo_screenwidth()-60)
        height=min(max(220,self.body.winfo_reqheight()+105),self.winfo_screenheight()-100)
        self.minsize(min(width,420),min(height,220)); self.geometry(f'{width}x{height}')

    def commit(self,operation,after=None):
        try: result=operation()
        except RelationshipExists as exc:
            entity=self.app.registry.get(exc.record['target_id']); trust=self.app.registry.get(exc.record['trust_id'])
            self.status_label.configure(foreground=STATUS_COLORS['advisory'])
            self.status.set((entity['name'] if entity else 'This record')+' already has '+display(exc.record['label'],ROLE_LABELS)+' in '+(trust['name'] if trust else 'this trust')+' for overlapping dates. Edit the existing relationship or enter a separate term.')
            if hasattr(self,'offer_existing'): self.offer_existing(exc.record,exc.attempted)
            return None
        except __import__('foundation_rebuild.identity_names',fromlist=['DuplicateEntity']).DuplicateEntity as exc:
            self.status.set(str(exc))
            from .relationships_ui import Choose
            def chosen(key):
                self.reuse_identity=key
                if isinstance(self,AddForm):
                    self.mode.set('existing');self.switch_mode();self.populate()
                    if self.picker.exists(key):self.picker.selection_set(key)
                    else:
                        self.status.set('The existing Entity is outside this picker’s active filter. Its record is open for review; no duplicate was created.')
                        RecordEditor(self.app,self.app.registry.get(key),relationships=True,owner=self)
                else:RecordEditor(self.app,self.app.registry.get(key),relationships=True,owner=self)
            if messagebox.askyesno('Existing Entity','An Entity with this name and type exists. Choose Yes to reuse/open it, or No to describe a genuinely different Entity.',parent=self):
                Choose(self,'Reuse Existing Entity',[(r['id'],r['name']+' — '+(r['disambiguation'] or r['kind'])+' ['+r['id'][:8]+']') for r in exc.records],chosen)
            else:
                from tkinter import simpledialog
                reason=simpledialog.askstring('Distinct Entity','Distinguishing note for this different Entity (Cancel leaves it unsaved):',parent=self)
                if reason and reason.strip():self.disambiguation=reason.strip();return self.save()
            return None
        except (ValueError,sqlite3.Error,OSError) as exc:
            self.status_label.configure(foreground=STATUS_COLORS['missing'])
            self.status.set(public_error(exc)); return None
        self.destroy()
        if after: after(result)
        else: self.app.refresh()
        return result


def public_error(exc):
    if isinstance(exc,sqlite3.Error): return 'The change could not be saved. Your records have not been changed.'
    if 'Invalid isoformat' in str(exc): return 'Use YYYY-MM-DD dates or leave optional dates blank.'
    return str(exc)


class TaxFields:
    def __init__(self,parent):
        self.kind=tk.StringVar(value='EIN'); self.number=tk.StringVar(); self.show=tk.BooleanVar()
        self.frame=ttk.LabelFrame(parent,text='Tax Identification (optional)',padding=8); self.frame.pack(fill='x',pady=8)
        self.frame.columnconfigure(1,weight=1)
        ttk.Label(self.frame,text='Tax ID Type').grid(row=0,column=0,sticky='w')
        ttk.Label(self.frame,text='Tax ID Number').grid(row=0,column=1,sticky='w',padx=8)
        ttk.Combobox(self.frame,textvariable=self.kind,values=TIN_TYPES,state='readonly',width=8).grid(row=1,column=0,sticky='ew')
        self.entry=ttk.Entry(self.frame,textvariable=self.number,show='*'); self.entry.grid(row=1,column=1,sticky='ew',padx=8)
        ttk.Checkbutton(self.frame,text='Show Number',variable=self.show,command=self.toggle).grid(row=1,column=2)
    def toggle(self): self.entry.configure(show='' if self.show.get() else '*')
    def values(self): return dict(identifier_type=self.kind.get(),identifier_value=self.number.get())


class RecordEditor(Form):
    def __init__(self,app,identity=None,relationships=False,select_relationship=None,kind='trust',owner=None):
        self.identity=identity or {}; self.kind=self.identity.get('kind',kind)
        super().__init__(app,('Edit ' if identity else 'New ')+self.kind.title(),owner=owner)
        if identity and self.kind=='asset':ttk.Button(self.body,text='Delete Record',command=lambda:DeleteTrustForm(app,identity['id'],owner=self)).pack(anchor='w',pady=(0,5))
        if identity and self.kind!='asset':
            if self.kind!='trust':ttk.Button(self.body,text='Delete Record',command=lambda:DeleteTrustForm(app,identity['id'],owner=self)).pack(anchor='w',pady=(0,5))
            ttk.Button(self.body,text='Related Exhibits',command=self.related_exhibits).pack(anchor='w',pady=(0,5))
            from .schedules_ui import RelatedSchedules
            ttk.Button(self.body,text='Related Schedules',command=lambda:RelatedSchedules(self.app,'identity',identity['id'],owner=self)).pack(anchor='w',pady=(0,5))
        self.field('name','Name',self.identity.get('name',''))
        if self.kind=='trust': self.field('formation_date','Formation date (optional, YYYY-MM-DD)',self.identity.get('formation_date',''))
        if self.kind=='asset': self.field('category','Category',self.identity.get('category','other'),choices=CATEGORIES,readonly=True)
        self.notes_area=ttk.Frame(self.body) if self.kind in ('person','organization') else self.body
        if self.notes_area is not self.body:self.notes_area.pack(fill='x')
        self.field('description' if self.kind=='asset' else 'notes','Description (optional)' if self.kind=='asset' else 'Notes (optional)',self.identity.get('description' if self.kind=='asset' else 'notes',''),text=True,parent=self.notes_area)
        if self.kind!='asset':
            from .entity_contacts import FIELDS
            contacts=app.registry.get(self.identity['id']) if identity else {}
            box=ttk.LabelFrame(self.body,text='Entity contact information (optional; shared across trusts)',padding=8);box.pack(fill='x',pady=8);self.contacts_box=box
            for key,caption in FIELDS.items():self.field(key,caption,(contacts or {}).get(key,''),text=key.endswith('_address'),parent=box)
        if self.kind=='asset' and identity:
            warnings=app.registry.asset_warnings(identity['id'])
            if warnings: ttk.Label(self.body,text='Potential Ownership Conflict\n'+'\n'.join(warnings),foreground='#996300',wraplength=550).pack(anchor='w',fill='x')
        self.tax_items=[]; self.tax_index=0
        if self.kind!='asset':
            self.tax_items=app.registry.tax_identifiers(self.identity['id'],True) if identity else []
            if not self.tax_items: self.tax_items=[{}]
            self.tax_index=next((i for i,row in enumerate(self.tax_items) if row.get('is_primary')),0)
            self.primary_choice=None
            if len(self.tax_items)>1:
                ttk.Label(self.body,text='Primary number (existing references)').pack(anchor='w',pady=(8,0))
                self.primary_choice=ttk.Combobox(self.body,state='readonly',values=[str(i+1)+' — '+r['identifier_type'] for i,r in enumerate(self.tax_items)])
                self.primary_choice.pack(fill='x'); self.primary_choice.current(self.tax_index)
                self.primary_choice.bind('<<ComboboxSelected>>',self.choose_tax)
            self.tax=TaxFields(self.body); self.load_tax()
        self.pending_exhibits=[]
        self.direct_links=app.registry.direct_asset_minutes('asset',self.identity['id']) if identity and self.kind=='asset' else []
        self.direct_links_base=app.registry.direct_asset_minutes('asset',self.identity['id'],state=True) if identity and self.kind=='asset' else {}
        if self.kind=='asset':
            from .relationships_ui import RelationshipManager
            self.relationship_manager=RelationshipManager(self)
            ttk.Button(self.body,text='Manage Relationships',command=self.relationship_manager.show).pack(anchor='w',pady=6)
        self.manage_roles=self.kind in ('asset','person','organization') or bool(identity) and (self.kind!='trust' or relationships)
        self.role_items=app.registry.relationships(target_id=self.identity['id']) if self.manage_roles and identity else []
        self.role_index=None
        if self.manage_roles:
            box=ttk.LabelFrame(self.relationship_manager.trusts if self.kind=='asset' else self.body,text='Trust Associations' if self.kind=='asset' else 'Relationships' if self.kind!='trust' else 'Roles held by this trust as an entity',padding=8); box.pack(fill='x',pady=8)
            self.roles_box=box
            self.role_tree=table(box,{'trust':('Trust',180),'label':('Association' if self.kind=='asset' else 'Role',130),'start':('Start',95),'end':('End',95)})
            self.role_tree.configure(height=3); self.role_tree.bind('<<TreeviewSelect>>',self.choose_role)
            controls=ttk.Frame(box); controls.pack(fill='x')
            ttk.Button(controls,text='Add Association' if self.kind=='asset' else 'Add Role',command=self.add_role).pack(side='left')
            ttk.Button(controls,text='End Association' if self.kind=='asset' else 'End Role',command=self.end_role).pack(side='left',padx=8)
            if self.kind=='asset':
                ttk.Button(controls,text='Edit Association',command=lambda:self.trust_control.focus_set()).pack(side='left')
                ttk.Button(controls,text='Remove Unsaved',command=self.remove_unsaved_role).pack(side='left')
            if self.kind!='asset':ttk.Button(controls,text='Related Schedules',command=lambda:RelatedSchedules(self.app,'relationship',self.role_items[self.role_index]['id'],owner=self) if self.role_index is not None and self.role_items[self.role_index].get('id') else None).pack(side='left')
            grid=ttk.Frame(box); grid.pack(fill='x',pady=6); grid.columnconfigure(1,weight=1); grid.columnconfigure(3,weight=1)
            self.role_trust=tk.StringVar(); self.role_label=tk.StringVar(); self.role_start=tk.StringVar(); self.role_end=tk.StringVar(); self.role_notes=tk.StringVar()
            self.trust_choices=app.trust_captions()
            for row,(left,var,right,other) in enumerate((('Trust',self.role_trust,'Association' if self.kind=='asset' else 'Role',self.role_label),('Relationship Start Date' if self.kind=='asset' else 'Start date',self.role_start,'End date',self.role_end))):
                ttk.Label(grid,text=left).grid(row=row,column=0,sticky='w',padx=4,pady=4)
                if row==0:
                    self.trust_control=ttk.Combobox(grid,textvariable=var,values=list(self.trust_choices),state='readonly'); self.trust_control.grid(row=row,column=1,sticky='ew')
                    ttk.Label(grid,text=right).grid(row=row,column=2,padx=5)
                    ttk.Combobox(grid,textvariable=other,values=tuple((ASSOCIATIONS if self.kind=='asset' else ROLE_LABELS).values())).grid(row=row,column=3,sticky='ew')
                else:
                    ttk.Entry(grid,textvariable=var).grid(row=row,column=1,sticky='ew'); ttk.Label(grid,text=right).grid(row=row,column=2,padx=5); ttk.Entry(grid,textvariable=other).grid(row=row,column=3,sticky='ew')
            if self.kind=='asset':
                self.role_acquisition=tk.StringVar()
                ttk.Label(grid,text='Acquisition Date (optional, YYYY-MM-DD)').grid(row=2,column=0,sticky='w',padx=4,pady=4)
                self.acquisition_entry=ttk.Entry(grid,textvariable=self.role_acquisition);self.acquisition_entry.grid(row=2,column=1,sticky='ew')
                self.acquisition_hint=OrganizationHint(self.acquisition_entry,HINTS['acquisition'])
            notes_row=3 if self.kind=='asset' else 2
            ttk.Label(grid,text='Notes').grid(row=notes_row,column=0,sticky='w',padx=4)
            ttk.Entry(grid,textvariable=self.role_notes).grid(row=notes_row,column=1,columnspan=3,sticky='ew')
            if self.kind!='asset':
                self.role_continuity = {key:tk.StringVar() for key in
                                        ('continuity_state','succession_priority','activation_condition','supporting_reference')}
                for index,(key,label) in enumerate(zip(self.role_continuity,
                        ('Designation / suspension','Succession priority','Activation condition','Supporting record reference'))):
                    row=notes_row+1+index
                    ttk.Label(grid,text=label).grid(row=row,column=0,sticky='w',padx=4)
                    variable=self.role_continuity[key]
                    widget=(ttk.Combobox(grid,textvariable=variable,values=('',*CONTINUITY_STATES),state='readonly')
                            if key=='continuity_state' else ttk.Entry(grid,textvariable=variable))
                    widget.grid(row=row,column=1,columnspan=3,sticky='ew')
            date_help=ttk.Label(box,text='Effective dates (i)',takefocus=True)
            date_help.pack(anchor='w'); self.date_hint=OrganizationHint(date_help,DATE_HELP)
            self.render_roles()
            if self.role_items:
                index=next((i for i,r in enumerate(self.role_items) if r.get('id')==select_relationship),0)
                self.role_tree.selection_set(str(index)); self.load_role(index)
        if self.kind in ('person','organization'):
            self.roles_box.pack_configure(before=self.contacts_box)
            self.notes_area.pack_forget();self.notes_area.pack(fill='x')
            self.role_tree.bind('<Double-1>',lambda e:self.open_role_trust())
            self.role_tree.bind('<Return>',lambda e:self.open_role_trust())
        self.widgets['name'].focus_set()

    def open_role_trust(self):
        if self.role_index is not None and self.role_items[self.role_index].get('trust_id'):
            from .relationships_ui import open_target
            return open_target(self.app,('identity',self.role_items[self.role_index]['trust_id']))

    def related_exhibits(self):
        if not self.identity:
            from .relationships_ui import choose_staged_exhibit
            return choose_staged_exhibit(self)
        from .exhibits_ui import LinkedExhibits
        existing=getattr(self,'exhibits_dialog',None)
        if existing and existing.winfo_exists():
            existing.lift();return existing
        self.exhibits_dialog=LinkedExhibits(self.app,None,'identity',self.identity['id'],owner=self)
        return self.exhibits_dialog

    def flush_tax(self):
        if self.tax_items: self.tax_items[self.tax_index].update(self.tax.values())
    def load_tax(self):
        row=self.tax_items[self.tax_index]
        self.tax.kind.set(row.get('identifier_type','SSN' if self.kind=='person' else 'EIN'))
        self.tax.number.set(row.get('identifier_value','')); self.tax.show.set(False); self.tax.toggle()
    def choose_tax(self,event=None):
        next_index=self.primary_choice.current(); self.flush_tax(); self.tax_index=next_index; self.load_tax()
    def flush_role(self):
        if self.role_index is None: return
        row=self.role_items[self.role_index]
        mapping=ASSOCIATIONS if self.kind=='asset' else ROLE_LABELS
        label=row.get('label','')
        if self.role_label.get()!=display(label,mapping):label=stored(self.role_label.get(),mapping)
        row.update(trust_id=self.trust_choices.get(self.role_trust.get()),label=label,start_date=self.role_start.get(),end_date=self.role_end.get(),notes=self.role_notes.get())
        if self.kind=='asset':row['acquisition_date']=self.role_acquisition.get()
        else:row.update({key:var.get() for key,var in self.role_continuity.items()})
    def render_roles(self):
        self.role_tree.delete(*self.role_tree.get_children())
        for i,row in enumerate(self.role_items):
            trust=self.app.registry.get(row['trust_id']) if row.get('trust_id') else None
            label=display(row.get('label',''),ASSOCIATIONS if self.kind=='asset' else ROLE_LABELS)
            if row.get('continuity_state'):label+=' ('+row['continuity_state']+')'
            self.role_tree.insert('','end',iid=str(i),values=(trust['name'] if trust else 'Choose trust',label,row.get('start_date','') or 'Unrecorded',row.get('end_date','')))
    def load_role(self,index):
        self.role_index=index; row=self.role_items[index]
        self.role_trust.set(next((caption for caption,key in self.trust_choices.items() if key==row.get('trust_id')),''))
        self.role_label.set(display(row.get('label',''),ASSOCIATIONS if self.kind=='asset' else ROLE_LABELS))
        self.role_start.set(row.get('start_date','')); self.role_end.set(row.get('end_date','')); self.role_notes.set(row.get('notes',''))
        if self.kind=='asset':self.role_acquisition.set(row.get('acquisition_date',''))
        else:
            for key,var in self.role_continuity.items():var.set(row.get(key,''))
        self.trust_control.configure(state='disabled' if row.get('id') else 'readonly')
    def choose_role(self,event=None):
        selection=self.role_tree.selection()
        if selection and int(selection[0])!=self.role_index:
            self.flush_role(); index=int(selection[0]); self.load_role(index)
    def add_role(self):
        if self.kind=='asset':
            return AssociationEntry(self)
        self.flush_role()
        self.role_items.append(dict(trust_id=None if self.kind=='trust' and self.identity.get('id')==self.app.selected_trust else self.app.selected_trust,label='unspecified' if self.kind=='asset' else 'trustee',start_date='',end_date='',notes=''))
        self.render_roles(); index=len(self.role_items)-1; self.role_tree.selection_set(str(index)); self.load_role(index)
    def end_role(self):
        if self.role_index is not None:
            from tkinter import simpledialog
            end=simpledialog.askstring('End Association' if self.kind=='asset' else 'End Role','End date (YYYY-MM-DD):',initialvalue=self.role_end.get(),parent=self.relationship_manager if self.kind=='asset' else self)
            if end is None:return
            try:date.fromisoformat(end)
            except ValueError:self.status.set('Enter an explicit YYYY-MM-DD end date.');return
            self.role_end.set(end); self.flush_role(); self.render_roles(); self.role_tree.selection_set(str(self.role_index))
    def remove_unsaved_role(self):
        if self.role_index is None:return
        if self.role_items[self.role_index].get('id'):self.status.set('End a saved association to preserve its history.');return
        del self.role_items[self.role_index];self.role_index=None;self.render_roles()

    def save(self):
        if self.kind!='asset': self.flush_tax()
        if self.manage_roles: self.flush_role()
        key=self.commit(lambda:self.app.registry.save_profile(self.kind,self.values(),self.identity.get('id'),self.role_items,self.tax_items,self.tax_items[self.tax_index].get('id') if self.tax_items else None,related_minutes=self.direct_links if self.kind=='asset' and set(self.direct_links)!=set(self.direct_links_base) else None,related_base=self.direct_links_base,disambiguation=getattr(self,'disambiguation',''),staged_exhibits=self.pending_exhibits),
                        lambda key:self.app.profile_saved(key,self.kind,not bool(self.identity)))
        if key and getattr(self,'created_callback',None):self.created_callback(key)
        return key

    def offer_existing(self,record,attempted=None):
        if not self.app.registry.get(record['id']):
            self.status.set('Two pending relationship rows overlap. Select the rows and correct their roles or dates before saving.'); return
        self.conflicting=attempted
        if not hasattr(self,'existing_button'):
            self.existing_button=ttk.Button(self.body,text='Edit existing relationship',command=self.edit_existing)
            self.existing_button.pack(anchor='w',pady=6)
        self.existing_record=record
    def edit_existing(self):
        record=self.existing_record
        index=next((i for i,row in enumerate(self.role_items) if row.get('id')==record['id']),None)
        if index is None: return
        # This explicit choice discards only the conflicting local relationship edit.
        attempted=self.conflicting or {}
        conflict=next((i for i,row in enumerate(self.role_items) if row.get('id')==attempted.get('id') and
                       row.get('trust_id')==attempted.get('trust_id') and row.get('label')==attempted.get('label')),None)
        if conflict is not None:
            if attempted.get('id'): self.role_items[conflict]=self.app.registry.get(attempted['id'])
            else: del self.role_items[conflict]
        index=next(i for i,row in enumerate(self.role_items) if row.get('id')==record['id'])
        self.role_index=None; self.render_roles(); self.role_tree.selection_set(str(index)); self.load_role(index)
        self.existing_button.destroy(); del self.existing_button; self.status.set('Editing the existing relationship. No duplicate was created.')


class AddForm(Form):
    def __init__(self,app,assets=False):
        super().__init__(app,'Add Asset' if assets else 'Add Entity'); self.assets=assets; self.trust_id=app.selected_trust
        ttk.Label(self.body,text=app.registry.get(self.trust_id)['name'],font=('Segoe UI',12,'bold')).pack(anchor='w')
        self.mode=tk.StringVar(value='new'); modes=ttk.Frame(self.body); modes.pack(fill='x',pady=8)
        for value,caption in (('new','New asset' if assets else 'New'),('existing','Use Existing')):
            ttk.Radiobutton(modes,text=caption,variable=self.mode,value=value,command=self.switch_mode).pack(side='left',padx=4)
        self.new_area=ttk.Frame(self.body); self.new_area.pack(fill='x')
        if not assets:
            ttk.Label(self.new_area,text='Type').pack(anchor='w',pady=(8,3))
            type_row=ttk.Frame(self.new_area); type_row.pack(fill='x')
            self.vars['kind']=tk.StringVar(value='Person')
            self.widgets['kind']=ttk.Combobox(type_row,textvariable=self.vars['kind'],values=('Person','Organization'),state='readonly')
            self.widgets['kind'].pack(side='left',fill='x',expand=True)
            self.organization_help=ttk.Label(type_row,text='?',takefocus=True,padding=(8,0))
            self.organization_hint=OrganizationHint(self.organization_help)
            def type_changed(*args):
                self.organization_hint.hide()
                if self.vars['kind'].get()=='Organization': self.organization_help.pack(side='right')
                else: self.organization_help.pack_forget()
            self.vars['kind'].trace_add('write',type_changed)
        self.field('name','Name',parent=self.new_area)
        if assets: self.field('category','Category','other',choices=CATEGORIES,readonly=True,parent=self.new_area)
        self.entity_information=ttk.Frame(self.body) if not assets else None
        if not assets:self.tax=TaxFields(self.entity_information)
        self.field('description' if assets else 'notes','Description (optional)' if assets else 'Notes (optional)',text=True,parent=self.new_area if assets else self.entity_information)
        self.existing_area=ttk.Frame(self.body); self.search=tk.StringVar()
        self.type_filter=tk.StringVar(value='All'); self.role_filter=tk.StringVar(value='All')
        ttk.Label(self.existing_area,text='Find an existing asset' if assets else 'Find a person, organization or trust').pack(anchor='w')
        ttk.Entry(self.existing_area,textvariable=self.search).pack(fill='x')
        if not assets:
            filters=ttk.Frame(self.existing_area); filters.pack(fill='x')
            ttk.Label(filters,text='Type').pack(side='left')
            ttk.Combobox(filters,textvariable=self.type_filter,values=('All','Person','Organization','Trust'),state='readonly',width=14).pack(side='left',padx=4)
            ttk.Label(filters,text='Role already held').pack(side='left')
            ttk.Combobox(filters,textvariable=self.role_filter,values=app.role_choices(),state='readonly',width=20).pack(side='left',padx=4)
        columns={'name':('Name',180),'trusts':('Trust Associated',180),'relationships':('Ownership Relationship',260),'category':('Category',110),'details':('Description',200)} if assets else {'name':('Name',170),'kind':('Type',85),'here':('Current roles here',140),'elsewhere':('Current roles elsewhere',210)}
        self.picker=table(self.existing_area,columns); self.picker.configure(height=4)
        self.asset_sort=None;self.asset_descending=False
        if assets:self.picker.heading('category',command=self.sort_assets)
        self.search.trace_add('write',lambda *args:self.populate())
        self.type_filter.trace_add('write',lambda *args:self.populate()); self.role_filter.trace_add('write',lambda *args:self.populate()); self.populate()
        self.connection=ttk.Frame(self.body); self.connection.pack(fill='x')
        self.field('label','Association' if assets else 'Role','Unspecified' if assets else 'Trustee',choices=tuple((ASSOCIATIONS if assets else ROLE_LABELS).values()),parent=self.connection)
        self.field('start_date','Start Date (YYYY-MM-DD)',parent=self.connection)
        if not assets:
            self.field('continuity_state','Designation / suspension',choices=('',*CONTINUITY_STATES),readonly=True,parent=self.connection)
        date_help=ttk.Label(self.connection,text='Effective relationship dates (i)',takefocus=True); date_help.pack(anchor='w')
        self.date_hint=OrganizationHint(date_help,DATE_HELP)
        if self.entity_information is not None:self.entity_information.pack(fill='x')
    def populate(self):
        selected=self.picker.selection();focused=self.picker.focus()
        self.picker.delete(*self.picker.get_children())
        self.candidates={r['id']:r for r in self.app.registry.candidates(self.assets,self.search.get(),self.type_filter.get(),stored(self.role_filter.get(),ROLE_LABELS))}
        rows=list(self.candidates.values())
        if self.assets and self.asset_sort:
            rows.sort(key=lambda r:(r.get('category','').casefold(),r['name'].casefold(),r['id']),reverse=self.asset_descending)
        for row in rows:
            key=row['id']
            if self.assets:
                grouped={};today=date.today().isoformat()
                for relation in self.app.registry.relationships(target_id=key,rel_type='asset_relationship',include_inactive=False):
                    start=relation.get('start_date') or relation.get('effective_date') or ''
                    if start>today or (relation['end_date'] and relation['end_date']<today):continue
                    trust=self.app.registry.get(relation['trust_id'])
                    labels=grouped.setdefault(trust['id'],[trust['name'],[]])[1]
                    label=display(relation['label'],{**ASSOCIATIONS,'unknown':'Unknown'})
                    if label not in labels:labels.append(label)
                groups=sorted(grouped.values(),key=lambda g:g[0].casefold())
                self.picker.insert('','end',iid=key,values=(row['name'],'; '.join(g[0] for g in groups),'; '.join(g[0]+': '+', '.join(g[1]) for g in groups),row.get('category',''),row.get('description','')))
                continue
            roles=[r for r in self.app.registry.relationships(target_id=key,rel_type='role') if r['active'] and not r['end_date']]
            here=', '.join(display(r['label'],ROLE_LABELS) for r in roles if r['trust_id']==self.trust_id)
            elsewhere='; '.join(display(r['label'],ROLE_LABELS)+' — '+self.app.registry.get(r['trust_id'])['name'] for r in roles if r['trust_id']!=self.trust_id)
            self.picker.insert('','end',iid=key,values=(row['name'],row['kind'].title(),here,elsewhere))
        self.picker.selection_set([key for key in selected if self.picker.exists(key)])
        if focused and self.picker.exists(focused):self.picker.focus(focused);self.picker.see(focused)
    def sort_assets(self):
        self.asset_descending=not self.asset_descending if self.asset_sort else False
        self.asset_sort='category';self.populate()
    def switch_mode(self):
        self.new_area.pack_forget(); self.existing_area.pack_forget()
        (self.existing_area if self.mode.get()=='existing' else self.new_area).pack(fill='x',before=self.connection)
        if self.entity_information is not None:
            self.entity_information.pack_forget()
            if self.mode.get()=='new':self.entity_information.pack(fill='x',after=self.connection)
        self.fit()
    def save(self):
        data=self.values(); target=None
        if self.mode.get()=='existing':
            if not self.picker.selection(): self.status.set('Choose an existing record.'); return
            target=self.candidates[self.picker.selection()[0]]; values={}; kind=target['kind']; tax=None
        else:
            kind='asset' if self.assets else data['kind'].lower()
            values={key:data[key] for key in (('name','category','description') if self.assets else ('name','notes'))}
            tax=None if self.assets else self.tax.values()
        association=dict(label=stored(data['label'],ASSOCIATIONS if self.assets else ROLE_LABELS),start_date=data['start_date'])
        if not self.assets:association['continuity_state']=data['continuity_state']
        return self.commit(lambda:self.app.registry.save_entry(self.trust_id,kind,values,association,target_id=target['id'] if target else None,tax_values=tax,disambiguation=getattr(self,'disambiguation','')),lambda result:self.app.refresh_selected(result[0]))

    def offer_existing(self,record,attempted=None):
        self.existing_record=record
        if not hasattr(self,'existing_button'):
            self.existing_button=ttk.Button(self.body,text='Edit existing relationship',command=self.edit_existing)
            self.existing_button.pack(anchor='w',pady=6); self.fit()
    def edit_existing(self):
        row=self.existing_record; identity=self.app.registry.get(row['target_id'])
        self.destroy()
        return RecordEditor(self.app,identity,relationships=True,select_relationship=row['id'])


class DeleteTrustForm(Form):
    def __init__(self,app,record_id=None,owner=None):
        self.trust_id=record_id or app.selected_trust;self.record_owner=owner
        kind=app.registry.get(self.trust_id)['kind'].title()
        super().__init__(app,'Delete '+kind,owner=owner)
        self.save_button.configure(text='Delete '+kind); self.summary=tk.StringVar()
        ttk.Label(self.body,textvariable=self.summary,wraplength=560).pack(anchor='w')
        self.list=table(self.body,{'name':('Affected relationship / record',520)}); self.list.configure(height=6)
        self.field('reason','Explanation (optional)',text=True)
        self.review()
    def review(self):
        self.report=self.app.registry.deletion_report(self.trust_id)
        self.summary.set('Delete '+self.report['record']['name']+'?\nIts listed relationships and owned tax references will be removed. Other identities and records remain.')
        self.list.delete(*self.list.get_children())
        for i,item in enumerate(self.report['associations']):
            text=('Tax identifier — '+item['record']['identifier_type']) if item['record_type']=='tax_identifier' else item['summary']
            self.list.insert('','end',iid=str(i),values=(text,))
        if self.report['dependencies']:
            names=', '.join(message.split(':')[0] for message in self.report['dependencies'])
            self.status.set('Other saved records still rely on this record: '+names+'. Keep the record until those references are corrected.')
            self.save_button.configure(state='disabled')
    def save(self):
        try:
            self.app.registry.delete_record(self.trust_id,self.values()['reason'],True,
                [r['id'] for r in self.report['associations']],self.report['review_token'])
        except (DeletionBlocked,DeletionReviewChanged):
            self.review(); self.status.set('Connections changed or another record relies on this trust. Review the updated list.'); return
        except (ValueError,sqlite3.Error,OSError) as exc: self.status.set(public_error(exc)); return
        owner=self.record_owner;self.destroy()
        if owner is not None and owner.winfo_exists():owner.destroy()
        if self.app.selected_trust==self.trust_id:self.app.selected_trust=None
        self.app.refresh()


class RegistryApp(tk.Tk):
    def __init__(self,registry):
        super().__init__(); self.registry=registry; self.selected_trust=None; self.global_registry_view=None
        from .session_recovery import Session
        self.session=getattr(registry,'session',None) or Session(registry.path).start(registry)
        self.protocol('WM_DELETE_WINDOW',self.request_close)
        self.bind_all('<Control-s>',self.manual_save,add='+')
        self.bind_all('<Control-S>',self.manual_save,add='+')
        from .runtime_paths import VERSION
        self.title('TrustLedger '+VERSION+' · Beta')
        self.geometry(f'{min(1440,self.winfo_screenwidth()-60)}x{min(860,self.winfo_screenheight()-100)}')
        self.minsize(min(800,self.winfo_screenwidth()-60),min(460,self.winfo_screenheight()-100))
        ttk.Style(self).configure('Treeview',rowheight=30)
        from .workspace import Workspace,WrapToolbar
        self.workspace=Workspace(self);sidebar=self.workspace.sidebar;main=self.workspace.main
        ttk.Label(sidebar,text='Trusts',font=('Segoe UI',13,'bold')).pack(anchor='w')
        self.trust_list=table(sidebar,{'name':('Trust',220)},view_key='Trusts')
        self.trust_list.configure(height=2)  # Expand into spare space; reserve navigation on smaller windows.
        self.trust_list.bind('<<TreeviewSelect>>',self.choose_trust)
        buttons=ttk.Frame(sidebar); buttons.pack(fill='x')
        ttk.Button(buttons,text='New',command=lambda:RecordEditor(self)).pack(side='left')
        self.edit_trust_button=ttk.Button(buttons,text='Edit',command=self.edit_trust); self.edit_trust_button.pack(side='left',padx=4)
        self.delete_trust_button=ttk.Button(buttons,text='Delete',command=self.delete_trust); self.delete_trust_button.pack(side='left')
        ttk.Button(sidebar,text='Global Registry',command=self.open_global_registry).pack(fill='x',pady=(8,0))
        from .storage_ui import StorageWindow
        from .my_documents import MyDocuments
        ttk.Button(sidebar,text='My Documents',command=lambda:MyDocuments(self)).pack(fill='x',pady=(6,0))
        self.save_button=ttk.Button(sidebar,text='Save',command=self.manual_save)
        self.save_button.pack(fill='x',pady=(6,0))
        self.save_status=tk.StringVar(value='Recovered working session' if self.session.recovered else '')
        self.save_status_label=ttk.Label(sidebar,textvariable=self.save_status,wraplength=220)
        self.save_status_label.pack(fill='x')
        self.save_hint=OrganizationHint(self.save_status_label,'Save establishes the rollback point for the entire dataset.')
        ttk.Button(sidebar,text='Backup & Transfer',command=lambda:StorageWindow(self)).pack(fill='x',pady=(6,0))
        from .help_ui import open_help
        self.help_button=ttk.Button(sidebar,text='Help & Reference',command=lambda:open_help(self))
        self.help_button.pack(fill='x',pady=(6,0))
        self.bind_all('<F1>',lambda event:open_help(self),add='+')
        from .donations_ui import open_about
        self.about_button=ttk.Button(sidebar,text='About & Support',command=lambda:open_about(self))
        self.about_button.pack(fill='x',pady=(6,0))
        ttk.Button(sidebar,text='Activity History',command=self.open_activity_history).pack(fill='x',pady=(6,0))
        from .storage_ui import open_folder
        def open_active_folder():
            try:open_folder(self.registry.path.parent)
            except OSError as exc:messagebox.showerror('Open Data Folder',str(exc),parent=self)
        ttk.Button(sidebar,text='Open Data Folder',command=open_active_folder).pack(fill='x',pady=(6,0))
        title_row=ttk.Frame(main);title_row.pack(fill='x')
        self.heading=tk.StringVar();self.heading_label=ttk.Label(title_row,textvariable=self.heading,font=('Segoe UI',14,'bold'));self.heading_label.pack(side='left',fill='x',expand=True)
        continuity_button=ttk.Button(title_row,text='Continuity Summary',command=self.open_continuity)
        continuity_button.pack(side='right')
        self.preview_control=ttk.Checkbutton(title_row,text='Preview',command=self.workspace.toggle)
        title_row.bind('<Configure>',lambda e:self.heading_label.configure(wraplength=max(120,e.width-100-continuity_button.winfo_reqwidth())))
        self.setup_text=tk.StringVar()
        setup_roles=WrapToolbar(main);self.setup_header=setup_roles;setup_roles.pack(fill='x')
        self.setup_status_label=ttk.Label(setup_roles,takefocus=True);self.setup_status_label.pack(side='left')
        self.setup_role_labels={}
        for name in ('Grantor / Settlor','Trustee','Beneficiary'):
            label=ttk.Label(setup_roles,wraplength=220); label.pack(side='left',anchor='n',padx=(0,8)); self.setup_role_labels[name]=label
        self.setup_hint=OrganizationHint(self.setup_status_label,"These are foundational trust relationships. Review missing roles and the trust's governing instrument. This is an administrative completeness indicator, not a legal validity determination.")
        self.show_ended=tk.BooleanVar()
        self.archived_control=ttk.Checkbutton(setup_roles,text='Show Ended Relationships',variable=self.show_ended,command=self.refresh); self.archived_control.pack(side='right')
        style=ttk.Style(self)
        style.configure('Registry.TNotebook.Tab',font=('Segoe UI',11,'bold'),padding=(14,5))
        style.map('Registry.TNotebook.Tab',foreground=[('selected','#174c85')])
        self.notebook=ttk.Notebook(main,style='Registry.TNotebook'); self.notebook.pack(fill='both',expand=True)
        self.trees={}; self.rows={False:{},True:{}}; self.buttons={}; self.summaries={}
        self.asset_advisory=tk.StringVar()
        self.searches={}; self.type_filters={}; self.role_filters={}; self.role_controls={}; self.sorts={False:(None,False),True:(None,False)}
        for assets,title in ((False,'Entities'),(True,'Assets')):
            page=ttk.Frame(self.notebook,padding=8); self.notebook.add(page,text=title)
            ttk.Label(page,text=title,font=('Segoe UI',14,'bold')).pack(anchor='w',pady=(0,6))
            bar=ttk.Frame(page); bar.pack(fill='x')
            add=ttk.Button(bar,text='Add Asset' if assets else 'Add Entity',command=lambda a=assets:self.add_entry(a)); add.pack(side='left')
            edit=ttk.Button(bar,text='Edit Asset' if assets else 'Edit Record',command=lambda a=assets:self.edit_entry(a)); edit.pack(side='left',padx=8)
            self.buttons[assets]=[add,edit]
            filters=ttk.Frame(page); filters.pack(fill='x',pady=(8,0))
            self.searches[assets]=tk.StringVar(); self.type_filters[assets]=tk.StringVar(value='All'); self.role_filters[assets]=tk.StringVar(value='All')
            ttk.Label(filters,text='Search').pack(side='left')
            ttk.Entry(filters,textvariable=self.searches[assets],width=20).pack(side='left',fill='x',expand=True,padx=5)
            if not assets:
                ttk.Label(filters,text='Type').pack(side='left')
                ttk.Combobox(filters,textvariable=self.type_filters[assets],values=('All','Person','Organization','Trust'),state='readonly',width=13).pack(side='left',padx=4)
                ttk.Label(filters,text='Role').pack(side='left')
                role_control=ttk.Combobox(filters,textvariable=self.role_filters[assets],values=self.role_choices(),state='readonly',width=18); role_control.pack(side='left',padx=4)
                self.role_controls[assets]=role_control
            for variable in (self.searches[assets],self.type_filters[assets],self.role_filters[assets]):
                variable.trace_add('write',lambda *args:self.refresh_records())
            summary=tk.StringVar(); self.summaries[assets]=summary; ttk.Label(page,textvariable=summary).pack(anchor='w',pady=(8,0))
            from .entity_contacts import FIELDS
            columns={'name':('Name',250),'kind':('Category' if assets else 'Type',100),'roles':('Associations' if assets else 'Roles',300),'dates':('Relationship dates',250)}
            from .registry_columns import columns as reference_columns,configure
            columns.update({'date_added':('Date Added',170),**reference_columns('related_exhibits','related_minutes','related_schedules')})
            if assets:columns.update({'description':('Description',240),'trusts':('Trust Associated',180),'acquisition_dates':('Acquisition dates (entered)',170)})
            else:columns.update({k:(caption,180) for k,caption in FIELDS.items()})
            tree=table(page,columns,view_key='Assets' if assets else 'Entities'); self.trees[assets]=tree
            configure(tree,'identity',lambda:self.selected_trust)
            for tag,color in STATUS_COLORS.items(): tree.tag_configure(tag,foreground=color)
            for column in ('name','kind','roles'): tree.heading(column,command=lambda a=assets,c=column:self.sort_records(a,c))
            tree.bind('<<TreeviewSelect>>',lambda e,a=assets:self.update_buttons(a)); tree.bind('<Double-1>',lambda e,a=assets:self.edit_entry(a))
        self.completeness_reasons={}
        for assets,tree in self.trees.items():
            reason=tk.StringVar();self.completeness_reasons[assets]=reason
            ttk.Label(tree.master.master,textvariable=reason,wraplength=850,foreground=STATUS_COLORS['missing']).pack(fill='x',anchor='w')
        self.asset_warning_label=ttk.Label(self.trees[True].master.master,textvariable=self.asset_advisory,foreground='#996300',wraplength=650)
        self.asset_warning_label.pack(before=self.trees[True].master,anchor='w',fill='x')
        self.documents=ttk.Frame(self.notebook,padding=4); self.notebook.add(self.documents,text='Documents'); self.notebook.insert(0,self.documents)
        style.configure('Documents.TNotebook.Tab',font=('Segoe UI',10,'bold'),padding=(10,4))
        style.map('Documents.TNotebook.Tab',foreground=[('selected','#174c85')])
        self.document_tabs=ttk.Notebook(self.documents,style='Documents.TNotebook'); self.document_tabs.pack(fill='both',expand=True)
        self.trust_documents=ttk.Frame(self.document_tabs,padding=8); self.minutes_page=ttk.Frame(self.document_tabs,padding=8)
        self.schedules_page=ttk.Frame(self.document_tabs,padding=8); self.exhibits_page=ttk.Frame(self.document_tabs,padding=8)
        for page,caption in ((self.trust_documents,'Trust Documents'),(self.minutes_page,'Minutes'),(self.schedules_page,'Schedules'),(self.exhibits_page,'Exhibits')): self.document_tabs.add(page,text=caption)
        for index,page in enumerate((self.schedules_page,self.minutes_page,self.exhibits_page,self.trust_documents)):self.document_tabs.insert(index,page)
        from .schedules_ui import SchedulesPanel
        self.schedules_panel=SchedulesPanel(self,self.schedules_page,preview_parent=self.workspace.preview_host)
        self.workspace.register('Schedules',self.schedules_panel.document_preview)
        self.document_kind=tk.StringVar(value='Certificate of Trust')
        selector=ttk.Combobox(self.trust_documents,textvariable=self.document_kind,values=('Indenture','Certificate of Trust','Declaration of Trust'),state='readonly'); selector.pack(anchor='w',fill='x',pady=(0,8))
        self.planned_document=ttk.Label(self.trust_documents,text='Coming Soon',foreground='#996300')
        documents=ttk.LabelFrame(self.trust_documents,text='Certificate of Trust',padding=10); documents.pack(fill='x',anchor='n'); self.certificate_controls=documents
        self.document_kind.trace_add('write',lambda *args:self.select_document_kind())
        actions=ttk.Frame(documents); actions.pack(fill='x')
        self.document_buttons=[]
        for caption,action in (('Open / Edit','open'),('Export DOCX','export')):
            button=ttk.Button(actions,text=caption,command=lambda a=action:self.certificate_action(a)); button.pack(side='left',padx=(0,6)); self.document_buttons.append(button)
        self.certificate_path_button=ttk.Button(actions,text='Open File Location',command=self.open_certificate_location)
        self.certificate_path_button.pack(side='left')
        self.full_ein=tk.BooleanVar(value=False)
        ttk.Checkbutton(documents,text='Include Full EIN (export only)',variable=self.full_ein).pack(anchor='w',pady=(10,0))
        self.document_help=ttk.Label(documents,text='Document safety (i)',takefocus=True); self.document_help.pack(anchor='w',pady=8)
        self.document_safety_hint=OrganizationHint(self.document_help,'TrustLedger opens the working DOCX with your system default editor. Use Open File Location to find the persistent working file. Opening through TrustLedger refreshes linked fields. Keep executed documents separately.')
        self.document_status=tk.StringVar(value='Registry references update automatically when opened or exported.')
        self.document_status_label=ttk.Label(documents,textvariable=self.document_status,wraplength=600); self.document_status_label.pack(anchor='w',pady=(4,0))
        def wrap_document_help(event):
            for label in (self.document_help,self.document_status_label): label.configure(wraplength=max(180,event.width-30))
        documents.bind('<Configure>',wrap_document_help)
        from .minutes_ui import MinutesPanel
        self.minutes_panel=MinutesPanel(self,self.minutes_page,preview_parent=self.workspace.preview_host)
        self.workspace.register('Minutes',self.minutes_panel.preview)
        from .exhibits_ui import ExhibitsPanel
        self.exhibits_panel=ExhibitsPanel(self,self.exhibits_page,preview_parent=self.workspace.preview_host)
        self.workspace.register('Exhibits',self.exhibits_panel.preview)
        self.notebook.bind('<<NotebookTabChanged>>',self.workspace_tab_changed,add='+')
        self.document_tabs.bind('<<NotebookTabChanged>>',self.workspace_tab_changed,add='+')
        from .editing import install_text_editing,accept_windows_files
        install_text_editing(self)
        def dropped(paths):
            self.notebook.select(self.documents);self.document_tabs.select(self.exhibits_page)
            self.exhibits_panel.import_files(paths)
        def enable_drop(event):
            if event.widget is not self:return
            try:accept_windows_files(self,dropped)
            except OSError as exc:self.exhibits_panel.status.set('File drop unavailable; use Add Exhibit. '+str(exc))
        self.bind('<Map>',enable_drop,add='+')
        ttk.Label(main,text='v'+VERSION+' · Beta',font=('Segoe UI',9),anchor='e',padding=(0,3)).pack(side='bottom',fill='x',before=self.notebook)
        self.refresh()
        self.workspace_tab_changed()
        self.after_idle(lambda:(self.notebook.select(self.documents),self.document_tabs.select(self.schedules_page)))
        if registry.migration_report: self.minutes_panel.status.set('Resolution numbers are now local to each Minute. Legacy mapping: '+str(registry.migration_report))
        elif registry.migration_report_error: self.minutes_panel.status.set(registry.migration_report_error)
        self.recovery_status_job=self.after(500,self.update_recovery_status)
        from . import editor_recovery
        def journal_event(event):
            if not getattr(self,'restoring_editors',False):self.after_idle(lambda:editor_recovery.journal(self))
        for event in ('<KeyRelease>','<ButtonRelease-1>','<<Paste>>','<<Cut>>'):
            self.bind_all(event,journal_event,add='+')
        self.bind('<FocusIn>',lambda event:self.after_idle(self.session.refresh_files),add='+')
        if self.session.drafts:self.after_idle(lambda:editor_recovery.restore(self))

    def update_recovery_status(self):
        if self.session.last_error:
            self.save_status.set('Recovery needs attention. Save to retry.')
            self.save_hint.text=self.session.last_error
            self.save_status_label.configure(foreground='#982b24')
        self.recovery_status_job=self.after(500,self.update_recovery_status)

    def transfer_busy(self):
        return any(getattr(child,'busy',False) is True for child in self.winfo_children())

    def manual_save(self,event=None):
        if self.transfer_busy():
            self.save_status.set('Wait for Backup & Transfer to finish.');return 'break'
        try:
            from . import editor_recovery
            if not editor_recovery.apply(self):
                self.save_status.set('Review the open editor before Save.');return 'break'
            self.session.save()
            self.save_status_label.configure(foreground='#19733b')
            self.save_status.set('Saved · '+__import__('datetime').datetime.now().strftime('%H:%M:%S'))
        except (OSError,ValueError,sqlite3.Error) as exc:
            self.save_status.set('Save failed · checkpoint retained');messagebox.showerror('Save did not complete',str(exc),parent=self)
        return 'break'

    def session_choice(self):
        result=tk.StringVar(value='cancel');previous=self.grab_current()
        dialog=tk.Toplevel(self);dialog.title('Close TrustLedger');dialog.transient(self);dialog.grab_set()
        ttk.Label(dialog,text='Save changes to your TrustLedger dataset?' if self.session.dirty else 'Close TrustLedger? Your dataset has no unsaved changes.',padding=18).pack()
        bar=ttk.Frame(dialog,padding=12);bar.pack(fill='x')
        def choose(value):result.set(value);dialog.destroy()
        for caption,value in (("Save",'save'),("Don't Save",'discard'),('Cancel','cancel')):
            ttk.Button(bar,text=caption,command=lambda v=value:choose(v)).pack(side='left',padx=5)
        dialog.protocol('WM_DELETE_WINDOW',lambda:choose('cancel'));self.wait_window(dialog)
        if previous is not None and previous.winfo_exists():previous.grab_set()
        return result.get()

    def resolve_session(self,confirm_clean=False):
        if self.transfer_busy():
            self.save_status.set('Wait for Backup & Transfer to finish.');return False
        try:
            from . import editor_recovery
            self.session.checkpoint()
            editor_recovery.journal(self)
            if not self.session.dirty and not confirm_clean:return True
            choice=self.session_choice()
            if choice=='cancel':return False
            if choice=='save':
                if not editor_recovery.apply(self):return False
                self.session.save();return True
            dirty=self.session.dirty
            question='Discard all changes since your last Save?' if dirty else 'Close TrustLedger? No changes need discarding.'
            if not messagebox.askyesno('Are you sure?',question,parent=self):return False
            if dirty:self.session.discard()
            return True
        except (OSError,ValueError,sqlite3.Error) as exc:
            messagebox.showerror('Session remains open',str(exc),parent=self);return False

    def request_close(self):
        if self.session.suspended:self.destroy();return
        if self.resolve_session(confirm_clean=True):self.destroy()

    def destroy(self):
        workspace=getattr(self,'workspace',None)
        if workspace is not None:
            workspace.flush()
            def save_tables(widget):
                if getattr(widget,'view',None) and getattr(widget,'initialized_widths',None):widget.save_preferences()
                for child in widget.winfo_children():save_tables(child)
            save_tables(self)
        session=getattr(self,'session',None)
        if session is not None and not session.closed:
            session.close()
        job=getattr(self,'recovery_status_job',None)
        if job:
            try:self.after_cancel(job)
            except tk.TclError:pass
        super().destroy()

    def workspace_tab_changed(self,event=None):
        if self.notebook.select()!=str(self.documents):self.archived_control.pack(side='right')
        else:self.archived_control.pack_forget()
        selected=None
        if self.notebook.select()==str(self.documents):
            pages={str(self.exhibits_page):'Exhibits',str(self.minutes_page):'Minutes',str(self.schedules_page):'Schedules'}
            selected=pages.get(self.document_tabs.select())
        self.workspace.activate(selected)
        if selected:
            self.preview_control.configure(variable=self.workspace.visible_vars[selected]);self.preview_control.pack(side='right',padx=(6,0))
        else:self.preview_control.pack_forget()

    def open_activity_history(self):
        from .activity_ui import ActivityWindow
        window=getattr(self,'activity_window',None)
        if window is not None and window.winfo_exists():window.reload();window.lift();return window
        self.activity_window=ActivityWindow(self);return self.activity_window

    def select_document_kind(self):
        if self.document_kind.get()=='Certificate of Trust':
            self.planned_document.pack_forget();self.certificate_controls.pack(fill='x',anchor='n')
        else:
            self.certificate_controls.pack_forget();self.planned_document.configure(text=self.document_kind.get()+' — Coming Soon');self.planned_document.pack(anchor='w')
        for button in self.document_buttons: button.configure(state='normal' if self.selected_trust and self.document_kind.get()=='Certificate of Trust' else 'disabled')

    def trust_captions(self):
        result={}
        for row in self.registry.trusts():
            caption=row['name']; number=2
            while caption in result: caption=f"{row['name']} ({number})"; number+=1
            result[caption]=row['id']
        return result
    def open_continuity(self):
        if self.selected_trust:
            from .schedules_ui import ContinuityPreview
            existing=existing_form(self,'ContinuityPreview',lambda w:w.trust_id==self.selected_trust)
            return focus_window(existing) if existing else ContinuityPreview(self,self.selected_trust)

    def role_choices(self):
        return ['All',*sorted(set(ROLE_LABELS.values())|{display(role,ROLE_LABELS) for role in self.registry.role_vocabulary()},key=str.casefold)]
    def sort_records(self,assets,column):
        previous,reverse=self.sorts[assets]; self.sorts[assets]=(column,not reverse if column==previous else False); self.refresh_records()
    def refresh(self):
        records=self.registry.trusts(); valid={r['id'] for r in records}
        if self.selected_trust not in valid: self.selected_trust=records[0]['id'] if records else None
        self.trust_list.delete(*self.trust_list.get_children())
        for row in records: self.trust_list.insert('','end',iid=row['id'],values=(row['name'],))
        if self.selected_trust: self.trust_list.selection_set(self.selected_trust)
        self.refresh_records()
        if self.global_registry_view is not None and self.global_registry_view.winfo_exists(): self.global_registry_view.refresh()
    def open_global_registry(self):
        from .global_registry_ui import GlobalRegistryView
        if self.global_registry_view is None or not self.global_registry_view.winfo_exists(): self.global_registry_view=GlobalRegistryView(self)
        else:
            if self.global_registry_view.state()=='withdrawn':self.global_registry_view.preview_visible.set(False)
            self.global_registry_view.deiconify(); self.global_registry_view.lift(); self.global_registry_view.refresh()
        return self.global_registry_view
    def refresh_records(self):
        trust=self.registry.get(self.selected_trust) if self.selected_trust else None
        if getattr(self,'_document_trust',None)!=self.selected_trust:
            self.full_ein.set(False); self._document_trust=self.selected_trust
            self.document_status_label.configure(foreground='#333333'); self.document_status.set('')
        self.heading.set(trust['name'] if trust else 'Create a trust to begin')
        setup=self.registry.trust_setup(self.selected_trust) if trust else {}
        self.setup_text.set(('Trust Setup: '+('Complete' if all(v=='Recorded' for v in setup.values()) else 'Incomplete')+' (i)\n'+' · '.join(k+' — '+v for k,v in setup.items())) if trust else '')
        state='missing' if any(v=='Missing' or 'unrecorded' in v for v in setup.values()) else 'advisory' if any(v!='Recorded' for v in setup.values()) else 'recorded'
        self.setup_status_label.configure(text=('Trust Setup: '+('Complete' if state=='recorded' else 'Incomplete')+' (i)') if trust else '',foreground=STATUS_COLORS[state])
        for name,label in self.setup_role_labels.items():
            value=setup.get(name,''); role_state='missing' if value=='Missing' or 'unrecorded' in value else 'advisory' if value!='Recorded' else 'recorded'
            label.configure(text=name+' — '+value if trust else '',foreground=STATUS_COLORS[role_state])
        self.setup_header.schedule()
        for button in (self.edit_trust_button,self.delete_trust_button): button.configure(state='normal' if trust else 'disabled')
        self.select_document_kind()
        from .registry_columns import RegistryColumns
        references=RegistryColumns(self.registry,self.selected_trust)
        for assets,tree in self.trees.items():
            selected=tree.selection(); tree.delete(*tree.get_children())
            grouped=self.registry.overview(self.selected_trust,assets,self.searches[assets].get(),self.type_filters[assets].get(),stored(self.role_filters[assets].get(),ROLE_LABELS),self.show_ended.get()) if trust else []
            def values(row):
                labels=[]
                for relation in row['associations']:
                    if relation['end_date']:continue
                    label=display(relation['label'],ASSOCIATIONS if assets else ROLE_LABELS)
                    if relation.get('continuity_state'):label+=' ('+relation['continuity_state']+')'
                    elif not (relation['start_date'] or relation['effective_date']):label+=' (start date unrecorded)'
                    elif relationship_state([relation])=='advisory':label+=' (not currently effective)'
                    labels.append(label)
                dates='; '.join(display(r['label'],ASSOCIATIONS if assets else ROLE_LABELS)+': '+(r['start_date'] or r['effective_date'] or 'unspecified')+' – '+(r['end_date'] or 'ongoing') for r in row['associations'])
                entity=self.registry.get(row['identity']['id'])
                cells=dict(name=entity['name'],kind=entity.get('category','') if assets else entity['kind'].title(),roles=', '.join(dict.fromkeys(labels)) or 'Ended relationships',dates=dates,**references.values('identity',entity['id']))
                if not assets:
                    from .entity_contacts import FIELDS
                    cells.update({k:entity.get(k,'') for k in FIELDS})
                return tuple(cells.get(c,'') for c in tree['columns'])
            column,reverse=self.sorts[assets]
            grouped.sort(key=lambda row:values(row)[{'name':0,'kind':1,'roles':2}.get(column,0)].casefold(),reverse=reverse)
            self.rows[assets]={r['identity']['id']:r for r in grouped}
            for key,row in self.rows[assets].items():
                tree.insert('','end',iid=key,values=values(row),tags=() if assets else (relationship_state(row['associations']),))
            noun=('asset' if assets else 'entity') if len(grouped)==1 else ('assets' if assets else 'entities')
            self.summaries[assets].set(f'{len(grouped)} {noun}' if trust else 'Choose or create a trust first.')
            if selected and tree.exists(selected[0]): tree.selection_set(selected[0])
            self.update_buttons(assets)
        for control in self.role_controls.values(): control.configure(values=self.role_choices())
        self.minutes_panel.refresh()
        self.exhibits_panel.refresh()
        self.schedules_panel.refresh()
    def choose_trust(self,event=None):
        selected=self.trust_list.selection()
        if selected and selected[0]!=self.selected_trust: self.selected_trust=selected[0]; self.full_ein.set(False); self.refresh_records()
    def select_trust(self,key): self.selected_trust=key; self.full_ein.set(False); self.refresh()
    def open_certificate_location(self):
        if not self.selected_trust:return
        notice=''
        try:
            certificate=Certificate(self.registry,self.selected_trust)
            try:
                available=certificate.working_master_available()
            except CertificateError as exc:
                from .runtime_paths import safe_local_path
                if not safe_local_path(certificate.master).is_file():raise
                available=True
                notice=str(exc)
            if not available:
                self.document_status.set('No working Certificate at '+str(certificate.master)+'. Use Open / Edit to generate it.')
                return
            open_file_location(certificate.master)
        except (CertificateError, OSError, ValueError) as exc:
            self.document_status.set(str(exc))
        else:
            self.document_status.set(notice or 'Working Certificate location: '+str(certificate.master.parent))

    def certificate_action(self,action):
        if not self.selected_trust or self.document_kind.get()!='Certificate of Trust': return
        try:
            certificate=Certificate(self.registry,self.selected_trust)
            available=certificate.working_master_available()
            if action=='export':
                directory,filename=certificate.export_dialog_defaults()
                destination=filedialog.asksaveasfilename(parent=self,title='Export Certificate of Trust',initialdir=str(directory),defaultextension='.docx',initialfile=filename,confirmoverwrite=True,filetypes=[('Word document','*.docx')])
                if not destination: return
                # The native Save As dialog confirms intentional ordinary replacement.
                if not available: certificate.create()
                certificate.export(destination,self.full_ein.get(),overwrite=True)
                self.document_status_label.configure(foreground=STATUS_COLORS['recorded']); self.document_status.set('Saved: '+str(destination))
                messagebox.showinfo('Certificate exported','Saved to:\n'+str(destination),parent=self)
            else:
                if not available: certificate.create()
                issues=certificate.refresh()
                self.document_status_label.configure(foreground=STATUS_COLORS['advisory' if issues else 'recorded'])
                self.document_status.set('Some linked fields are blank; review in your document editor.' if issues else 'Opening the existing working master with current registry values.')
                getattr(self,'certificate_opener',open_document)(certificate.master)
        except (CertificateError,DocumentOpenError) as exc:
            self.document_status_label.configure(foreground=STATUS_COLORS['missing']); self.document_status.set(str(exc)); messagebox.showerror('Certificate of Trust',str(exc),parent=self)
        except (OSError,ValueError,sqlite3.Error):
            explanation='The Certificate could not be opened or saved. Close the document editor, check the destination and file permissions, then try again.'
            self.document_status_label.configure(foreground=STATUS_COLORS['missing']); self.document_status.set(explanation); messagebox.showerror('Certificate of Trust',explanation,parent=self)
    def selected(self,assets=False):
        selection=self.trees[assets].selection(); return self.rows[assets].get(selection[0]) if selection else None
    def update_buttons(self,assets):
        row=self.selected(assets)
        from .completeness import explanation
        self.completeness_reasons[assets].set(explanation(self.registry,row['identity']['id'],self.selected_trust) if row else '')
        if assets:
            row=self.selected(True); warnings=self.registry.asset_warnings(row['identity']['id']) if row else []
            self.asset_advisory.set(('Potential Ownership Conflict\n'+'\n'.join(warnings)) if warnings else '')
        self.buttons[assets][0].configure(state='normal' if self.selected_trust else 'disabled')
        self.buttons[assets][1].configure(state='normal' if self.selected(assets) else 'disabled')
    def edit_trust(self):
        if self.selected_trust:
            previous=existing_form(self,'RecordEditor',lambda w:getattr(w,'identity',{}).get('id')==self.selected_trust)
            return focus_window(previous,record_navigation=True) if previous else RecordEditor(self,self.registry.get(self.selected_trust))
    def delete_trust(self):
        if self.selected_trust: return DeleteTrustForm(self)
    def add_entry(self,assets=False):
        if self.selected_trust: return AddForm(self,assets)
    def edit_entry(self,assets=False):
        row=self.selected(assets)
        if row:
            previous=existing_form(self,'RecordEditor',lambda w:getattr(w,'identity',{}).get('id')==row['identity']['id'])
            return focus_window(previous,record_navigation=True) if previous else RecordEditor(self,row['identity'],relationships=True)
    def profile_saved(self,key,kind,created=False):
        if kind=='trust' and created: self.selected_trust=key
        self.refresh_selected(key)
    def refresh_selected(self,key):
        self.refresh()
        for assets,tree in self.trees.items():
            if tree.exists(key): tree.selection_set(key); self.update_buttons(assets)


def main():
    from .launcher import main as launch
    launch()


class AssociationEntry(Form):
    def __init__(self,editor):
        existing=getattr(editor,'association_entry',None)
        if existing and existing.winfo_exists():existing.lift();return
        super().__init__(editor.app,'Add Association',owner=editor.relationship_manager);self.editor=editor;editor.association_entry=self
        self.choices=editor.app.trust_captions()
        self.field('trust','Trust',next((c for c,k in self.choices.items() if k==editor.app.selected_trust),''),choices=tuple(self.choices),readonly=True)
        self.field('label','Association','Unspecified',choices=tuple(ASSOCIATIONS.values()))
        self.field('start_date','Start date (YYYY-MM-DD)');self.field('end_date','End date (optional)');self.field('notes','Notes')
        self.field('acquisition_date','Acquisition Date (optional, YYYY-MM-DD)')
    def save(self):
        v=self.values();row=dict(trust_id=self.choices.get(v['trust']),label=stored(v['label'],ASSOCIATIONS),start_date=v['start_date'],end_date=v['end_date'],notes=v['notes'],acquisition_date=v['acquisition_date'])
        try:
            if not row['trust_id']:raise ValueError('Choose a trust.')
            self.app.registry.validate_relationship_dates(row,new=True,rel_type='asset_relationship')
            if any(all(r.get(k,'')==row[k] for k in ('trust_id','label','start_date','end_date')) for r in self.editor.role_items):raise ValueError('This association is already staged or saved.')
        except ValueError as exc:self.status.set(str(exc));return
        self.editor.flush_role();self.editor.role_items.append(row);self.editor.render_roles();index=len(self.editor.role_items)-1;self.editor.role_tree.selection_set(str(index));self.editor.load_role(index);self.destroy()
