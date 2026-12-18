# SPDX-License-Identifier: MPL-2.0
"""Development Composer DOCX adapters; plain editable OOXML using existing projections."""
from io import BytesIO
from pathlib import Path
import os,tempfile,zipfile
import xml.etree.ElementTree as E
from .minute_export import q,W
from .demo_schedule_composer import load
from composer_prototype.model import Resolver


def write_docx(destination,title,paragraphs):
    destination=Path(destination)
    if destination.suffix.lower()!='.docx':raise ValueError('Choose a .docx filename.')
    document=E.Element(q('document'));body=E.SubElement(document,q('body'))
    def paragraph(text,style='Normal',spans=(),page_break=False):
        p=E.SubElement(body,q('p'));props=E.SubElement(p,q('pPr'));E.SubElement(props,q('pStyle'),{q('val'):style})
        if page_break:E.SubElement(props,q('pageBreakBefore'))
        points=sorted({0,len(text),*[i for a,b,c in spans for i in (a,b)]})
        for a,b in zip(points,points[1:]):
            run=E.SubElement(p,q('r'));color=next((c for x,y,c in spans if x<=a and b<=y),None)
            if color:E.SubElement(E.SubElement(run,q('rPr')),q('color'),{q('val'):color.lstrip('#')})
            E.SubElement(run,q('t'),{'{http://www.w3.org/XML/1998/namespace}space':'preserve'}).text=text[a:b]
        if not text:E.SubElement(E.SubElement(p,q('r')),q('t')).text=''
    paragraph(title,'Title')
    for item in paragraphs:paragraph(item['text'],item.get('style','Normal'),item.get('spans',()),item.get('page_break',False))
    section=E.SubElement(body,q('sectPr'));E.SubElement(section,q('pgSz'),{q('w'):'12240',q('h'):'15840'});E.SubElement(section,q('pgMar'),{q(k):'1080' for k in ('top','bottom','left','right')})
    styles=E.Element(q('styles'))
    for name,size,bold in [('Normal',22,False),('Title',34,True),('Heading1',27,True),('Heading2',24,True)]:
        st=E.SubElement(styles,q('style'),{q('type'):'paragraph',q('styleId'):name});E.SubElement(st,q('name'),{q('val'):name})
        pp=E.SubElement(st,q('pPr'));E.SubElement(pp,q('spacing'),{q('after'):'0' if name=='Normal' else '140',q('before'):'0' if name in ('Normal','Title') else '200',q('line'):'276',q('lineRule'):'auto'})
        if name!='Normal':E.SubElement(pp,q('keepNext'))
        rp=E.SubElement(st,q('rPr'));E.SubElement(rp,q('rFonts'),{q('ascii'):'Calibri',q('hAnsi'):'Calibri'});E.SubElement(rp,q('sz'),{q('val'):str(size)});E.SubElement(rp,q('color'),{q('val'):'000000'})
        if bold:E.SubElement(rp,q('b'))
    payload=BytesIO()
    with zipfile.ZipFile(payload,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>')
        z.writestr('_rels/.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr('word/_rels/document.xml.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
        z.writestr('word/document.xml',E.tostring(document,encoding='utf-8',xml_declaration=True));z.writestr('word/styles.xml',E.tostring(styles,encoding='utf-8',xml_declaration=True))
    destination.parent.mkdir(parents=True,exist_ok=True);fd,tmp=tempfile.mkstemp(dir=destination.parent,suffix='.docx');os.close(fd)
    try:Path(tmp).write_bytes(payload.getvalue());os.replace(tmp,destination)
    finally:Path(tmp).unlink(missing_ok=True)
    return destination


def safe_destination(registry,destination):
    destination=Path(destination)
    if any(destination.resolve().is_relative_to(folder.resolve()) for folder in (registry.exhibit_root(),registry.certificate_root())):raise ValueError('Export outside managed Exhibits and Certificate masters.')
    return destination


def schedule_filename(registry,key):
    row=registry.schedule(key);name='Schedule '+row['identifier']+' - '+row['title']
    return ''.join(' ' if ord(ch)<32 or ch in '<>:"/\\|?*' else ch for ch in name).strip(' .')+'.docx'


def schedule_docx(registry,key,destination,doc=None):
    destination=safe_destination(registry,destination)
    row=registry.schedule(key);doc=doc or load(registry,key);resolver=Resolver(registry,row['trust_id']);text='';spans=[]
    for node in doc['nodes']:
        value,members,colors=resolver.rich_parts(node);spans.extend((a+len(text),b+len(text),c) for a,b,c in colors);text+=value
    paragraphs=[{'text':registry.get(row['trust_id'])['name'],'style':'Heading1'}];offset=0
    for line in text.split('\n'):
        paragraphs.append({'text':line,'spans':[(max(a,offset)-offset,min(b,offset+len(line))-offset,c) for a,b,c in spans if a<offset+len(line) and b>offset]});offset+=len(line)+1
    return write_docx(destination,'Schedule '+row['identifier']+(' — '+row['title'] if row['title'] else ''),paragraphs)


def schedules_filename(registry,trust_id):
    from .minute_export import MinuteExport
    from .schedule_export import ScheduleExport
    return MinuteExport(registry,trust_id,None)._filename('Schedules.docx',ScheduleExport(registry,trust_id).export_directory())


def schedules_docx(registry,trust_id,destination,drafts=None):
    """One trust's complete packet, using the existing saved-report projection.

    An editor may explicitly substitute its own draft; no records are applied.
    """
    from .schedule_report import schedule_report,report_blocks
    from composer_prototype.model import validate
    trust=registry.get(trust_id)
    if not trust or trust['kind']!='trust':raise ValueError('Choose a trust first.')
    report=schedule_report(registry,trust_id);sections=report['sections'];drafts=drafts or {}
    if not sections:raise ValueError('Add at least one Schedule before exporting.')
    if set(drafts)-{s['definition']['id'] for s in sections}:raise ValueError('Schedule draft is outside the selected trust.')
    paragraphs=[]
    for index,section in enumerate(sections):
        row=section['definition'];blocks=report_blocks(dict(sections=[section]))
        paragraphs.append(dict(text=blocks[0]['text'],style='Heading1',page_break=index>0))
        if row['id'] in drafts:
            doc=validate(drafts[row['id']])
            if doc['trust_id']!=trust_id or doc.get('schedule_id')!=row['id'] or doc['kind']!='Schedule':raise ValueError('Schedule draft context changed.')
            paragraphs[-1]['text']='Schedule '+row['identifier']+(' — '+doc['title'] if doc['title'] else '')
            resolver=Resolver(registry,trust_id);value='';spans=[]
            for node in doc['nodes']:
                text,members,colors=resolver.rich_parts(node);spans.extend((a+len(value),b+len(value),color) for a,b,color in colors);value+=text
            content=[dict(text=value,spans=spans)]
        else:
            # The legacy report's generated empty message is not authored content.
            content=blocks[1:] if section['rows'] or 'composition' in section else []
        if not content:content=[dict(text='')]
        for block in content:
            offset=0
            for line in block['text'].split('\n'):
                paragraphs.append(dict(text=line,spans=[(max(a,offset)-offset,min(b,offset+len(line))-offset,color) for a,b,color in block.get('spans',[]) if a<offset+len(line) and b>offset]))
                offset+=len(line)+1
    return write_docx(safe_destination(registry,destination),trust['name']+' Schedules',paragraphs)


def overview_docx(registry,destination):
    from datetime import date
    destination=safe_destination(registry,destination)
    trusts=registry.trusts();paragraphs=[{'text':'Illustrative educational example. These descriptive records do not prove legal validity, ownership, tax exemption or endorsement by any educator.'},{'text':'The three-trust model follows the owner-provided teaching description. The recorded Family-to-Ministry beneficiary direction is provisional; the entire arrangement has not been independently verified as any educator’s exact teaching.'},{'text':'Beneficiary relationships','style':'Heading1'}]
    from .demo_schedule_composer import enabled
    if not enabled(registry):
        paragraphs=[{'text':'Trust Structure Overview','style':'Heading1'},{'text':'Current descriptive records and recorded relationships.'},{'text':'Beneficiary relationships','style':'Heading1'}]
    for trust in trusts:
        for rel in registry.relationships(trust_id=trust['id'],rel_type='role'):
            target=registry.get(rel['target_id'])
            if rel['label'].casefold()=='beneficiary' and target['kind']=='trust' and registry._current_relationship(rel,target,date.today().isoformat()):paragraphs.append({'text':trust['name']+' → beneficiary → '+target['name']+('. '+rel['notes'] if rel['notes'] else '')})
    paragraphs.extend([{'text':'How linked information changes','style':'Heading1'},{'text':'Editing an Entity name or Asset description updates its references when the document is refreshed or exported. Fixed lists keep their selected members, including ended appointments. Automatically updating lists follow the current saved source classification. Each list has its own setting. DOCX exports contain ordinary editable text, not live application links.'},{'text':'Schedule A demonstrates founding appointments with fixed membership. Schedule B follows current property associations; ownership and custody remain distinct. Schedule C follows beneficiary relationships. Ending a beneficiary relationship removes it from an updating list without assigning or transferring any Asset.'}])
    if not enabled(registry):paragraphs.pop()  # Synthetic Schedule A/B/C teaching narrative is not a statement about retained data.
    for trust in trusts:
        paragraphs.extend([{'text':trust['name'],'style':'Heading1','page_break':True},{'text':trust['notes']}]);resolver=Resolver(registry,trust['id'])
        for title,query in [('Current trustees',{'group_type':'role','classification':'trustee'}),('Current beneficiaries and recipients',{'group_type':'role','classification':'beneficiary'}),('Associated property',{'group_type':'asset_relationship','classification':''})]:
            paragraphs.append({'text':title,'style':'Heading2'})
            for member in resolver.members(query):paragraphs.append({'text':resolver.resolve({**member,'display':'Name and role'})})
        paragraphs.append({'text':'Schedule index','style':'Heading2'})
        for row in registry.schedules(trust['id']):
            doc=load(registry,row['id']);lists=[n for n in doc['nodes'] if n['type']=='list'];paragraphs.append({'text':'Schedule '+row['identifier']+' — '+row['title']+' ('+str(sum(not n['updating'] for n in lists))+' fixed lists; '+str(sum(n['updating'] for n in lists))+' automatically updating lists)'})
    return write_docx(destination,'Trust Structure Overview',paragraphs)
