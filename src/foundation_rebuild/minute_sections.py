# SPDX-License-Identifier: MPL-2.0
"""One staged participant picker over the Minute editor's existing records."""
from copy import deepcopy
import tkinter as tk
from tkinter import ttk
from .ui import Form,table,display,ROLE_LABELS
from .minutes import participant_capacities,relationship_title,relationship_text


class Participants(Form):
    def __init__(self,editor,kind='attendee',entity_id=None):
        super().__init__(editor.app,'Minute Participants',owner=editor)
        self.editor=editor;self.trust_id=editor.trust_id;self.kind=kind;self.rows=deepcopy(editor.participants);self.removed=[];self.current_id=None;self.loading=False
        self.entities={r['id']:r for r in self.app.registry.directory() if r['kind'] in ('person','organization','trust')}
        self.order=list(dict.fromkeys(r['entity_id'] for r in self.rows))
        self.field('search','Search Registry')
        self.tree=table(self.body,{'name':('Entity',220),'attendee':('Attendee',75),'signatory':('Signatory',75),'capacity':('Capacity on Date of Action',260)})
        self.tree.configure(height=7);self.tree.bind('<ButtonRelease-1>',self.click,add='+');self.tree.bind('<<TreeviewSelect>>',self.select)
        self.tree.bind('<space>',self.toggle_selected)
        grid=ttk.Frame(self.body);grid.pack(fill='x',pady=6)
        self.attendee=tk.BooleanVar();self.signatory=tk.BooleanVar()
        ttk.Checkbutton(grid,text='Attendee',variable=self.attendee,command=lambda:self.toggle('attendee',self.attendee.get())).pack(side='left')
        ttk.Checkbutton(grid,text='Signatory',variable=self.signatory,command=lambda:self.toggle('signatory',self.signatory.get())).pack(side='left',padx=8)
        self.capacity_vars={};self.description_vars={};self.capacity_controls={};self.representations={'None':None}
        for org in self.app.registry.directory(kind='organization'):
            roles=self.suggest(org['id'])
            if roles:self.representations[org['name']+' ['+org['id'][:8]+']']=(org['id'],org['name'],roles)
        for row in self.rows:
            if row.get('represented_id'):
                for name,value in list(self.representations.items()):
                    if value and value[0]==row['represented_id']:del self.representations[name]
                self.representations[row['represented_name']+' ['+row['represented_id'][:8]+']']=(row['represented_id'],row['represented_name'],row['represented_capacity'])
        for k,title in [('attendee','Attendee'),('signatory','Signatory')]:
            box=ttk.LabelFrame(self.body,text=title+' details',padding=5);box.pack(fill='x')
            var=tk.StringVar();desc=tk.StringVar();self.capacity_vars[k]=var;self.description_vars[k]=desc
            ttk.Label(box,text='Capacity / title').pack(anchor='w');control=ttk.Combobox(box,textvariable=var);control.pack(fill='x');self.capacity_controls[k]=control
            ttk.Label(box,text='Additional description').pack(anchor='w');ttk.Entry(box,textvariable=desc).pack(fill='x')
        self.represented=tk.StringVar(value='None')
        self.representation_capacity=tk.StringVar()
        if len(self.representations)>1:
            self.field('represented','Signing on Behalf of (optional)','None',choices=tuple(self.representations),readonly=True)
            self.represented=self.vars['represented']
            ttk.Label(self.body,text='Represented capacity').pack(anchor='w');ttk.Entry(self.body,textvariable=self.representation_capacity).pack(fill='x')
        self.represented.trace_add('write',lambda *a:self.representation_changed())
        ttk.Button(self.body,text='Refresh Capacities from Registry as of Date of Action',command=self.refresh_capacity).pack(anchor='w',pady=5)
        self.save_button.configure(text='Apply Participants')
        self.vars['search'].trace_add('write',lambda *a:self.show());self.show()
        if entity_id and self.tree.exists(entity_id):self.tree.selection_set(entity_id);self.select()

    def suggest(self,key):
        return ', '.join(display(r,ROLE_LABELS) for r in participant_capacities(self.app.registry,self.editor.trust_id,key,self.editor.vars['action_date'].get()))

    def participant_row(self,key,kind):return next((r for r in self.rows if r['entity_id']==key and r['kind']==kind),None)

    def flush(self):
        if not self.current_id or self.loading:return
        for kind in ('attendee','signatory'):
            row=self.participant_row(self.current_id,kind)
            if row is not None:
                row['capacity']=relationship_text(self.capacity_vars[kind].get(),self.description_vars[kind].get())
                if kind=='signatory':
                    value=self.representations.get(self.represented.get())
                    row.update(represented_id=value[0] if value else None,represented_name=value[1] if value else '',represented_capacity=self.representation_capacity.get() if value else '')

    def show(self):
        self.flush();selected=self.tree.selection();query=self.vars['search'].get().casefold()
        self.tree.delete(*self.tree.get_children())
        from composer_prototype.library import natural as natural_key
        for key,entity in sorted(self.entities.items(),key=lambda item:natural_key(item[1]['name'])):
            roles=self.suggest(key)
            if query not in (entity['name']+' '+roles).casefold():continue
            self.tree.insert('','end',iid=key,values=(entity['name'],'☑' if self.participant_row(key,'attendee') else '☐','☑' if self.participant_row(key,'signatory') else '☐',roles))
        if selected and self.tree.exists(selected[0]):self.tree.selection_set(selected[0])

    def select(self,event=None):
        selected=self.tree.selection()
        if not selected:return
        key=selected[0]
        if key==self.current_id:return
        self.flush();self.current_id=key;self.loading=True
        for kind,var in [('attendee',self.attendee),('signatory',self.signatory)]:
            row=self.participant_row(key,kind);var.set(row is not None);title,_,description=relationship_title(row or {})
            self.capacity_vars[kind].set(title if row is not None else self.suggest(key));self.description_vars[kind].set(description)
            roles=participant_capacities(self.app.registry,self.editor.trust_id,key,self.editor.vars['action_date'].get());self.capacity_controls[kind].configure(values=tuple(dict.fromkeys([self.capacity_vars[kind].get(),*(display(r,ROLE_LABELS) for r in roles)])))
        row=self.participant_row(key,'signatory') or {};self.represented.set(next((name for name,value in self.representations.items() if value and value[0]==row.get('represented_id')),'None'));self.representation_capacity.set(row.get('represented_capacity',''));self.loading=False

    def representation_changed(self):
        if not self.loading:
            value=self.representations.get(self.represented.get());self.representation_capacity.set(value[2] if value else '')

    def toggle(self,kind,value):
        if not self.current_id:return
        self.flush();key=self.current_id;row=self.participant_row(key,kind)
        if value and kind=='signatory' and self.entities[key]['kind']!='person':
            self.signatory.set(False);self.status.set('Select a person as signatory; organizations may be represented.');return
        if value and row is None:
            if key not in self.order:self.order.append(key)
            previous=next((r for r in self.removed if r['entity_id']==key and r['kind']==kind),None)
            self.rows.append(deepcopy(previous) if previous else dict(entity_id=key,kind=kind,name=self.entities[key]['name'],capacity=relationship_text(self.capacity_vars[kind].get(),self.description_vars[kind].get())))
        elif not value and row is not None:
            self.removed=[r for r in self.removed if not(r['entity_id']==key and r['kind']==kind)];self.removed.append(deepcopy(row));self.rows.remove(row)
        self.show();self.attendee.set(self.participant_row(key,'attendee') is not None);self.signatory.set(self.participant_row(key,'signatory') is not None)

    def click(self,event):
        key=self.tree.identify_row(event.y);column=self.tree.identify_column(event.x)
        columns=list(self.tree['displaycolumns']);columns=list(self.tree['columns']) if columns==['#all'] else columns
        field=columns[int(column[1:])-1] if column and column!='#0' else ''
        if key and field in ('attendee','signatory'):
            self.tree.selection_set(key);self.select();self.toggle(field,self.participant_row(key,field) is None)

    def toggle_selected(self,event=None):
        if not self.tree.selection():return 'break'
        self.select();self.toggle(self.kind,self.participant_row(self.current_id,self.kind) is None);return 'break'

    def refresh_capacity(self):
        if self.current_id:
            for kind in self.capacity_vars:self.capacity_vars[kind].set(self.suggest(self.current_id))
            represented=self.representations.get(self.represented.get())
            if represented:self.representation_capacity.set(self.suggest(represented[0]))
            self.flush();self.show()

    def save(self):
        self.flush()
        def apply():self.editor.participants=deepcopy(self.rows);self.editor.refresh_people()
        composer=getattr(self.editor,'composer',None)
        if composer:composer.structured_change(apply)
        else:apply()
        self.destroy()

    def draft(self):
        self.flush();return dict(rows=deepcopy(self.rows),removed=deepcopy(self.removed),order=list(self.order),current_id=self.current_id,capacities={k:v.get() for k,v in self.capacity_vars.items()},descriptions={k:v.get() for k,v in self.description_vars.items()},represented=self.represented.get(),represented_capacity=self.representation_capacity.get())

    def restore_draft(self,value):
        self.rows=deepcopy(value['rows']);self.removed=deepcopy(value.get('removed',[]));self.order=list(value['order']);self.current_id=None;self.show()
        if value['current_id'] and self.tree.exists(value['current_id']):self.tree.selection_set(value['current_id']);self.select()
        for key,text in value.get('capacities',{}).items():self.capacity_vars[key].set(text)
        for key,text in value.get('descriptions',{}).items():self.description_vars[key].set(text)
        self.loading=True;self.represented.set(value.get('represented','None'));self.representation_capacity.set(value.get('represented_capacity',''));self.loading=False
