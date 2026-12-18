# SPDX-License-Identifier: MPL-2.0
"""Shared display preferences and name-only completeness for native Tk tables."""
import json,os,re,uuid
from pathlib import Path
import tkinter as tk
from tkinter import ttk,font
from . import completeness


def registry_for(widget):
    while widget is not None:
        registry=getattr(widget,'registry',None) or getattr(getattr(widget,'app',None),'registry',None)
        if registry is not None:return registry
        widget=getattr(widget,'master',None)


def preference_path(registry):
    project=Path(__file__).resolve().parent
    if registry.path.is_relative_to(project/'data'):
        return project/'data'/'table-display.json'
    if registry.path.is_relative_to(project.parent/'.test-tmp'):
        return registry.path.parent/'table-display.json'
    from .runtime_paths import location_file
    return location_file().parent/'table-display.json'


def load_preferences(path):
    try:
        result=json.loads(path.read_text(encoding='utf-8'))
        return result if isinstance(result,dict) else {}
    except (OSError,ValueError):return {}


def registry_preferences(registry):
    path=preference_path(registry)
    # Adopt an older dataset-local layout only when the shared profile has
    # never been written. Retain the original file and every unrelated view.
    if not path.exists():
        legacy=registry.path.parent/'table-display.json'
        if legacy!=path:return load_preferences(legacy)
    return load_preferences(path)


class RecordTable(ttk.Treeview):
    """A small text overlay avoids ttk's whole-row foreground limitation."""
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs);self.registry=registry_for(self.master)
        self.configure(style='TrustLedger.Treeview')
        self.width_job=None;self.width_preferences={};self.manual_widths=set();self.auto_populated=set();self.initialized_widths=set();self.resizing_columns=False;self.resize_before={};self.normal_order={};self.overlays={};self.references={};self.job=None;self.view=None;self.sort_column=None;self.sortable=True;self.descending=False;self.paint_states={};self.paint_names={}
        self.bind('<Configure>',self.changed,add='+')
        self.bind('<Map>',self.changed,add='+');self.bind('<FocusIn>',self.changed,add='+')
        self.bind('<Expose>',self.changed,add='+');self.bind('<FocusOut>',self.changed,add='+');self.bind('<Visibility>',self.changed,add='+')
        selection_tag='TrustLedgerSelection'+str(id(self))
        self.bindtags((*self.bindtags(),selection_tag))
        for sequence in ('<<TreeviewSelect>>','<B1-Motion>','<ButtonRelease-1>'):
            self.bind_class(selection_tag,sequence,self.changed)
        self.selection_tag=selection_tag
        self.bind('<<TreeviewSelect>>',self.changed,add='+');self.bind('<Destroy>',self.dispose,add='+')

    def dispose(self,event):
        if event.widget is self:
            if self.width_job is not None:self.after_cancel(self.width_job);self.width_job=None
            if hasattr(self,'header_tag'):
                for sequence in ('<ButtonPress-1>','<B1-Motion>','<ButtonRelease-1>'):self.unbind_class(self.header_tag,sequence)
            for sequence in ('<<TreeviewSelect>>','<B1-Motion>','<ButtonRelease-1>'):
                self.unbind_class(self.selection_tag,sequence)
        if event.widget is self and self.job:
            self.after_cancel(self.job);self.job=None

    def changed(self,*args):
        event=args[0] if args else None
        if event is None or event.type not in (tk.EventType.Expose,tk.EventType.Configure,tk.EventType.Visibility):
            self.paint_states.clear();self.paint_names.clear()
        if self.job is None and self.winfo_exists():self.job=self.after_idle(self.redraw)

    def insert(self,*args,**kwargs):
        result=super().insert(*args,**kwargs)
        parent=self.parent(result);self.normal_order.setdefault(parent,[]).insert(self.index(result),result)
        self.changed();return result

    def delete(self,*items):
        for key in items:self.references.pop(key,None)
        result=super().delete(*items)
        self.normal_order={parent:[key for key in keys if self.exists(key)] for parent,keys in self.normal_order.items() if not parent or self.exists(parent)}
        self.changed();return result

    def item(self,item,option=None,**kwargs):
        result=super().item(item,option,**kwargs)
        if kwargs:self.changed()
        return result

    def tag_configure(self,tagname,option=None,**kwargs):
        # Completeness is painted in identifier cells. Set neutral row styles
        # once, not as a global tag mutation during each row's repaint.
        if 'foreground' in kwargs and tagname in ('attachment_warning','recorded','missing','advisory') and self.view not in ('Assets','Trusts','Schedules'):
            kwargs['foreground']=''
        return super().tag_configure(tagname,option,**kwargs)

    def set_reference(self,iid,kind,key):
        self.references[str(iid)]=(kind,key);self.changed()

    def identify_reference(self,iid,column):
        if iid in self.references:return self.references[iid]
        owner=self.master
        while owner is not None:
            if column=='name' and self in getattr(owner,'people_trees',{}).values():
                return 'identity',owner.participants[int(iid)]['entity_id']
            if getattr(owner,'tree',None) is self and hasattr(owner,'pairs') and iid.isdigit():
                kind,key=owner.pairs[int(iid)];return completeness.reference(self.registry,key)
            if getattr(owner,'links_tree',None) is self and iid.isdigit() and hasattr(owner,'visible'):
                kind,key=owner.visible[int(iid)];return completeness.reference(self.registry,key)
            if getattr(owner,'tree',None) is self and iid.isdigit() and isinstance(getattr(owner,'links',None),list):
                row=owner.links[int(iid)]
                if 'target_id' in row:return completeness.reference(self.registry,row['target_id'])
            rows=getattr(owner,'rows',None)
            row=rows.get(iid) if isinstance(rows,dict) else None
            if isinstance(row,dict) and 'target_id' in row and row.get('kind') in ('identity','minute','exhibit','relationship'):
                return completeness.reference(self.registry,row['target_id'])
            owner=getattr(owner,'master',None)
        return completeness.reference(self.registry,iid)

    def redraw(self):
        self.job=None
        if not self.winfo_exists():return
        if self.view:self.initialize_widths()
        if hasattr(self,'header_control'):self.position_header_control()
        style=ttk.Style(self)
        if style.lookup('TrustLedger.Treeview','foreground',('selected',))!='#ffffff':
            style.map('TrustLedger.Treeview',foreground=[('selected','#ffffff')])
        if self.view:
            # Install consistent sorting after callers have set their headings.
            if not getattr(self,'headings_ready',False):
                self.headings_ready=True
                for column in (*self['columns'],*(('#0',) if 'tree' in tuple(map(str,self['show'])) else ())):
                    self.heading(column,command=lambda c=column:self.sort_by(c))
            if self.sort_column:self.apply_sort()
        shown=set()
        if not self.registry:return
        # Only visible rows need a cell overlay. Never color descriptions.
        seen=set();height=self.winfo_height()
        for y in range(0,height,8):
            iid=self.identify_row(y)
            if not iid or iid in seen:continue
            seen.add(iid)
            columns=list(self['columns']);column=next((c for c in ('name','number','label') if c in columns),None)
            if 'minute' in columns:
                owner=self.master
                while owner is not None:
                    row=getattr(owner,'rows',{}).get(iid) if isinstance(getattr(owner,'rows',None),dict) else None
                    if isinstance(row,dict) and row.get('minute_id'):
                        self.references[iid]=('minute',row['minute_id']);column='minute';break
                    owner=getattr(owner,'master',None)
            if not column and self.item(iid,'text'):column='#0'
            if not column:continue
            box=self.bbox(iid,column)
            if not box:continue
            cache_key=(iid,column)
            if cache_key not in self.paint_states:
                ref=self.identify_reference(iid,column)
                self.paint_states[cache_key]=(ref,completeness.status(self.registry,*ref,trust_id=self.reference_scope() if hasattr(self,'reference_scope') else None) if ref else None)
            ref,state=self.paint_states[cache_key]
            if not state:continue
            text=self.item(iid,'text') if column=='#0' else self.set(iid,column)
            prefix=text
            if column=='name' and ref[0]=='exhibit':
                match=re.match(r'Exhibit \S+',text);prefix=match.group() if match else ''
            # Composite references keep description/suffix text in normal color.
            if column=='label':
                if ref[0]=='identity':
                    if ref[1] not in self.paint_names:self.paint_names[ref[1]]=self.registry.get(ref[1])
                    entity=self.paint_names[ref[1]];prefix=entity['name'] if entity and text.startswith(entity['name']) else ''
                elif ref[0]=='minute':
                    prefix=re.match(r'(?:VOID — )?Minute \S+',text)
                    prefix=prefix.group() if prefix else ''
                elif ref[0]=='exhibit':
                    match=re.match(r'Exhibit \S+',text);prefix=match.group() if match else ''
            if not prefix:continue
            # Let the native theme paint the complete selected row,
            # including its active/inactive selection foreground and background.
            label=self.overlays.get(iid)
            if label is None:
                label=tk.Label(self,borderwidth=0,padx=0,pady=0,anchor='w',takefocus=False)
                for event in ('<ButtonPress-1>','<ButtonRelease-1>','<Button-3>','<Double-Button-1>','<MouseWheel>'):
                    # Double clicks are generated by Tk from the forwarded presses.
                    if event=='<Double-Button-1>':continue
                    label.bind(event,lambda e,sequence=event:self.forward(e,sequence))
                self.overlays[iid]=label
            style=ttk.Style(self);selected=iid in self.selection()
            background=style.lookup('Treeview','background',('selected',) if selected else ()) or 'white'
            text_font=style.lookup('Treeview','font') or 'TkDefaultFont'
            options=dict(text=prefix,foreground=state[0],background=background,font=text_font)
            if any(str(label.cget(k))!=str(v) for k,v in options.items()):label.configure(**options)
            if iid in self.selection():continue
            x,y,w,h=box
            if column=='#0':
                # Theme indentation/indicator size varies with Windows theme and
                # DPI. Find the real text parcel rather than painting a second
                # identifier at a guessed offset over the native text.
                start=next((px for px in range(max(0,x),min(x+w,self.winfo_width()))
                            if self.identify_element(px,y+h//2)=='text'),None)
                if start is None:continue
                w-=start-x;x=start
            visible=max(0,min(w,self.winfo_width()-x));width=min(visible,font.Font(self,font=text_font).measure(prefix)+3)
            if column=='#0':width=visible
            if width:
                geometry=dict(x=x if column=='#0' else x+2,y=y+1,width=max(1,width if column=='#0' else width-2),height=max(1,h-2))
                current=label.place_info()
                if any(str(current.get(k))!=str(v) for k,v in geometry.items()):label.place(**geometry)
                shown.add(iid)
        # Reclaim labels for deleted rows instead of accumulating them on refresh.
        for iid in list(self.overlays):
            if not self.exists(iid):self.overlays.pop(iid).destroy()
            elif iid not in shown and self.overlays[iid].place_info():
                self.overlays[iid].place_forget()

    def position_header_control(self):
        # Reserve enough room left of the centered native caption, including
        # theme/DPI-dependent checkbox and font sizes.
        text_font=ttk.Style(self).lookup('Treeview.Heading','font') or 'TkHeadingFont'
        text_width=font.Font(self,font=text_font).measure(self.heading('#0','text'))
        width=self.header_control.winfo_reqwidth()
        minimum=max(int(self.column('#0','minwidth')),2*width+text_width+8)
        if int(self.column('#0','width'))<minimum or int(self.column('#0','minwidth'))<minimum:
            self.column('#0',minwidth=minimum,width=max(minimum,int(self.column('#0','width'))))
        # Use the actual theme header parcel, not fixed screen/DPI offsets.
        heading_y=[y for y in range(min(100,self.winfo_height())) if self.identify_region(2,y)=='heading']
        if not heading_y:self.header_control.place_forget();return
        top,bottom=heading_y[0],heading_y[-1]
        xs=[x for x in range(self.winfo_width()) if self.identify_column(x)=='#0' and self.identify_region(x,top)=='heading']
        if not xs:self.header_control.place_forget();return
        x=max(xs[0],int((xs[0]+xs[-1]-text_width)/2)-width)
        self.header_control.place(x=x,y=top,width=width,height=bottom-top+1)

    def width_columns(self):
        return [*self['columns'],*(['#0'] if 'tree' in tuple(map(str,self['show'])) else [])]

    def initialize_widths(self):
        columns=self.width_columns()
        style=ttk.Style(self)
        body=font.Font(self,font=style.lookup('Treeview','font') or 'TkDefaultFont')
        heading=font.Font(self,font=style.lookup('Treeview.Heading','font') or 'TkHeadingFont')
        rows=[]
        def collect(parent='',depth=1):
            for key in self.get_children(parent):
                if len(rows)>=250:return
                rows.append((key,depth));collect(key,depth+1)
        collect()
        changed=False
        for column in columns:
            values=[(self.item(key,'text') if column=='#0' else self.set(key,column),depth) for key,depth in rows]
            populated=any(str(value).strip() for value,depth in values)
            first=column not in self.initialized_widths
            content_pass=column not in self.manual_widths and column not in self.auto_populated and populated
            if not first and not content_pass:continue
            changed=True
            minimum=24
            if column=='#0' and hasattr(self,'header_control'):
                minimum=2*self.header_control.winfo_reqwidth()+heading.measure(self.heading(column,'text'))+8
            if column in self.width_preferences and not content_pass:
                width=self.width_preferences[column]
            else:
                contents=max((body.measure(str(value).split('\n')[0])+(20*depth if column=='#0' else 0) for value,depth in values),default=0)
                width=max(minimum,heading.measure(self.heading(column,'text'))+24,min(contents+16,max(240,body.metrics('linespace')*20)))
            self.column(column,width=max(minimum,width),minwidth=minimum,stretch=False)
            self.initialized_widths.add(column)
            if populated and column not in self.manual_widths:self.auto_populated.add(column)
        # The first content measurement is itself a display preference. Never
        # repeat it on refresh/search/sort or replace an established user width.
        if changed:self.save_preferences(automatic=True)

    def finish_column_resize(self):
        self.width_job=None
        if self.winfo_exists():
            before=self.resize_before or self.width_preferences
            self.manual_widths.update(c for c in self.width_columns() if c in before and before[c]!=int(self.column(c,'width')))
            self.resize_before={}
            self.save_preferences();self.changed()

    def visible_columns(self):
        columns=list(self['displaycolumns'])
        return list(self['columns']) if columns==['#all'] else columns

    def normal_columns(self,columns):
        fixed=self.essential_columns()
        return fixed+list(dict.fromkeys(c for c in columns if c in self['columns'] and c not in fixed))

    def header_column(self,x):
        column=self.identify_column(x)
        if column=='#0':return '#0'
        visible=self.visible_columns()
        try:return visible[int(column[1:])-1]
        except (ValueError,IndexError):return None

    def header_press(self,event):
        self.header_gesture=None
        self.resizing_columns=self.identify_region(event.x,event.y)=='separator'
        if self.resizing_columns:self.resize_before={c:int(self.column(c,'width')) for c in self.width_columns()}
        if self.identify_region(event.x,event.y)!='heading':return
        column=self.header_column(event.x)
        if column is None:return
        self.header_gesture=(column,event.x,event.y,False)
        return 'break'

    def header_motion(self,event):
        if self.header_gesture is None:return
        column,x,y,moved=self.header_gesture
        moved=moved or abs(event.x-x)>=max(6,int(float(self.tk.call('tk','scaling'))*4))
        self.header_gesture=(column,x,y,moved)
        return 'break'

    def header_release(self,event):
        gesture=self.header_gesture;self.header_gesture=None
        if gesture is None:
            if self.resizing_columns:
                self.resizing_columns=False
                if self.width_job is not None:self.after_cancel(self.width_job)
                self.width_job=self.after_idle(self.finish_column_resize)
            return
        column,x,y,moved=gesture
        moved=moved or abs(event.x-x)>=max(6,int(float(self.tk.call('tk','scaling'))*4))
        if moved:
            fixed=self.essential_columns();columns=self.visible_columns();target=self.header_column(event.x)
            if column!='#0' and column not in fixed and target:
                index=columns.index(target) if target in columns else 0
                columns.remove(column);columns.insert(max(len(fixed),index),column)
                self.configure(displaycolumns=self.normal_columns(columns));self.save_preferences()
        elif self.sortable and self.identify_region(event.x,event.y)=='heading':self.sort_by(column)
        self.changed()
        return 'break'

    def essential_columns(self):
        if 'tree' in tuple(map(str,self['show'])) or self.view in ('Exhibits','Global Exhibits'):return []  # Fixed #0 hierarchy.
        return ['description'] if self.view=='Schedules' else list(self['columns'])[:1]

    def forward(self,event,sequence):
        kwargs=dict(x=event.x_root-self.winfo_rootx(),y=event.y_root-self.winfo_rooty(),state=event.state)
        if sequence=='<MouseWheel>':kwargs['delta']=event.delta
        self.event_generate(sequence,**kwargs)

    def enable_preferences(self,key):
        if not self.registry:return
        self.view=key;self.path=preference_path(self.registry)
        style=ttk.Style(self);style.map('TrustLedger.Treeview',foreground=[('selected','#ffffff')])
        self.configure(style='TrustLedger.Treeview')
        saved=registry_preferences(self.registry).get(key,{})
        if not isinstance(saved,dict):saved={}
        widths=saved.get('widths',{})
        self.width_preferences={c:int(w) for c,w in widths.items() if isinstance(c,str) and isinstance(w,(int,float)) and not isinstance(w,bool) and 20<=w<=10000} if isinstance(widths,dict) else {}
        manual=saved.get('manual_widths')
        self.manual_widths=set(c for c in manual if isinstance(c,str)) if isinstance(manual,list) else set(self.width_preferences)
        populated=saved.get('auto_populated',[])
        self.auto_populated=set(c for c in populated if isinstance(c,str)) if isinstance(populated,list) else set()
        available=list(self['columns']);display=saved.get('columns',available)
        if not isinstance(display,list):display=available
        display=list(dict.fromkeys(c for c in display if c in available))
        known=saved.get('known_columns',list(self.width_preferences) if isinstance(saved.get('widths'),dict) else None)
        if isinstance(known,list):display+=[c for c in available if c not in known and c not in display]
        display=self.normal_columns(display)
        self.configure(displaycolumns=display if isinstance(saved.get('columns'),list) else self.normal_columns(available))
        if self.sortable and saved.get('sort') in [*available,'#0']:self.sort_column=saved['sort'];self.descending=bool(saved.get('descending'))
        if not hasattr(self,'header_tag'):
            self.header_tag='TrustLedgerHeaders'+str(id(self));self.bindtags((self.header_tag,*self.bindtags()))
            for sequence,callback in (('<ButtonPress-1>',self.header_press),('<B1-Motion>',self.header_motion),('<ButtonRelease-1>',self.header_release)):
                self.bind_class(self.header_tag,sequence,callback)
            self.header_gesture=None
        self.bind('<Button-3>',self.context_menu,add='+')
        self.bind('<Shift-F10>',lambda e:self.edit_columns(),add='+');self.changed()

    def context_menu(self,event):
        menu=tk.Menu(self,tearoff=False);menu.add_command(label='Columns…',command=self.edit_columns)
        if self.sort_column:menu.add_command(label='Return to normal order',command=self.clear_sort)
        menu.tk_popup(event.x_root,event.y_root);menu.grab_release()

    def column_menu(self):
        menu=getattr(self,'columns_menu',None)
        if menu is None:menu=tk.Menu(self,tearoff=False);self.columns_menu=menu
        else:menu.delete(0,'end')
        self.column_vars={};visible=list(self['displaycolumns'])
        if visible==['#all']:visible=list(self['columns'])
        for key in self['columns']:
            variable=tk.BooleanVar(self,value=key in visible);self.column_vars[key]=variable
            menu.add_checkbutton(label=self.heading(key,'text'),variable=variable,state='disabled' if key in self.essential_columns() else 'normal',command=lambda c=key:self.toggle_column(c))
        menu.add_separator();menu.add_command(label='Column order…',command=self.edit_columns)
        if self.sort_column:menu.add_command(label='Return to normal order',command=self.clear_sort)
        return menu

    def toggle_column(self,key):
        if key in self.essential_columns():return
        visible=list(self['displaycolumns'])
        if visible==['#all']:visible=list(self['columns'])
        if self.column_vars[key].get():
            if key not in visible:visible.append(key)
        else:visible=[c for c in visible if c!=key]
        self.configure(displaycolumns=visible);self.save_preferences();self.changed()

    def save_preferences(self,automatic=False):
        self.configure(displaycolumns=self.normal_columns(self.visible_columns()))
        widths={c:int(self.column(c,'width')) for c in self.width_columns()}
        if not automatic:self.manual_widths.update(c for c,w in widths.items() if c in self.initialized_widths and self.width_preferences.get(c)!=w)
        self.width_preferences=widths
        all_settings=registry_preferences(self.registry)
        all_settings[self.view]=dict(widths=self.width_preferences,manual_widths=sorted(self.manual_widths),auto_populated=sorted(self.auto_populated),known_columns=list(self['columns']),columns=list(self['displaycolumns']) if self['displaycolumns']!=('#all',) else list(self['columns']),sort=self.sort_column,descending=self.descending)
        self.path.parent.mkdir(parents=True,exist_ok=True);pending=self.path.with_name('table-display-'+uuid.uuid4().hex+'.pending')
        try:
            pending.write_text(json.dumps(all_settings,indent=2),encoding='utf-8');os.replace(pending,self.path)
        finally:pending.unlink(missing_ok=True)

    def sort_by(self,column):
        if not self.sortable:return
        if self.sort_column is None:
            def capture(parent=''):
                self.normal_order[parent]=list(self.get_children(parent))
                for key in self.get_children(parent):capture(key)
            capture()
        self.descending=not self.descending if self.sort_column==column else False;self.sort_column=column
        self.apply_sort();self.save_preferences();self.changed()

    def clear_sort(self):
        self.sort_column=None;self.descending=False;self.save_preferences()
        for parent,keys in self.normal_order.items():
            for index,key in enumerate(keys):
                if self.exists(key) and self.parent(key)==parent:self.move(key,parent,index)
        owner=self.master
        while owner is not None:
            if hasattr(owner,'refresh'):
                owner.refresh();break
            owner=getattr(owner,'master',None)
        self.changed()

    def apply_sort(self):
        if not self.sortable:return
        changed=False
        def natural(value):
            if self.sort_column=='date_added':
                from datetime import datetime
                try:return (1,datetime.fromisoformat(value).timestamp())
                except ValueError:return (0,0)
            return tuple((0,int(p)) if p.isdigit() else (1,p.casefold()) for p in re.split(r'(\d+)',value))
        def children(parent=''):
            nonlocal changed
            def value(row):
                if self.sort_column=='date_added':return getattr(self,'creation_sort',{}).get(row,self.set(row,self.sort_column))
                return self.item(row,'text') if self.sort_column=='#0' else self.set(row,self.sort_column)
            for index,iid in enumerate(sorted(self.get_children(parent),key=lambda r:natural(value(r)),reverse=self.descending)):
                if self.index(iid)!=index:self.move(iid,parent,index);changed=True
                children(iid)
        children()
        if changed:self.event_generate('<<DisplayOrderChanged>>',when='tail')

    def edit_columns(self):
        dialog=tk.Toplevel(self);dialog.title('Display Columns');dialog.transient(self.winfo_toplevel())
        ttk.Label(dialog,text='Visible columns').pack(padx=12,pady=8)
        listing=ttk.Treeview(dialog,columns=('visible','title'),show='headings',selectmode='browse')
        listing.heading('visible',text='Shown');listing.heading('title',text='Column');listing.pack(fill='both',expand=True,padx=12)
        visible=list(self['displaycolumns']);available=list(self['columns'])
        if visible==['#all']:visible=available
        checked={key:key in visible or key in self.essential_columns() for key in available}
        for key in visible+[c for c in available if c not in visible]:listing.insert('','end',iid=key,values=('✓' if checked[key] else '',self.heading(key,'text')))
        def toggle(event=None):
            selected=listing.selection()
            if selected:
                key=selected[0]
                if key in self.essential_columns():return
                checked[key]=not checked[key];listing.set(key,'visible','✓' if checked[key] else '')
        listing.bind('<space>',toggle);listing.bind('<Double-1>',toggle)
        from .list_order import enable_reordering
        def move(source,target):
            if source in self.essential_columns():return
            listing.move(source,'',max(len(self.essential_columns()),listing.index(target)));listing.selection_set(source);listing.focus(source)
        enable_reordering(listing,move)
        ttk.Button(dialog,text='Show / Hide Selected',command=toggle).pack(pady=5)
        status=tk.StringVar();ttk.Label(dialog,textvariable=status).pack()
        def apply():
            columns=self.normal_columns([c for c in listing.get_children() if checked[c]])
            if not columns and 'tree' not in tuple(map(str,self['show'])):status.set('Keep at least one column visible.');return
            self.configure(displaycolumns=columns)
            try:self.save_preferences()
            except OSError as exc:status.set('Display changed, but preferences could not be saved: '+str(exc));return
            self.changed();dialog.destroy()
        ttk.Button(dialog,text='Apply',command=apply).pack(side='right',padx=12,pady=10)
        ttk.Button(dialog,text='Cancel',command=dialog.destroy).pack(side='right')
        return dialog
