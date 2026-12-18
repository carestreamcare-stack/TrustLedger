# SPDX-License-Identifier: MPL-2.0
"""One database-derived Minute DOCX; source-derived formatting, no editable master."""
from copy import deepcopy
from datetime import date, datetime
from io import BytesIO
import hashlib
import os
from pathlib import Path
import re
import tempfile
import zipfile
import xml.etree.ElementTree as E
from .minutes import minute_notes, relationship_title, participant_description
from .minute_crest import MinuteCrest

W='http://schemas.openxmlformats.org/wordprocessingml/2006/main'
from .runtime_paths import resource_path
TEMPLATE=resource_path('Minute format.docx')
SOURCE_SHA256='0582438d0d88d6fc2ba0fddeecd82efbc928e8ff89ff907536aeb52db0ca9198'
E.register_namespace('w',W)
def q(name): return '{'+W+'}'+name


def exhibit_reference(exhibits,existing_text=''):
    codes=list(dict.fromkeys(row['number'] for row in exhibits))
    # Do not repeat references already entered manually in the original text.
    codes=[code for code in codes if not re.search(r'\bExhibits?\b[^\n.]*\b'+re.escape(code)+r'\b',existing_text,re.I)]
    if not codes:return ''
    joined=codes[0] if len(codes)==1 else ', '.join(codes[:-1])+' and '+codes[-1]
    return '(See Exhibit'+('s' if len(codes)>1 else '')+' '+joined+')'


def with_exhibits(registry,trust_id,minute,db):
    """Enrich only a generated export; never change stored Minute text/history."""
    minute=deepcopy(minute)
    from .completeness import status
    minute['_color']=status(registry,'minute',minute['id'])[0]
    for person in minute['participants']:
        state=status(registry,'identity',person['entity_id']);person['_color']=state[0] if state else None
        if person.get('represented_id'):
            state=status(registry,'identity',person['represented_id']);person['_represented_color']=state[0] if state else None
    minute['exhibits']=registry.exhibits_for_record(trust_id,'minute',minute['id'],db=db)
    for row in minute['resolutions']:row['exhibits']=registry.exhibits_for_record(trust_id,'resolution',row['id'],db=db)
    for row in [minute,*minute['resolutions']]:
        for exhibit in row['exhibits']:exhibit['_color']=status(registry,'exhibit',exhibit['id'])[0]
    from .runtime_paths import development_composer_enabled
    if development_composer_enabled(registry):
        from .demo_minute_composer import load,body_blocks
        composition=load(registry,trust_id,minute['id'])
        if composition is not None:minute['_composition_blocks']=body_blocks(composition,__import__('composer_prototype.model',fromlist=['Resolver']).Resolver(registry,trust_id))
    return minute


def signature_label(person,trust_name):
    capacity,_,description=relationship_title(person); capacity=capacity.strip()
    # Collapse recorded serving-trustee labels once; retain every other relationship.
    titles=[title.strip() for title in capacity.split(',') if title.strip()]
    trustee=any(re.fullmatch(r'(?:(?:sole|co[- ]?|managing|adverse|acting|joint)\s*)?trustee',title,re.I) for title in titles)
    result=['Trustee of '+trust_name] if trustee else []
    for title in titles:
        if re.fullmatch(r'(?:(?:sole|co[- ]?|managing|adverse|acting|joint)\s*)?trustee',title,re.I): continue
        if title.casefold() not in {value.casefold() for value in result}: result.append(title)
    capacity=', '.join(result)
    result=person['name']+(', '+capacity if capacity else '')+(' — '+description if description else '')
    if person.get('represented_id'):
        org_role=signature_label(dict(name='',capacity=person['represented_capacity']),trust_name).lstrip(', ')
        result+='\nSigning on behalf of '+person['represented_name']+('\n'+org_role if org_role else '')
    return result


def document_bytes(trust,minute,crest=None):
    with zipfile.ZipFile(TEMPLATE) as package:
        parts={info.filename:package.read(info) for info in package.infolist()}
    doc=E.fromstring(parts['word/document.xml']); body=doc.find(q('body'))
    prototypes={p.find(q('r')+'/'+q('t')).text:deepcopy(p) for p in body.findall(q('p'))}
    section=deepcopy(body.find(q('sectPr')))
    for node in list(body): body.remove(node)

    def paragraph(kind,text,keep=False):
        if re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]',text):
            raise ValueError('Minute text contains a character Word cannot display. Remove the invalid control character before exporting.')
        p=deepcopy(prototypes[kind]); props=p.find(q('pPr'))
        if props is None: props=E.Element(q('pPr')); p.insert(0,props)
        if keep: E.SubElement(props,q('keepNext'))
        r=p.find(q('r')); r.remove(r.find(q('t')))
        for i,line in enumerate(text.replace('\r\n','\n').replace('\r','\n').split('\n')):
            if i: E.SubElement(r,q('br'))
            t=E.SubElement(r,q('t'),{'{http://www.w3.org/XML/1998/namespace}space':'preserve'}); t.text=line
        body.append(p)
        return p,props,r

    if crest:
        data,extension,width,height=crest
        part='word/media/minute-crest.'+extension
        parts[part]=data
        rel_ns='http://schemas.openxmlformats.org/package/2006/relationships'
        rels=E.fromstring(parts['word/_rels/document.xml.rels'])
        E.SubElement(rels,'{'+rel_ns+'}Relationship',Id='rIdMinuteCrest',Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/image',Target='media/minute-crest.'+extension)
        parts['word/_rels/document.xml.rels']=E.tostring(rels,encoding='utf-8',xml_declaration=True)
        ct_ns='http://schemas.openxmlformats.org/package/2006/content-types'
        types=E.fromstring(parts['[Content_Types].xml'])
        E.SubElement(types,'{'+ct_ns+'}Default',Extension=extension,ContentType='image/png' if extension=='png' else 'image/jpeg')
        parts['[Content_Types].xml']=E.tostring(types,encoding='utf-8',xml_declaration=True)
        p=E.SubElement(body,q('p')); props=E.SubElement(p,q('pPr'))
        E.SubElement(props,q('keepNext')); E.SubElement(props,q('jc'),{q('val'):'center'})
        factor=min(1143000/width,1143000/height)  # Fit within 1.25 inches, preserve ratio.
        cx=max(1,round(width*factor)); cy=max(1,round(height*factor))
        drawing=E.fromstring(f'''<w:r xmlns:w="{W}" xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="{cx}" cy="{cy}"/><wp:docPr id="1" name="Trust crest" descr="Selected trust crest"/><wp:cNvGraphicFramePr><a:graphicFrameLocks noChangeAspect="1"/></wp:cNvGraphicFramePr><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic><pic:nvPicPr><pic:cNvPr id="0" name="Trust crest"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed="rIdMinuteCrest"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r>''')
        p.append(drawing)
    paragraph('trust',trust['name']+' — MINUTES LOG',True)
    from .document_colors import color_text_node
    def prefix(p,text,color,line=0,start=0):
        nodes=p.findall('.//'+q('t'))
        if color and len(nodes)>line:color_text_node(p,nodes[line],start,len(text),color)
    def references(p,reference,rows):
        # Only an explicitly appended, generated reference suffix is eligible.
        nodes=p.findall('.//'+q('t'));node=nodes[-1];value=node.text or ''
        if not value.endswith(reference):return
        spans=[]
        for exhibit in rows:
            match=re.search(r'(?<![\w-])'+re.escape(exhibit['number'])+r'(?![\w-])',reference)
            if match:spans.append((len(value)-len(reference)+match.start(),len(exhibit['number']),exhibit.get('_color')))
        for start,length,color in sorted(set(spans),reverse=True):
            color_text_node(p,p.findall('.//'+q('t'))[len(nodes)-1],start,length,color)
    p,_,_=paragraph('minute','MINUTES ['+minute['number']+']',True)
    prefix(p,'MINUTES ['+minute['number']+']',minute.get('_color'))
    if minute['is_void']:
        paragraph('section','VOID — This numbered Minute is retired; its number is retained.',True)
        if minute['void_reason'].strip(): paragraph('section','Explanation: '+minute['void_reason'])
    d=date.fromisoformat(minute['action_date'])
    months=('January','February','March','April','May','June','July','August','September','October','November','December')
    paragraph('date',f'Date: {months[d.month-1]} {d.day}, {d.year}',True)
    for key,caption in (('time','Time'),('location','Location'),('subject','Subject')):
        if minute[key].strip(): paragraph(key if key in prototypes else 'section',caption+': '+minute[key])
    if '_composition_blocks' in minute:
        for block in minute['_composition_blocks']:
            kind=block.get('kind','section')
            p,props,_=paragraph(kind if kind in ('signature','resolution') else 'section',block['text'])
            if kind=='signature':
                E.SubElement(props,q('keepLines'));E.SubElement(props,q('spacing'),{q('before'):'160'})
            if kind in ('resolution','list'):
                E.SubElement(props,q('numPr'));E.SubElement(props.find(q('numPr')),q('numId'),{q('val'):'0'})
                E.SubElement(props,q('ind'),{q('left'):'360',q('hanging'):'360'})
            for a,b,color in sorted(block['spans'],reverse=True):
                preceding=block['text'][:a];line=preceding.count('\n');start=len(preceding.rsplit('\n',1)[-1])
                prefix(p,block['text'][a:b],color,line=line,start=start)
    else:
        attendees=[p for p in minute['participants'] if p['kind']=='attendee']
        if attendees:
            paragraph('section','Attendees',True)
            for person in attendees:
                description=participant_description(person)
                p,_,_=paragraph('section',person['name']+(' — '+description if description.strip() else ''))
                prefix(p,person['name'],person.get('_color'))
        if minute['resolutions']:
            paragraph('section','Resolutions',True)
            for resolution in minute['resolutions']:
                status='VOID — ' if resolution['is_void'] or minute['is_void'] else ''
                text=str(resolution['number'])+'.\t'+status+resolution['text']
                reference=exhibit_reference(resolution.get('exhibits',[]),resolution['text'])
                if reference:text+=' '+reference
                if resolution['is_void'] and resolution['void_reason'].strip(): text+='\nExplanation: '+resolution['void_reason']
                p,props,r=paragraph('resolution',text)
                # Literal assigned numbers: Word must never restart or renumber them.
                num=E.SubElement(props,q('numPr')); E.SubElement(num,q('numId'),{q('val'):'0'})
                tabs=E.SubElement(props,q('tabs')); E.SubElement(tabs,q('tab'),{q('val'):'left',q('pos'):'360'})
                E.SubElement(props,q('ind'),{q('left'):'360',q('hanging'):'360'})
                # A tab is an OOXML element, not a literal tab in w:t.
                first=r.find(q('t')); label,content=first.text.split('\t',1); first.text=label
                at=list(r).index(first)+1; r.insert(at,E.Element(q('tab')))
                E.SubElement(r,q('t'))  # inserted below before any continuation breaks
                following=r[-1]; following.text=content; following.set('{http://www.w3.org/XML/1998/namespace}space','preserve')
                r.remove(following); r.insert(at+1,following)
                if reference:references(p,reference,resolution.get('exhibits',[]))
        notes=minute_notes(minute)
        if notes.strip(): paragraph('section','Notes',True); paragraph('section',notes)
        reference=exhibit_reference(minute.get('exhibits',[]),notes)
        if reference:
            p,_,_=paragraph('section',reference);references(p,reference,minute.get('exhibits',[]))
        from .minutes import signing_parties
        signatories=signing_parties(minute['participants'])
        if signatories:
            paragraph('section','Signatories',True)
            for person in signatories:
                p,props,r=paragraph('signature','__________________________\n['+signature_label(person,trust['name'])+']')
                E.SubElement(props,q('keepLines'))
                E.SubElement(props,q('spacing'),{q('before'):'160'})
                if person.get('represented_id'):
                    prefix(p,person['represented_name'],person.get('_represented_color'),line=2,start=len('Signing on behalf of '))
                prefix(p,person['name'],person.get('_color'),line=1,start=1)
    body.append(section)
    parts['word/document.xml']=E.tostring(doc,encoding='utf-8',xml_declaration=True)
    output=BytesIO()
    with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as package:
        for name,data in parts.items(): package.writestr(name,data)
    return output.getvalue()


class MinuteExport:
    def __init__(self,registry,trust_id,minute_id):
        self.registry=registry; self.trust_id=trust_id; self.minute_id=minute_id

    def export_directory(self):
        folder=self.registry.path.parent/'exports'/self.trust_id
        folder.mkdir(parents=True,exist_ok=True)
        return folder

    def export_filename(self):
        suffix=' Trustee Minutes Log - '+datetime.now().astimezone().date().isoformat()+'.docx' if self.minute_id is None else ' Minute '+self.registry.get_minute(self.trust_id,self.minute_id)['number']+'.docx'
        return self._filename(suffix,self.registry.path.parent/'exports'/self.trust_id)

    def _filename(self,suffix,directory):
        trust=self.registry.get(self.trust_id)
        if not trust: raise ValueError('The selected trust is unavailable.')
        clean=lambda s:' '.join(re.sub(r'[<>:"/\\|?*\x00-\x1f]',' ',s).split()).strip(' .')
        name=clean(trust['name']) or 'Trust'; suffix=clean(suffix[:-5])+'.docx'
        units=lambda s:len(s.encode('utf-16-le'))//2
        budget=min(220,250-units(str(directory.resolve()))-1)-units(' '+suffix)
        if budget<1: raise ValueError('The local output path is too long. Use a shorter application folder path.')
        while units(name)>budget or len((name+' '+suffix).encode('utf-8'))>255: name=name[:-1]
        return (name.rstrip(' .') or 'T')+' '+suffix

    def document_data(self):
        from contextlib import closing
        with closing(self.registry.connect()) as db:
            db.execute('BEGIN')
            trust=self.registry._get(db,self.trust_id)
            minute=with_exhibits(self.registry,self.trust_id,self.registry._minute_snapshot(db,self.trust_id,self.minute_id),db)
        return document_bytes(trust,minute,MinuteCrest(self.registry,self.trust_id).read())

    def export(self,destination,overwrite=False):
        destination=Path(destination); resolved=destination.resolve()
        protected=(TEMPLATE.parent,self.registry.path.parent/'backups',self.registry.path.parent/(self.registry.path.stem+'-certificates'),self.registry.path.parent/(self.registry.path.stem+'-minute-crests'),self.registry.exhibit_root())
        if destination.suffix.lower()!='.docx': raise ValueError('Choose a DOCX output filename.')
        history_root=self.registry.path.parent/'exports'
        if resolved.is_relative_to(history_root.resolve()) and 'minute-history' in resolved.relative_to(history_root.resolve()).parts:
            raise ValueError('Archived Minute exports cannot be replaced. Choose a separate export filename.')
        if any(resolved.is_relative_to(p.resolve()) for p in protected):
            raise ValueError('Export separately from working masters, backups and protected templates.')
        if destination.exists():
            if hashlib.sha256(destination.read_bytes()).hexdigest()==SOURCE_SHA256: raise ValueError('The original Minutes source cannot be replaced by an export.')
            if not overwrite: raise ValueError('Confirm replacement of the existing export, or choose another filename.')
            if any((destination.parent/name).exists() for name in ('~$'+destination.name[2:],'.~lock.'+destination.name+'#','~$'+destination.name)):
                raise ValueError('Close the existing export in Word before replacing it.')
        data=self.document_data()  # No database edits or master initialization.
        fd,temporary=tempfile.mkstemp(prefix='.minute-',suffix='.tmp',dir=destination.parent)
        try:
            with os.fdopen(fd,'wb') as stream: stream.write(data)
            if overwrite: os.replace(temporary,destination)
            elif os.name=='nt': os.rename(temporary,destination)
            else: os.link(temporary,destination)
        finally:
            Path(temporary).unlink(missing_ok=True)
        from .minute_export_history import archive
        try:archive(self,data,destination)
        except (OSError,ValueError) as exc:raise OSError('Document written to '+str(destination)+', but export-history preservation failed: '+str(exc)) from exc
        return destination


class MinutesLedgerExport(MinuteExport):
    def __init__(self,registry,trust_id): super().__init__(registry,trust_id,None)

    def document_data(self):
        from contextlib import closing
        with closing(self.registry.connect()) as db:
            db.execute('BEGIN')
            trust=self.registry._get(db,self.trust_id)
            if not trust or trust.get('kind')!='trust': raise ValueError('Choose a trust first.')
            ids=[r[0] for r in db.execute('SELECT id FROM minutes WHERE trust_id=? ORDER BY sequence',(self.trust_id,))]
            self.export_minute_ids=ids
            minutes=[with_exhibits(self.registry,self.trust_id,self.registry._minute_snapshot(db,self.trust_id,key),db) for key in ids]
        if not minutes: raise ValueError('No Minutes have been recorded for this trust.')
        crest=MinuteCrest(self.registry,self.trust_id).read()
        with zipfile.ZipFile(BytesIO(document_bytes(trust,minutes[0],crest))) as z:
            parts={n:z.read(n) for n in z.namelist()}
        doc=E.fromstring(parts['word/document.xml']); body=doc.find(q('body')); section=body.find(q('sectPr')); body.remove(section)
        for minute in minutes[1:]:
            with zipfile.ZipFile(BytesIO(document_bytes(trust,minute))) as z: other=E.fromstring(z.read('word/document.xml'))
            nodes=[n for n in other.find(q('body')) if n.tag!=q('sectPr')]
            first=nodes[0]; props=first.find(q('pPr'))
            if props is None: props=E.Element(q('pPr')); first.insert(0,props)
            E.SubElement(props,q('pageBreakBefore'))
            for node in nodes: body.append(node)
        body.append(section); parts['word/document.xml']=E.tostring(doc,encoding='utf-8',xml_declaration=True)
        output=BytesIO()
        with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as z:
            for name,data in parts.items(): z.writestr(name,data)
        return output.getvalue()

    def preview_directory(self):
        folder=self.registry.path.parent/'generated-previews'/self.trust_id
        folder.mkdir(parents=True,exist_ok=True)
        return folder

    def preview(self):
        folder=self.preview_directory(); stamp=datetime.now().astimezone().strftime('%Y-%m-%d %H-%M-%S'); index=1
        while True:
            suffix=' Trustee Minutes Log - '+stamp+(' ('+str(index)+')' if index>1 else '')+'.docx'
            path=folder/self._filename(suffix,folder)
            try: self.export(path); return path
            except FileExistsError: index+=1
            except ValueError:
                if not path.exists(): raise
                index+=1
