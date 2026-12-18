# SPDX-License-Identifier: MPL-2.0
"""Atomic inline Tk objects; ordinary text remains native, selectable text."""
from copy import deepcopy
from pathlib import Path
from time import monotonic
from math import atan2,pi
import tkinter as tk
from tkinter import ttk,messagebox
from . import model
from .library import UnifiedLibrary


def history_icon(master,redo=False,color='#245f9b'):
    """Font-independent transparent Tk bitmap: curved arrow, mirrored for Redo."""
    image=tk.PhotoImage(master=master,width=22,height=22)
    for y in range(22):
        for x in range(22):
            px=21-x if redo else x
            dx=px-10.5;dy=y-11
            angle=atan2(dy,dx)
            arc=5.2**2<=dx*dx+dy*dy<=7.7**2 and -0.80*pi<=angle<=0.72*pi
            head=3<=px<=9 and abs(y-7)<=(px-3)*2/3
            if arc or head:image.put(color,(x,y))
    return image


class CompositionText(tk.Text):
    """Embedded windows occupy one Tk character; edits cannot split a reference.

    Tk does not undo embedded windows. A bounded model history covers both text
    and objects instead of relying on Tcl's text-only undo stack.
    """
    clipboard_fragment=None

    def __init__(self,parent,resolver,on_change=lambda:None,on_object=lambda index:None,on_open=lambda reference:None,on_select=lambda node:None,**kwargs):
        super().__init__(parent,wrap='word',undo=False,**kwargs)
        self.resolver=resolver;self.on_change=on_change;self.on_object=on_object;self.on_open=on_open;self.on_select=on_select
        self.objects={};self.suspended=False;self.history=[];self.future=[];self.clicked_member=None
        self.on_history=lambda:None;self.typing_group=None;self.typing_key=None
        self.original=self._w+'_native';self.tk.call('rename',self._w,self.original);self.tk.createcommand(self._w,self.dispatch)
        self.bind('<<Copy>>',self.copy);self.bind('<<Cut>>',lambda e:self.copy(e,True));self.bind('<<Paste>>',self.paste)
        for event in ('<<Undo>>','<Control-z>','<Command-z>'):self.bind(event,lambda e:self.undo())
        for event in ('<<Redo>>','<Control-y>','<Control-Shift-Z>','<Command-Shift-Z>'):self.bind(event,lambda e:self.redo())
        for event in ('<Control-a>','<Command-a>'):self.bind(event,self.select_all)
        self.bind('<Button-3>',self.context);self.bind('<Control-Button-1>',self.context)
        self.bind('<FocusOut>',lambda e:self.after_idle(self.clipboard_focus_lost))
        self.bind('<Alt-Return>',self.at_cursor)
        self.bind('<Delete>',self.delete_member)
        self.bind('<KeyPress>',self.typing_event,add='+')
        self.bind('<Button-1>',lambda e:self.break_typing(),add='+')
        self.bind('<FocusOut>',lambda e:self.break_typing(),add='+')
        self.load([],reset=True)

    def dispatch(self,*args):
        if args[:2]==('edit','undo'):return self.undo()
        if args[:2]==('edit','redo'):return self.redo()
        mutating=args[0] in ('insert','delete','replace') and not self.suspended
        before=self.state() if mutating else None
        typing=bool(mutating and args[0]=='insert' and len(args)==3 and args[1]=='insert' and self.typing_key==args[2] and len(args[2])==1 and args[2].isprintable() and not self.tag_ranges('sel'))
        if mutating:self.typing_key=None
        if args[:3]==('mark','set','insert') and not self.suspended:self.break_typing()
        result=self.tk.call(self.original,*args)
        if mutating:self.commit(before,typing=typing)
        return result

    def break_typing(self):self.typing_group=None;self.typing_key=None

    def typing_event(self,event):
        if event.keysym!='Delete':self.clicked_member=None
        # Only actual printable keystrokes coalesce. Paste/programmatic edits
        # and reference operations remain independent model transactions.
        if len(event.char)==1 and event.char.isprintable() and not event.state&0xC:
            if self.tag_ranges('sel'):
                self.insert_nodes([model.text(event.char)]);return 'break'
            self.typing_key=event.char
        else:self.break_typing()

    def destroy(self):
        super().destroy()
        self.tk.deletecommand(self._w)

    def select_all(self,event=None):self.tag_add('sel','1.0','end-1c');return 'break'

    def nodes(self,start='1.0',end='end-1c'):
        nodes=[]
        for kind,value,index in self.dump(start,end,text=True,window=True):
            if kind=='text':
                if nodes and nodes[-1]['type']=='text':nodes[-1]['text']+=value
                else:nodes.append(model.text(value))
            elif kind=='window':nodes.append(deepcopy(self.objects[value]))
        return nodes

    def state(self):
        base=(self.nodes(),self.index('insert'))
        capture=getattr(self,'capture_context',None)
        return (*base,capture()) if capture else base

    def restore_state(self,state):
        if len(state)>2:self.restore_context(deepcopy(state[2]))
        self.load(state[0],state[1])
        callback=getattr(self,'after_restore',None)
        if callback:callback()

    def commit(self,before,typing=False):
        after=self.state()
        normalize=getattr(self,'normalize_nodes',None)
        if normalize:
            nodes=normalize(after[0],before[0])
            if nodes!=after[0]:self.load(nodes,after[1])
            after=self.state()
        if before[0]!=after[0] or before[2:]!=after[2:]:
            now=monotonic();previous=self.typing_group
            if not (typing and previous and previous[0]==before and 0<=now-previous[1]<=2.0 and self.history):self.history.append(before)
            self.history=self.history[-200:];self.future.clear()
            self.typing_group=(after,now) if typing else None
            self.on_history();self.on_change()

    def add_node(self,index,node):
        if node['type']=='text':self.tk.call(self.original,'insert',index,node['text']);return
        if node['type']=='list':
            label=tk.Text(self,font=self.cget('font'),background=self.cget('background'),foreground=self.cget('foreground'),highlightthickness=1,highlightbackground=self.object_border(node),highlightcolor=self.object_border(node),borderwidth=0,padx=3,pady=1,wrap='word',takefocus=False,width=40,height=2,cursor='hand2')
            self.objects[str(label)]=deepcopy(node);self.paint_list(label,node)
            def member(event,action):
                self.choose(label)
                count=label.count('1.0',label.index('@'+str(event.x)+','+str(event.y)),'chars') or (0,);offset=int(count[0])
                ref=next((ref for start,end,ref in self.resolver.parts(self.objects[str(label)])[1] if start<=offset<end),None)
                if ref:
                    self.clicked_member=(self.index(str(label)),deepcopy(ref))
                    span=next((a,b) for a,b,r in self.resolver.parts(self.objects[str(label)])[1] if r==ref)
                    label.tag_add('clicked-member','1.0+'+str(span[0])+'c','1.0+'+str(span[1])+'c');label.tag_configure('clicked-member',background='#2464A4',foreground='white')
                    if action=='open':getattr(self,'on_member_open',self.on_open)(self.index(str(label)),deepcopy(ref))
                    elif action=='menu':getattr(self,'on_member_menu',lambda *args:None)(self.index(str(label)),deepcopy(ref),event)
                elif action=='menu':self.on_object(self.index(str(label)))
                return 'break'
            label.bind('<Button-1>',lambda e:member(e,'select'));label.bind('<Double-Button-1>',lambda e:member(e,'open'));label.bind('<Button-3>',lambda e:member(e,'menu'))
            label.bind('<MouseWheel>',lambda e:(self.yview_scroll(-int(e.delta/120),'units'),'break')[-1])
            label.bind('<Configure>',lambda e:self.size_list(label))
            self.window_create(index,window=label,align='baseline',padx=1);return
        label=tk.Label(self,text=self.resolver.editor_label(node),font=self.cget('font'),background=self.cget('background'),foreground=self.cget('foreground'),highlightthickness=1,highlightbackground=self.object_border(node),highlightcolor=self.object_border(node),borderwidth=0,padx=3,pady=1,wraplength=max(200,self.winfo_width()-40),takefocus=False,justify='left')
        self.objects[str(label)]=deepcopy(node)
        if node['type']=='reference':label.configure(cursor='hand2')
        label.bind('<Button-1>',lambda e:self.choose(label));label.bind('<Double-Button-1>',lambda e:self.choose(label,True))
        label.bind('<Button-3>',lambda e:self.context_object(label))
        self.window_create(index,window=label,align='baseline',padx=1)

    def object_border(self,node):
        if self.resolver.render_node(node).startswith(('[Missing ','[Unavailable ')):return '#A32626'
        return '#24804A' if node['type']=='list' and node['updating'] else '#2464A4'

    def choose(self,label,edit=False):
        self.clicked_member=None
        for name in self.window_names():
            widget=self.nametowidget(name)
            if isinstance(widget,tk.Text):widget.tag_remove('clicked-member','1.0','end')
        self.break_typing()
        index=self.index(str(label));self.focus_set();self.mark_set('insert',index)
        self.tag_remove('sel','1.0','end');self.tag_add('sel',index,index+'+1c')
        node=self.objects[str(label)];self.on_select(deepcopy(node))
        self.configure(selectbackground=self.object_border(node),inactiveselectbackground=self.object_border(node),selectborderwidth=2)
        if edit:
            if node['type']=='reference':self.on_open(deepcopy(node))
            else:self.on_object(index)
        return 'break'

    def delete_member(self,event=None):
        value=self.clicked_member;self.clicked_member=None
        if value:
            index,reference=value;nodes=self.nodes(index,index+'+1c')
            if self.tag_ranges('sel') and self.compare('sel.first','==',index) and self.compare('sel.last','==',index+'+1c') and nodes and nodes[0]['type']=='list' and any((r['kind'],r['id'])==(reference['kind'],reference['id']) for r in self.resolver.list_members(nodes[0])):
                self.on_member_remove(index,reference);return 'break'
        # Ordinary selection Delete retains its existing whole-object behavior.

    def context_object(self,label):
        self.choose(label);self.on_object(self.index(str(label)));return 'break'

    def at_cursor(self,event=None):
        index=self.index('insert')
        if self.nodes(index,index+'+1c') and self.nodes(index,index+'+1c')[0]['type']!='text':self.on_object(index)
        return 'break'

    def load(self,nodes,cursor='1.0',reset=False):
        self.break_typing()
        self.suspended=True
        try:
            self.tk.call(self.original,'delete','1.0','end')
            for child in self.winfo_children():child.destroy()
            self.objects={}
            for node in nodes:self.add_node('end-1c',node)
            self.mark_set('insert',cursor)
        finally:self.suspended=False
        if reset:self.history=[];self.future=[]
        self.on_history()

    def insert_nodes(self,nodes,index=None,replace_selection=True):
        self.break_typing()
        prepare=getattr(self,'prepare_insert',None)
        if prepare:
            nodes=prepare(nodes,replace_selection)
            if nodes is None:return
        before=self.state();self.suspended=True
        try:
            index=index or self.index('insert')
            if replace_selection and self.tag_ranges('sel'):
                index=self.index('sel.first');self.delete('sel.first','sel.last')
            self.mark_set('composer_insert',index);self.mark_gravity('composer_insert','right')
            for node in nodes:self.add_node('composer_insert',node)
            self.mark_set('insert','composer_insert');self.tag_remove('sel','1.0','end');self.see('insert')
        finally:self.suspended=False
        self.commit(before);self.focus_set()

    def replace_object(self,index,nodes):
        self.tag_remove('sel','1.0','end');self.tag_add('sel',index,index+'+1c');self.insert_nodes(nodes)

    def undo(self):
        self.break_typing()
        if self.history:
            self.future.append(self.state());self.restore_state(self.history.pop());self.on_change()
        self.on_history();self.focus_set()
        return 'break'

    def redo(self):
        self.break_typing()
        if self.future:
            self.history.append(self.state());self.restore_state(self.future.pop());self.on_change()
        self.on_history();self.focus_set()
        return 'break'

    def copy(self,event=None,cut=False):
        if not self.tag_ranges('sel'):return 'break'
        nodes=self.nodes('sel.first','sel.last');plain=''.join(self.resolver.render_node(n) for n in nodes)
        self.clipboard_clear();self.clipboard_append(plain);CompositionText.clipboard_fragment=(plain,deepcopy(nodes))
        if cut:self.delete('sel.first','sel.last')
        return 'break'

    def paste(self,event=None):
        try:plain=self.clipboard_get()
        except tk.TclError:return 'break'
        cached=CompositionText.clipboard_fragment
        self.insert_nodes(deepcopy(cached[1]) if cached and plain==cached[0] else [model.text(plain)])
        return 'break'

    def clipboard_focus_lost(self):
        # Windows Tk does not expose CLIPBOARD ownership through selection_own.
        # Once another application owns focus, only plain text is imported.
        if self.focus_displayof() is None:CompositionText.clipboard_fragment=None

    def context(self,event):
        self.break_typing()
        index=self.index('@'+str(event.x)+','+str(event.y));box=self.bbox(index)
        node=self.nodes(index,index+'+1c')
        if box and box[0]<=event.x<box[0]+box[2] and box[1]<=event.y<box[1]+box[3] and node and node[0]['type']!='text':
            return self.context_object(self.nametowidget(self.window_cget(index,'window')))
        selected=None
        if self.tag_ranges('sel') and self.compare('sel.last','==','sel.first+1c'):
            candidate=self.nodes('sel.first','sel.last')
            if candidate and candidate[0]['type']!='text':selected=self.index('sel.first')
        menu=tk.Menu(self,tearoff=False)
        for label,callback in (('Cut',lambda:self.copy(cut=True)),('Copy',self.copy),('Paste',self.paste),('Undo',self.undo),('Redo',self.redo)):
            menu.add_command(label=label,command=callback)
        if selected is not None:menu.add_command(label='Edit Reference',command=lambda:self.on_object(selected))
        try:menu.tk_popup(event.x_root,event.y_root)
        finally:menu.grab_release()
        return 'break'

    def refresh_references(self):
        for name in self.window_names():
            node=self.objects[name]
            try:
                widget=self.nametowidget(name)
                if node['type']=='list':self.paint_list(widget,node)
                else:widget.configure(text=self.resolver.editor_label(node),highlightbackground=self.object_border(node),highlightcolor=self.object_border(node),wraplength=max(200,self.winfo_width()-40))
            except tk.TclError:pass

    def paint_list(self,widget,node):
        from tkinter import font
        value=self.resolver.editor_label(node);widget.configure(state='normal');widget.delete('1.0','end');widget.insert('1.0',value);widget.configure(state='disabled')
        width=max(200,self.winfo_width()-55);average=max(1,font.Font(font=self.cget('font')).measure('0'))
        columns=max(15,int(width/average));height=sum(max(1,(len(line)+columns-1)//columns) for line in value.split('\n'))
        widget.configure(width=columns,height=max(1,height),highlightbackground=self.object_border(node),highlightcolor=self.object_border(node))

    def size_list(self,widget):
        lines=widget.count('1.0','end-1c','displaylines') or (0,)
        height=int(lines[0])+1
        if int(widget.cget('height'))!=height:widget.configure(height=height)


class ComposerWindow(UnifiedLibrary,tk.Toplevel):
    def __init__(self,app,doc,path,on_close=None,*,embedded_parent=None):
        if embedded_parent is None:super().__init__(app)
        else:ttk.Frame.__init__(self,embedded_parent)
        self.embedded=embedded_parent is not None
        self.app=app;self.registry=app.registry;self.trust_id=doc['trust_id'];self.path=Path(path)
        self.doc=model.validate(doc);self.resolver=model.Resolver(self.registry,self.trust_id);self.child_editor=None;self.close_callback=on_close
        self.preview_window=None;self.list_editor=None;self.reference_choice=None
        self._closing=False
        if not self.embedded:self.title('TrustLedger — FICTIONAL Smart Composer · '+model.BUILD_ID);self.geometry('1120x780');self.minsize(700,460)
        self.pending=None;self.saved=model.read_draft(path) if Path(path).exists() else deepcopy(doc)
        bar=ttk.Frame(self,padding=4 if self.embedded else 8);bar.pack(fill='x')
        for label,callback in ((('Preview',self.preview),) if self.embedded else (('Preview',self.preview),('Save',self.save))):
            ttk.Button(bar,text=label,command=callback).pack(side='left',padx=3)
        self.show_library=tk.BooleanVar(value=True);ttk.Checkbutton(bar,text='Record Library',variable=self.show_library,command=self.toggle_library).pack(side='right')
        heading=ttk.Frame(self,padding=(10,0))
        if not self.embedded:heading.pack(fill='x')
        ttk.Label(heading,text='Title').pack(side='left')
        self.title_value=tk.StringVar(value=doc['title']);ttk.Entry(heading,textvariable=self.title_value).pack(side='left',fill='x',expand=True,padx=8)
        ttk.Label(heading,text=doc['kind']).pack(side='right');self.title_value.trace_add('write',lambda *a:self.changed())
        self.panes=ttk.Panedwindow(self,orient='horizontal');self.panes.pack(fill='both',expand=True,padx=4 if self.embedded else 10,pady=4 if self.embedded else 8)
        writing=ttk.Frame(self.panes);self.panes.add(writing,weight=4)
        self.text=CompositionText(writing,self.resolver,self.changed,self.edit_object,on_open=self.open_reference,on_select=self.selection_status,font=('TkDefaultFont',12),height=8,padx=18,pady=16)
        self.text.on_member_menu=self.member_menu;self.text.on_member_open=self.member_open;self.text.on_member_remove=self.remove_clicked_member
        scroll=ttk.Scrollbar(writing,command=self.text.yview);scroll.pack(side='right',fill='y');self.text.configure(yscrollcommand=scroll.set);self.text.pack(fill='both',expand=True)
        self.text.load(doc['nodes'],reset=True);self.text.bind('<Configure>',lambda e:self.text.refresh_references(),add='+')
        from foundation_rebuild.ui import OrganizationHint
        self.history_icons=[history_icon(self,redo,color) for redo in (False,True) for color in ('#245f9b','#929292')]
        self.undo_button=ttk.Button(bar,text='Undo',image=(self.history_icons[0],'disabled',self.history_icons[1]),command=self.text.undo);self.undo_button.pack(side='left',padx=3)
        self.redo_button=ttk.Button(bar,text='Redo',image=(self.history_icons[2],'disabled',self.history_icons[3]),command=self.text.redo);self.redo_button.pack(side='left',padx=3)
        mac=self.tk.call('tk','windowingsystem')=='aqua'
        self.history_hints=[OrganizationHint(self.undo_button,'Undo ('+('Command+Z' if mac else 'Ctrl+Z')+')'),OrganizationHint(self.redo_button,'Redo ('+('Command+Shift+Z' if mac else 'Ctrl+Y / Ctrl+Shift+Z')+')')]
        self.text.on_history=self.history_buttons;self.history_buttons()
        self.library=ttk.Frame(self.panes,padding=8);self.panes.add(self.library,weight=1)
        self.build_library()
        self.text.after_restore=self.restore_selection
        self.text.bind('<ButtonRelease-1>',lambda e:self.narrative_destination(),add='+')
        self.status=tk.StringVar(value='Double-click a reference to open its record. Right-click or Alt+Enter for actions.');ttk.Label(self,textvariable=self.status,wraplength=1000,padding=(4,2) if self.embedded else 8).pack(fill='x')
        for key in ('<Control-s>','<Command-s>'):self.bind(key,lambda e:self.save())
        for key in ('<Control-r>','<Command-r>'):self.bind(key,lambda e:self.insert_record())
        self.bind('<FocusIn>',self.refresh_on_focus,add='+')
        if not self.embedded:self.protocol('WM_DELETE_WINDOW',self.close)
        self.refresh_library();self.text.focus_set()

    def window_owner(self):return self.winfo_toplevel() if self.embedded else self

    def narrative_destination(self):
        node=self.text.nodes('insert','insert+1c')
        if not node or node[0]['type']=='text':self.destination.set('Document at cursor');self.update_format_choices()

    def restore_selection(self):
        node=self.text.nodes('insert','insert+1c')
        if node and node[0]['type']=='list':self.selection_status(node[0])
        else:self.narrative_destination()

    def history_buttons(self):
        self.undo_button.configure(state='normal' if self.text.history else 'disabled')
        self.redo_button.configure(state='normal' if self.text.future else 'disabled')

    def own_dialog(self,dialog):
        dialog.composer_owned=self.embedded or self.grab_current() is self
        if dialog.composer_owned:
            owner=self.window_owner()
            if dialog is owner or getattr(dialog,'record_return_owner',None) is owner:return dialog
            dialog.transient(owner)
            if getattr(dialog,'composer_return_owner',None) is owner:return dialog
            dialog.composer_return_owner=owner
            def returned(event):
                if event.widget is dialog and not self._closing and owner.winfo_exists() and not getattr(owner,'_destroying',False) and self.grab_current() in (None,dialog,owner):
                    owner.grab_set();self.text.focus_set()
            dialog.bind('<Destroy>',returned,add='+')
        return dialog


    def current(self):return model.validate({**self.doc,'title':self.title_value.get(),'nodes':self.text.nodes()})

    def changed(self):
        if self._closing:return
        if self.pending is None:self.pending=self.after_idle(self.checkpoint)

    def destroy(self):
        self._closing=True
        if getattr(self,'pending',None) is not None:self.after_cancel(self.pending);self.pending=None
        super().destroy()

    def checkpoint(self):
        self.pending=None
        try:model.write_draft(self.path.with_suffix('.working.json'),self.current())
        except (OSError,ValueError) as exc:self.status.set('Draft recovery write failed: '+str(exc))

    def save(self):
        try:
            doc=self.current();model.write_draft(self.path,doc);self.saved=deepcopy(doc);self.checkpoint();self.status.set('Draft saved — '+str(self.path))
        except (OSError,ValueError) as exc:self.status.set(str(exc))
        return 'break'

    def toggle_library(self):
        if self.show_library.get():self.panes.add(self.library,weight=1)
        else:self.panes.forget(self.library)



    def selection_changed(self,event=None):
        if self.refreshing_library:return
        self.selection.sync(self.library_rows,self.records.selection(),self.selection_range);self.selection_range=False;self.selection_summary()

    def selection_gesture(self,event):self.selection_range=bool(event.state & 1)


    def clear_selection(self):
        self.selection.clear();self.records.selection_remove(*self.records.selection());self.selection_summary()

    def selected_records(self):return [deepcopy(self.selection.nodes[key]) for key in self.selection.keys]


    def record_context(self,event):
        key=self.records.identify_row(event.y) if event.type==tk.EventType.ButtonPress else self.records.focus()
        row=next((r for r in self.library_rows if r['key']==key),None)
        if not row:return
        menu=tk.Menu(self,tearoff=False);menu.add_command(label='Edit Record',command=lambda:self.edit_source(row['node']))
        try:menu.tk_popup(event.x_root,event.y_root)
        finally:menu.grab_release()
        return 'break'

    def edit_source(self,node):
        from foundation_rebuild.ui import existing_record_form,focus_window
        if node['kind'] in ('minute','resolution','exhibit','relationship','schedule'):
            from foundation_rebuild.relationships_ui import open_target
            child=open_target(self.app,(node['kind'],node['id']))
            if child:
                self.own_dialog(child)
                if child.composer_owned:child.grab_set()
                child.bind('<Destroy>',lambda e:self.refresh_on_focus() if e.widget is child and not self._closing and self.winfo_exists() else None,add='+')
            return child
        previous=existing_record_form(self.app,node['kind'],node['id'])
        if previous:return focus_window(previous,record_navigation=True)
        self.app.select_trust(self.trust_id)
        if node['kind']=='identity':
            from foundation_rebuild.ui import RecordEditor
            appointments=node.get('relationship_ids',[])
            child=RecordEditor(self.app,self.registry.get(node['id']),relationships=True,select_relationship=appointments[0] if len(appointments)==1 else None,owner=self.window_owner())
        elif node['kind']=='minute':
            from foundation_rebuild.minutes_ui import MinuteEditor
            child=MinuteEditor(self.app,node['id'],owner=self.window_owner(),trust_id=self.trust_id)
        elif node['kind']=='schedule':
            from foundation_rebuild.runtime_paths import development_composer_enabled
            if development_composer_enabled(self.registry):
                from foundation_rebuild.demo_schedule_composer import open_composer
                child=self.own_dialog(open_composer(self.app,node['id']))
                if child.composer_owned:child.grab_set()
                return child
            from foundation_rebuild.schedules_ui import ScheduleDefinition
            previous=existing_form(self.app,'ScheduleDefinition',lambda w:w.row and w.row['id']==node['id'])
            return focus_window(previous) if previous else ScheduleDefinition(self.app.schedules_panel,self.registry.schedule(node['id']))
        elif node['kind']=='participant':
            from contextlib import closing
            with closing(self.registry.connect()) as db:row=db.execute('SELECT entity_id FROM minute_participants WHERE id=?',(node['id'],)).fetchone()
            return self.edit_source(model.reference('identity',row[0])) if row else None
        elif node['kind']=='exhibit':
            from foundation_rebuild.exhibits_ui import ExhibitEditor
            child=ExhibitEditor(self.app.exhibits_panel,self.registry.get_exhibit(self.trust_id,node['id']),owner=self.window_owner())
        else:
            from foundation_rebuild.exhibits_ui import navigate
            return navigate(self.app,self.trust_id,node['kind'],node['id'])
        child.bind('<Destroy>',lambda e:self.refresh_library() if e.widget is child and not self._closing and self.winfo_exists() else None,add='+')
        return child

    def open_reference(self,node):
        """Navigate by permanent ID, retaining the document's insertion anchor."""
        self.text.mark_set('source_return',self.text.index('insert'));self.text.mark_gravity('source_return','left')
        try:
            if self.resolver.resolve(node).startswith(('[Missing ','[Unavailable ')):
                self.status.set(self.resolver.resolve(node));return None
            if node['kind']=='relationship':
                row=self.registry.get(node['id'])
                child=self.edit_source({**model.reference('identity',row['target_id']),'relationship_ids':[row['id']]})
            elif node['kind']=='resolution':
                from contextlib import closing
                with closing(self.registry.connect()) as db:row=db.execute('SELECT minute_id FROM minute_resolutions WHERE id=?',(node['id'],)).fetchone()
                parent=self.edit_source(model.reference('minute',row[0]))
                index=next(i for i,r in enumerate(parent.resolutions) if r['id']==node['id'])
                child=parent.open_resolutions(index)
            else:child=self.edit_source(node)
            if child and str(self) not in getattr(child,'composer_returns',set()):
                if not hasattr(child,'composer_returns'):child.composer_returns=set()
                child.composer_returns.add(str(self))
                def returned(event):
                    if event.widget is child and not self._closing:
                        self.text.mark_set('insert','source_return')
                        if self.grab_current() in (None,self.window_owner()):self.text.focus_set()
                        self.refresh_on_focus()
                child.bind('<Destroy>',returned,add='+')
            return child
        except (ValueError,KeyError) as exc:self.status.set(str(exc));return None



    def toggle_if_hidden(self):
        if str(self.library) not in self.panes.panes():self.panes.add(self.library,weight=1)




    def edit_object(self,index):
        nodes=self.text.nodes(index,index+'+1c')
        if not nodes or nodes[0]['type']=='text':return
        node=nodes[0]
        menu=tk.Menu(self,tearoff=False)
        members=self.resolver.parts(node)[1]
        if node['type']=='list':
            menu.add_command(label=self.resolver.list_label(node),state='disabled')
            open_menu=tk.Menu(menu,tearoff=False)
            for start,end,ref in members:open_menu.add_command(label=self.resolver.resolve(ref),command=lambda r=deepcopy(ref):self.open_reference(r))
            menu.add_cascade(label='Open Member',menu=open_menu,state='normal' if members else 'disabled')
        else:menu.add_command(label='Open Record',command=lambda:self.open_reference(node))
        if node['type']=='list':
            for mode in model.PRESENTATIONS:menu.add_command(label='Presentation: '+mode,command=lambda m=mode:self.text.replace_object(index,[{**node,'presentation':m}]))
            # List membership and formatting are edited in the unified Record Library.
        else:
            for display in self.resolver.display_choices(node):menu.add_command(label='Display As: '+display,command=lambda d=display:self.text.replace_object(index,[{**node,'display':d}]))
            menu.add_command(label='Replace with selected library record',command=lambda:self.text.replace_object(index,self.selected_records()[:1]) if self.selected_records() else self.status.set('Select the replacement in the Record Library first.'))
        if not node.get('minute_section'):
            menu.add_command(label='Convert to Text',command=lambda:self.text.replace_object(index,[model.text(self.resolver.render_node(node))]))
        menu.add_command(label='Remove',command=lambda:self.text.replace_object(index,[]))
        box=self.text.bbox(index) or (0,0,0,0)
        try:menu.tk_popup(self.text.winfo_rootx()+box[0],self.text.winfo_rooty()+box[1]+box[3])
        finally:menu.grab_release()

    def preview_document(self):return self.current()

    def preview(self):
        from foundation_rebuild.ui import focus_window
        self.text.refresh_references();doc=self.preview_document()
        dialog=getattr(self,'preview_window',None)
        if dialog is None or not dialog.winfo_exists():
            dialog=tk.Toplevel(self);dialog.geometry('850x700');self.preview_window=dialog
            self.own_dialog(dialog)
            toolbar=ttk.Frame(dialog,padding=8);toolbar.pack(fill='x')
            def export():
                current=getattr(self,'printable_document',self.preview_document)();target=self.path.with_suffix('.html');model.export_html(target,current,self.resolver)
                self.status.set('Printable HTML exported — '+str(target))
                from foundation_rebuild.platform_support import open_document
                # Coalesce rapid requests, while allowing a later updated export.
                signature=model.validate(current)
                if getattr(dialog,'last_export',None)==signature and dialog.export_pending:return
                dialog.last_export=deepcopy(signature);dialog.export_pending=True
                dialog.export_job=dialog.after(750,lambda:setattr(dialog,'export_pending',False))
                try:open_document(target)
                except OSError as exc:self.status.set(str(exc))
            dialog.export_pending=False;dialog.export_job=None
            ttk.Button(toolbar,text='Open Printable Export',command=export).pack(side='left')
            area=tk.Text(dialog,wrap='word',font=('TkDefaultFont',12),padx=24,pady=24);scroll=ttk.Scrollbar(dialog,command=area.yview);scroll.pack(side='right',fill='y');area.configure(yscrollcommand=scroll.set);area.pack(fill='both',expand=True)
            dialog.preview_text=area
            def closed(event):
                if event.widget is dialog:
                    if dialog.export_job is not None:dialog.after_cancel(dialog.export_job);dialog.export_job=None
                    if getattr(self,'preview_window',None) is dialog:self.preview_window=None
            dialog.bind('<Destroy>',closed,add='+')
        dialog.title('Preview — '+doc['title']);area=dialog.preview_text;position=area.yview()[0]
        area.configure(state='normal');area.delete('1.0','end')
        for tag in area.tag_names():
            if tag.startswith('record-link-'):area.tag_delete(tag)
        link_index=0
        for node in doc['nodes']:
            value,members,colors=self.resolver.rich_parts(node);base=area.index('end-1c');area.insert('end-1c',value)
            for start,end,reference in members:
                tag='record-link-'+str(link_index);link_index+=1
                area.tag_add(tag,base+'+'+str(start)+'c',base+'+'+str(end)+'c');area.tag_configure(tag,underline=True)
                area.tag_bind(tag,'<Enter>',lambda e:area.configure(cursor='hand2'));area.tag_bind(tag,'<Leave>',lambda e:area.configure(cursor='xterm'))
                area.tag_bind(tag,'<Button-1>',lambda e,ref=deepcopy(reference):self.follow_preview_reference(dialog,ref))
            for start,end,color in colors:
                area.tag_add(color,base+'+'+str(start)+'c',base+'+'+str(end)+'c');area.tag_configure(color,foreground=color)
        area.configure(state='disabled');area.yview_moveto(position);focus_window(dialog)
        if getattr(dialog,'composer_owned',False):dialog.grab_set();dialog.focus_set()
        return dialog

    def follow_preview_reference(self,dialog,reference):
        # A transient Preview otherwise stays above its parent editor even after
        # the correct source has been selected. Retain it for reuse, but reveal
        # the editing context and transfer the existing modal grab deliberately.
        from foundation_rebuild.ui import focus_window
        if self.grab_current() is dialog:dialog.grab_release()
        dialog.withdraw();owner=self.window_owner()
        if getattr(dialog,'composer_owned',False):owner.grab_set()
        focus_window(owner)
        return self.open_reference(reference)

    def refresh_on_focus(self,event=None):
        if hasattr(self,'text'):self.text.refresh_references()
        if hasattr(self,'classification_insert'):self.refresh_classification()
        if hasattr(self,'insert_button'):self.refresh_library()

    def new_record(self,kind):
        if self.child_editor is not None and self.child_editor.winfo_exists():
            from foundation_rebuild.ui import focus_window
            return focus_window(self.child_editor)
        self.text.mark_set('child_insert',self.text.index('insert'));self.text.mark_gravity('child_insert','left')
        self.app.select_trust(self.trust_id)
        if kind=='minute':
            from foundation_rebuild.minutes_ui import MinuteEditor
            child=MinuteEditor(self.app,owner=self.window_owner(),trust_id=self.trust_id);target='minute'
        elif kind=='exhibit':
            from foundation_rebuild.exhibits_ui import ExhibitEditor
            child=ExhibitEditor(self.app.exhibits_panel,owner=self.window_owner(),trust_id=self.trust_id);target='exhibit'
        else:
            from foundation_rebuild.ui import RecordEditor
            child=RecordEditor(self.app,kind=kind,owner=self.window_owner());child.trust_id=self.trust_id;target='identity'
        self.child_editor=child
        child.bind('<Destroy>',lambda event:setattr(self,'child_editor',None) if event.widget is child and self.child_editor is child else None,add='+')
        # Flexible input is confined to editors launched by this prototype.
        # The standard editors still enforce their existing required fields.
        child.update_idletasks()
        original_save=child.save
        def save_child():
            try:
                normalized={name:model.normalize_date(var.get()) for name,var in child.vars.items() if name.endswith('_date')}
            except ValueError as exc:child.status.set(str(exc));return None
            for name,value in normalized.items():child.vars[name].set(value)
            return original_save()
        child.save=save_child;child.save_button.configure(command=save_child)
        ttk.Label(child.body,text='Saved separately in the registry. Canceling the composition does not remove this record.',wraplength=500).pack(fill='x',before=child.body.winfo_children()[0])
        def saved(key):
            self.text.mark_set('insert','child_insert');added=self.add_to_destination([model.reference(target,key)]);self.refresh_library();self.status.set('Record saved separately and added to the selected destination.' if added is not False else 'Record saved separately. Select the document or a custom list to insert this type of record.')
            # MinuteEditor finishes updating its controls after its callback.
            # Other standard editors already close themselves on successful Save.
            if kind=='minute':child.after_idle(lambda:child.destroy() if child.winfo_exists() else None)
        child.created_callback=saved
        return child

    def close(self):
        if self.current()!=self.saved:
            answer=messagebox.askyesnocancel('Close Composer','Save this composition draft?',parent=self)
            if answer is None:return
            if answer:
                self.save()
                if self.current()!=self.saved:return
            else:model.write_draft(self.path.with_suffix('.working.json'),self.saved)
        if self.pending is not None:self.after_cancel(self.pending);self.pending=None
        if self.close_callback:self.close_callback()
        self.destroy()
