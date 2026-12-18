# SPDX-License-Identifier: MPL-2.0
"""Reusable asynchronous read-only preview; no database or original-file writes."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import tkinter as tk
from tkinter import ttk
from .exhibits import file_path

RENDER_TIMEOUT=20


class RenderJob:
    def __init__(self,path,page,zoom,width):
        self.temp=tempfile.TemporaryDirectory(prefix='trustledger-preview-');self.output=Path(self.temp.name)/'preview.png';self.started=time.monotonic();self.metadata_file=Path(self.temp.name)/'result.json' if getattr(sys,'frozen',False) else None
        arguments=[str(path),str(self.output),str(page),zoom,str(width)]
        command=[sys.executable,'--preview-worker',*arguments,str(self.metadata_file)] if self.metadata_file else [sys.executable,'-B','-m','foundation_rebuild.preview_render',*arguments]
        try:
            self.process=subprocess.Popen(command,
                cwd=Path(__file__).resolve().parent.parent,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        except BaseException:self.temp.cleanup();raise

    def close(self):
        try:
            if self.process.poll() is None:self.process.kill();self.process.wait(timeout=2)
            self.process.stdout.close()
        finally:self.temp.cleanup()


class DocumentPreview(ttk.Frame):
    def __init__(self,parent,on_location=None,on_record_step=None):
        super().__init__(parent,padding=6);self.photo=None;self.path=None;self.signature=None;self.job=None;self.poll_id=None;self.resize_id=None;self.page=0;self.pages=0;self.kind=None;self.metadata='';self.last_width=0
        self.filename=tk.StringVar();self.filename_label=ttk.Label(self,textvariable=self.filename,font=('Segoe UI',11,'bold'),wraplength=460,justify='left');self.filename_label.pack(fill='x')
        self.integrity=tk.StringVar();self.integrity_label=ttk.Label(self,textvariable=self.integrity,wraplength=460,justify='left',takefocus=True);self.integrity_label.pack(fill='x',pady=(2,3))
        from .ui import OrganizationHint
        from .help_content import HINTS
        self.integrity_hint=OrganizationHint(self.integrity_label,HINTS['integrity'])
        self.location=tk.StringVar();self.location_entry=ttk.Entry(self,textvariable=self.location,state='readonly');self.location_entry.pack(fill='x',pady=(3,5))
        self.path_button=ttk.Button(self,text='View / Copy Full Path',command=self.view_path);self.path_button.pack(anchor='w',pady=(0,5))
        if on_location:self.location_entry.bind('<Double-1>',lambda e:on_location())
        self.details=tk.StringVar();self.details_label=ttk.Label(self,textvariable=self.details,wraplength=460,justify='left');self.details_label.pack(fill='x')
        self.toolbar=ttk.Frame(self);self.toolbar.pack(fill='x',pady=(0,5))
        self.record_index=-1;self.record_total=0;self.record_position=tk.StringVar()
        if on_record_step:
            self.exhibit_previous=ttk.Button(self.toolbar,text='‹',width=3,command=lambda:on_record_step(-1));self.exhibit_previous.pack(side='left')
            ttk.Label(self.toolbar,text='Exhibit').pack(side='left',padx=4)
            ttk.Label(self.toolbar,textvariable=self.record_position).pack(side='left')
            self.exhibit_next=ttk.Button(self.toolbar,text='›',width=3,command=lambda:on_record_step(1));self.exhibit_next.pack(side='left',padx=4)
        self.pdf_toolbar=ttk.Frame(self);self.pdf_toolbar.pack(fill='x',after=self.toolbar,pady=(0,4))
        ttk.Label(self.pdf_toolbar,text='PDF page').pack(side='left',padx=(0,4))
        self.previous_button=ttk.Button(self.pdf_toolbar,text='‹',width=3,command=lambda:self.turn_page(-1));self.previous_button.pack(side='left')
        self.page_value=tk.StringVar(value='');self.page_entry=ttk.Entry(self.pdf_toolbar,textvariable=self.page_value,width=4);self.page_entry.pack(side='left',padx=3);self.page_entry.bind('<Return>',lambda e:self.go_page())
        self.page_count=tk.StringVar();ttk.Label(self.pdf_toolbar,textvariable=self.page_count).pack(side='left')
        self.next_button=ttk.Button(self.pdf_toolbar,text='›',width=3,command=lambda:self.turn_page(1));self.next_button.pack(side='left',padx=3)
        self.zoom=tk.StringVar(value='Fit Width');self.zoom_control=ttk.Combobox(self.toolbar,textvariable=self.zoom,values=('Fit Width','25%','50%','75%','100%','125%','150%','200%'),width=10,state='readonly');self.zoom_control.pack(side='right');self.zoom_control.bind('<<ComboboxSelected>>',lambda e:self.render())
        canvas_area=ttk.Frame(self);self.canvas_area=canvas_area;canvas_area.pack(fill='both',expand=True)
        self.canvas=tk.Canvas(canvas_area,background='#e7e7e7',highlightthickness=0,height=1)
        scroll=ttk.Scrollbar(canvas_area,command=self.canvas.yview);scroll.pack(side='right',fill='y')
        horizontal=ttk.Scrollbar(canvas_area,orient='horizontal',command=self.canvas.xview);horizontal.pack(side='bottom',fill='x')
        self.canvas.pack(fill='both',expand=True);self.canvas.configure(yscrollcommand=scroll.set,xscrollcommand=horizontal.set)
        self.canvas.bind('<MouseWheel>',self.wheel);self.canvas.bind('<Button-4>',lambda e:self.canvas.yview_scroll(-3,'units'));self.canvas.bind('<Button-5>',lambda e:self.canvas.yview_scroll(3,'units'));self.canvas.bind('<Configure>',self.resized)
        self.bind('<Destroy>',self.destroyed,add='+');self.clear()

    def set_integrity(self,status):
        label='Checksum Matches' if status=='Verified' else 'Checksum Mismatch' if status and status.startswith('Modified') else 'Checksum Unavailable'
        detail=(' — '+status) if status and status not in ('Verified',) and not status.startswith('Modified') else ''
        self.integrity.set('File Integrity: '+label+detail if status else '')
        color='#19733b' if status=='Verified' else '#982b24' if status and status.startswith(('Missing','File Missing','Link Unavailable','Modified')) else '#444444'
        self.integrity_label.configure(foreground=color)

    def view_path(self):
        path=self.location.get()
        if not path:return
        from .ui import Form
        class PathWindow(Form):
            def save(self):self.destroy()
        window=PathWindow(self.winfo_toplevel(),'Full Exhibit Path',owner=self.winfo_toplevel())
        window.save_button.pack_forget()
        text=tk.Text(window.body,wrap='char',width=75,height=max(4,min(12,len(path)//70+2)))
        text.pack(fill='both',expand=True);text.insert('1.0',path);text.configure(state='disabled')
        def copy():
            window.clipboard_clear();window.clipboard_append(path)
            window.status_label.configure(foreground='#19733b');window.status.set('Path copied.')
        ttk.Button(window.body,text='Copy Path',command=copy).pack(anchor='e',pady=6)
        for button in window.save_button.master.winfo_children():
            if isinstance(button,ttk.Button) and button.cget('text')=='Cancel':button.configure(text='Close')
        return window

    def wheel(self,event):
        if event.delta:self.canvas.yview_scroll(-3 if event.delta>0 else 3,'units')
        return 'break'

    def resized(self,event):
        self.details_label.configure(wraplength=max(180,event.width))
        self.filename_label.configure(wraplength=max(180,event.width));self.integrity_label.configure(wraplength=max(180,event.width))
        if abs(event.width-self.last_width)<5:return
        self.last_width=event.width
        if self.resize_id:self.after_cancel(self.resize_id)
        self.resize_id=self.after(300,self.refit)

    def refit(self):
        self.resize_id=None
        if self.path and self.kind in ('pdf','image') and self.zoom.get()=='Fit Width':self.render()

    def destroyed(self,event):
        if event.widget is not self:return
        if self.resize_id:
            try:self.after_cancel(self.resize_id)
            except tk.TclError:pass
        self.cancel_job()

    def cancel_job(self):
        if self.poll_id:
            self.after_cancel(self.poll_id);self.poll_id=None
        if self.job:self.job.close();self.job=None

    def buttons(self,busy=False):
        if self.kind=='pdf':self.pdf_toolbar.pack(fill='x',after=self.toolbar,pady=(0,4))
        else:self.pdf_toolbar.pack_forget()
        self.set_record_navigation(self.record_index,self.record_total)
        pdf=self.kind=='pdf' and self.pages>0 and not busy
        self.previous_button.configure(state='normal' if pdf and self.page>0 else 'disabled');self.next_button.configure(state='normal' if pdf and self.page+1<self.pages else 'disabled');self.page_entry.configure(state='normal' if pdf else 'disabled')
        self.zoom_control.configure(state='readonly' if self.kind in ('image','pdf') and not busy else 'disabled')
        self.page_value.set(str(self.page+1) if self.kind=='pdf' and self.pages else '');self.page_count.set('of '+str(self.pages) if self.kind=='pdf' and self.pages else '')

    def set_record_navigation(self,index,total):
        self.record_index=index;self.record_total=total
        self.record_position.set(str(index+1)+' of '+str(total) if index>=0 else '— of '+str(total))
        if hasattr(self,'exhibit_previous'):
            self.exhibit_previous.configure(state='normal' if index>0 else 'disabled')
            self.exhibit_next.configure(state='normal' if total and index+1<total else 'disabled')

    def clear(self):
        self.cancel_job();self.photo=None;self.path=None;self.signature=None;self.page=0;self.pages=0;self.kind=None;self.metadata='';self.canvas.delete('all');self.details.set('Select an Exhibit to preview it.');self.location.set('');self.canvas.configure(scrollregion=(0,0,0,0));self.buttons()
        self.filename.set('');self.set_integrity(None)
        self.path_button.configure(state='disabled')

    def show_file(self,path,metadata='',integrity=None):
        path=Path(path)
        try:
            stat=file_path(path).stat();signature=(stat.st_size,stat.st_mtime_ns)
        except OSError:signature=None
        if self.path==path and self.metadata==metadata and self.signature==signature:self.set_integrity(integrity);return
        self.clear();self.path=path;self.signature=signature;self.metadata=metadata;self.location.set(str(path));self.details.set(metadata)
        self.path_button.configure(state='normal')
        self.filename.set(path.name);self.set_integrity(integrity)
        if not file_path(path).is_file():self.details.set(metadata+'\nManaged file is missing.');return
        self.zoom.set('Fit Width')
        if path.suffix.lower() in ('.png','.jpg','.jpeg','.pdf'):
            self.kind='pdf' if path.suffix.lower()=='.pdf' else 'image';self.render()
        elif path.suffix.lower()=='.txt':
            try:
                with file_path(path).open('r',encoding='utf-8',errors='replace') as stream:text=stream.read(30000)
                self.canvas.create_text(12,12,anchor='nw',text=text,width=620);self.canvas.configure(scrollregion=self.canvas.bbox('all'))
            except OSError:self.details.set(metadata+'\nThis file could not be read. Use Open File.')
        else:self.details.set(metadata+'\nNo inline preview is available for this format. Use Open File.')

    def render(self):
        if not self.path or self.kind not in ('pdf','image'):return
        self.cancel_job();self.photo=None;self.canvas.delete('all');self.canvas.configure(scrollregion=(0,0,0,0));self.buttons(busy=True);self.details.set(self.metadata+'\nLoading preview…')
        try:self.job=RenderJob(self.path,self.page,self.zoom.get(),max(200,self.canvas.winfo_width()-24))
        except (OSError,ValueError) as exc:self.details.set(self.metadata+'\nPreview unavailable: '+str(exc)+'. Use Open File.');self.buttons();return
        self.poll_id=self.after(60,self.poll)

    def poll(self):
        self.poll_id=None;job=self.job
        if job is None:return
        if job.process.poll() is None:
            if time.monotonic()-job.started>RENDER_TIMEOUT:
                self.cancel_job();self.details.set(self.metadata+'\nPreview exceeded the 20-second limit. Use Open File.');self.buttons();return
            self.poll_id=self.after(60,self.poll);return
        try:
            if job.process.returncode:raise ValueError('The preview renderer could not read this document. Use Open File.')
            result=json.loads(job.metadata_file.read_text(encoding='utf-8') if getattr(job,'metadata_file',None) else job.process.stdout.read())
            if 'error' in result:raise ValueError(result['error'])
            from PIL import Image,ImageTk
            with Image.open(job.output) as image:self.photo=ImageTk.PhotoImage(image,master=self)
            self.kind=result['kind'];self.pages=result['pages'];self.page=result['page'];self.canvas.delete('all');self.canvas.create_image(0,0,anchor='nw',image=self.photo);self.canvas.configure(scrollregion=self.canvas.bbox('all'));self.canvas.yview_moveto(0);self.canvas.xview_moveto(0)
            self.details.set(self.metadata+('\nDisplay scale limited for this large page.' if result['limited'] else ''))
        except Exception as exc:
            self.photo=None;self.canvas.delete('all');self.canvas.configure(scrollregion=(0,0,0,0));self.details.set(self.metadata+'\nPreview unavailable: '+str(exc)+'\nOpen File remains available.')
        finally:self.job=None;job.close();self.buttons()

    def turn_page(self,step):
        if 0<=self.page+step<self.pages:self.page+=step;self.render()

    def go_page(self):
        try:page=int(self.page_value.get())-1
        except ValueError:page=-1
        if not 0<=page<self.pages:self.details.set(self.metadata+'\nEnter a page from 1 to '+str(self.pages)+'.');self.page_value.set(str(self.page+1));return
        self.page=page;self.render()
