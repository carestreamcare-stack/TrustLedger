# SPDX-License-Identifier: MPL-2.0
"""Shared full-document reading preview; exported files retain print pagination."""
from io import BytesIO
import zipfile,xml.etree.ElementTree as E
import tkinter as tk
from tkinter import ttk

W='{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


def minute_blocks(data):
    with zipfile.ZipFile(BytesIO(data)) as package:
        root=E.fromstring(package.read('word/document.xml'))
        images=[package.read(name) for name in package.namelist() if name.startswith('word/media/minute-crest.')]
    blocks=[]
    if images:blocks.append(dict(kind='image',text='Selected trust crest',image=images[0]))
    for p in root.findall('.//'+W+'body/'+W+'p'):
        text='';spans=[]
        for run in p.findall(W+'r'):
            start=len(text)
            for node in run:
                if node.tag==W+'t':text+=node.text or ''
                elif node.tag==W+'br':text+='\n'
                elif node.tag==W+'tab':text+='\t'
            color=run.find(W+'rPr/'+W+'color')
            if color is not None and color.get(W+'val') in ('19733B','982B24'):
                spans.append((start,len(text),'#'+color.get(W+'val')))
        style=p.find(W+'pPr/'+W+'pStyle');style=style.get(W+'val') if style is not None else ''
        if text:blocks.append(dict(text=text,spans=spans,kind='heading' if style=='Heading2' else 'title' if style=='Heading1' else 'body'))
    return blocks


class GeneratedPreview(ttk.Frame):
    def __init__(self,parent,title):
        super().__init__(parent,padding=6)
        ttk.Label(self,text=title,font=('Segoe UI',11,'bold')).pack(fill='x')
        ttk.Label(self,text='Reading preview · Export a document to view its page layout.',wraplength=420).pack(fill='x',pady=(2,5))
        bar=ttk.Frame(self);bar.pack(fill='x')
        self.sections=[];self.selection=tk.StringVar()
        ttk.Button(bar,text='‹',width=3,command=lambda:self.navigate(-1)).pack(side='left')
        self.choice=ttk.Combobox(bar,textvariable=self.selection,state='readonly');self.choice.pack(side='left',fill='x',expand=True,padx=4)
        self.choice.bind('<<ComboboxSelected>>',lambda e:self.jump())
        ttk.Button(bar,text='›',width=3,command=lambda:self.navigate(1)).pack(side='left')
        area=ttk.Frame(self);area.pack(fill='both',expand=True,pady=(5,0))
        self.text=tk.Text(area,wrap='word',font=('Calibri',11),padx=16,pady=12,state='disabled',height=1,undo=False)
        scroll=ttk.Scrollbar(area,command=self.text.yview);scroll.pack(side='right',fill='y');self.text.pack(fill='both',expand=True);self.text.configure(yscrollcommand=scroll.set)
        self.text.tag_configure('heading',font=('Calibri',13,'bold'),foreground='#183c54',spacing1=14,spacing3=6)
        self.text.tag_configure('title',font=('Calibri',12,'bold'),justify='center',spacing3=8)
        self.text.tag_configure('#19733B',foreground='#19733b');self.text.tag_configure('#982B24',foreground='#982b24')
        self.text.tag_configure('#19733b',foreground='#19733b');self.text.tag_configure('#982b24',foreground='#982b24')
        self.signature=None

    def show_blocks(self,blocks):
        signature=repr(blocks)
        if signature==self.signature:return
        self.signature=signature;position=self.text.yview()[0];self.text.configure(state='normal');self.text.delete('1.0','end');self.sections=[];self.images=[]
        for block in blocks:
            if block.get('image'):
                try:
                    from PIL import Image,ImageTk
                    with Image.open(BytesIO(block['image'])) as image:
                        image.thumbnail((120,120));photo=ImageTk.PhotoImage(image,master=self);self.images.append(photo);self.text.image_create('end',image=photo);self.text.insert('end','\n\n')
                    continue
                except (ImportError,OSError):pass
            start=self.text.index('end-1c');self.text.insert('end',block['text']+'\n\n',(block['kind'],) if block.get('kind') in ('heading','title') else ())
            if block.get('kind')=='heading':self.sections.append((block['text'],start))
            for a,b,color in block.get('spans',[]):self.text.tag_add(color,start+' + '+str(a)+' chars',start+' + '+str(b)+' chars')
        self.text.configure(state='disabled');self.text.yview_moveto(position)
        self.choice.configure(values=[s[0] for s in self.sections]);self.selection.set(self.sections[0][0] if self.sections else '')

    def clear(self,text='Choose a trust to preview its saved document.'):
        self.show_blocks([dict(text=text,kind='body')])

    def jump(self):
        index=self.choice.current()
        if index>=0:self.text.see(self.sections[index][1])

    def navigate(self,step):
        index=self.choice.current()+step
        if 0<=index<len(self.sections):self.choice.current(index);self.jump()
