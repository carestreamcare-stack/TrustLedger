# SPDX-License-Identifier: MPL-2.0
"""Source-derived Certificate masters. Standard-library OOXML patching only."""
import hashlib
import json
import os
import re
import shutil
import uuid
import zipfile
from datetime import date, datetime, timezone
from pathlib import Path
from xml.dom import minidom
from .platform_support import editor_locks

W='http://schemas.openxmlformats.org/wordprocessingml/2006/main'
SOURCE_SHA256='bb55a8a8d28d9a58786ac6e9425903fcbc196ab038825b77e7969f7443256eaa'
LEDGER_SOURCE_SHA256='464382360246504ca331bd3df0115b63c767de99de0b0bb5fd4452428fce644a'
FOREIGN_EXPORT_SHA256='003c2008f7a88fdd7a10ca15ea96328ad8d97412b9d695f2d541cbfd29ecde92'
DEFAULT_SOURCE_SHA256='890042fb7457eac7b9cbde5e3538f5e7378e0b339411c802ca4117969b28bb8d'
from .runtime_paths import resource_path
DEFAULT_SOURCE=resource_path('Foreign Certificate of Trust.docx')
PART='word/document.xml'
ADDRESS=''  # Missing facts are blank, never mandatory-completion instructions.
FIELDS={'tl:trust.name':'trust_name','tl:trust.prefix':'trust_prefix','tl:trust.rest':'trust_rest',
        'tl:formation.spaced':'formation_spaced','tl:formation.compact':'formation_compact',
        'tl:trustees.header':'trustees','tl:settlors':'settlors','tl:ein':'ein'}

class CertificateError(ValueError): pass

def digest(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def has_package_signature(parts):
    return any(name.lower().startswith('_xmlsignatures/') for name in parts)

def elements(node,name): return list(node.getElementsByTagNameNS(W,name))
def children(node,name=None):
    return [n for n in node.childNodes if n.nodeType==n.ELEMENT_NODE and (name is None or n.namespaceURI==W and n.localName==name)]
def text(node): return ''.join(t.firstChild.data if t.firstChild else '' for t in elements(node,'t'))
def tag(node):
    props=children(node,'sdtPr')
    tags=elements(props[0],'tag') if props else []
    return tags[0].getAttributeNS(W,'val') if tags else ''
def controls(doc):
    result={}
    for node in elements(doc,'sdt'):
        key=tag(node)
        if key.startswith('tl:'): result.setdefault(key,[]).append(node)
    return result
def control(doc,key):
    found=controls(doc).get(key,[])
    if len(found)!=1: raise CertificateError('Linked field '+key+' was deleted, duplicated or damaged in the document editor. Restore that field before refreshing.')
    return found[0]
def make_control(doc,key,nodes):
    sdt=doc.createElementNS(W,'w:sdt'); props=doc.createElementNS(W,'w:sdtPr')
    for name,value in (('tag',key),('alias','TrustLedger '+key[3:]),('id',str(uuid.uuid4().int%2147483646+1))):
        item=doc.createElementNS(W,'w:'+name); item.setAttributeNS(W,'w:val',value); props.appendChild(item)
    sdt.appendChild(props); content=doc.createElementNS(W,'w:sdtContent'); sdt.appendChild(content)
    for node in nodes: content.appendChild(node)
    return sdt
def wrap_span(paragraph,start,end,key):
    """Split only plain runs intersecting this approved span; preserve their rPr."""
    doc=paragraph.ownerDocument; cursor=0; selected=[]
    # The supplied formation date already has a Word content control. Retain it
    # intact inside our binding rather than rebuilding its superscript runs.
    for node in children(paragraph):
        length=len(text(node))
        if node.localName=='sdt' and cursor==start and cursor+length==end:
            wrapper=make_control(doc,key,[]); paragraph.insertBefore(wrapper,node)
            children(wrapper,'sdtContent')[0].appendChild(node)
            return wrapper
        cursor+=length
    cursor=0
    for t in list(elements(paragraph,'t')):
        value=t.firstChild.data if t.firstChild else ''; low,high=cursor,cursor+len(value); cursor=high
        a,b=max(start,low)-low,min(end,high)-low
        if a>=b: continue
        run=t.parentNode
        if run.localName!='r' or run.parentNode is not paragraph or len(elements(run,'t'))!=1 or any(n.localName not in ('rPr','t') for n in children(run)):
            raise CertificateError('This source field has unsupported rich structure; it was not rebuilt.')
        pieces=[]
        for segment,is_selected in ((value[:a],False),(value[a:b],True),(value[b:],False)):
            if not segment: continue
            clone=run.cloneNode(True); target=elements(clone,'t')[0]
            while target.firstChild: target.removeChild(target.firstChild)
            target.appendChild(doc.createTextNode(segment)); target.setAttribute('xml:space','preserve')
            paragraph.insertBefore(clone,run); pieces.append(clone)
            if is_selected: selected.append(clone)
        paragraph.removeChild(run)
    if not selected: raise CertificateError('An approved source field was not found.')
    # A source span must be contiguous; do not move unrelated bookmarks/content.
    node=selected[0]; span_nodes=[]
    for expected in selected:
        while node and node.nodeType==node.ELEMENT_NODE and node.namespaceURI==W and node.localName=='proofErr':
            span_nodes.append(node); node=node.nextSibling
        if node is not expected: raise CertificateError('A source field crosses unrelated XML content.')
        span_nodes.append(node)
        node=node.nextSibling
        while node and node.nodeType!=node.ELEMENT_NODE: node=node.nextSibling
    anchor=selected[0]; sdt=make_control(doc,key,[]); paragraph.insertBefore(sdt,anchor)
    for node in span_nodes: children(sdt,'sdtContent')[0].appendChild(node)
    return sdt
def wrap_text(paragraph,value,key):
    content=text(paragraph)
    if content.count(value)!=1 or not value: raise CertificateError('The source does not match its approved field map.')
    start=content.index(value); return wrap_span(paragraph,start,start+len(value),key)
def set_text(node,value):
    if text(node)==value: return
    texts=elements(node,'t')
    if not texts:
        key=tag(node); contents=children(node,'sdtContent')
        if not key.startswith('tl:') or len(contents)!=1 or node.parentNode.namespaceURI!=W or node.parentNode.localName!='p':
            raise CertificateError('Linked field '+(key or '(unidentified)')+': missing or ambiguous content control; no text was reconstructed.')
        content=contents[0]; runs=children(content,'r')
        if children(content) and (len(runs)!=1 or len(children(content))!=1 or any(n.localName!='rPr' for n in children(runs[0]))):
            raise CertificateError('Linked field '+key+': unsupported empty structure; no text was reconstructed.')
        run=runs[0] if runs else node.ownerDocument.createElementNS(W,'w:r')
        if not runs: content.appendChild(run)
        target=node.ownerDocument.createElementNS(W,'w:t'); run.appendChild(target); texts=[target]
    for i,t in enumerate(texts):
        while t.firstChild: t.removeChild(t.firstChild)
        t.appendChild(t.ownerDocument.createTextNode(value if i==0 else '')); t.setAttribute('xml:space','preserve')
def set_date(node,value):
    if text(node)==value: return
    texts=elements(node,'t'); superscript=[]
    for index,t in enumerate(texts):
        if any(e.getAttributeNS(W,'val')=='superscript' for e in elements(t.parentNode,'vertAlign')): superscript.append(index)
    match=re.match(r'^(.*?\d+)(st|nd|rd|th)(,.*)$',value)
    if not match or not superscript: set_text(node,value); return
    index=superscript[0]
    if index==0 or index==len(texts)-1: set_text(node,value); return
    values={0:match[1],index:match[2],index+1:match[3]}
    for i,t in enumerate(texts):
        while t.firstChild: t.removeChild(t.firstChild)
        t.appendChild(t.ownerDocument.createTextNode(values.get(i,''))); t.setAttribute('xml:space','preserve')

def fit_date_padding(node):
    """Trailing underline padding must not be an unbreakable part of the date.

    Retain every run/property and the same number of blank characters. Only
    whitespace-only runs following this field may change NBSP to ordinary space.
    """
    sibling=node.nextSibling
    while sibling:
        if sibling.nodeType==sibling.ELEMENT_NODE:
            if sibling.namespaceURI!=W or sibling.localName!='r' or text(sibling).strip(): break
            for item in elements(sibling,'t'):
                if item.firstChild:
                    item.firstChild.data=item.firstChild.data.replace('\u00a0',' ')
                    item.setAttribute('xml:space','preserve')
        sibling=sibling.nextSibling
def read_package(path):
    try:
        with zipfile.ZipFile(path) as package:
            infos=package.infolist()
            if len({i.filename for i in infos})!=len(infos) or sum(i.file_size for i in infos)>100_000_000: raise CertificateError('Unsupported Certificate package.')
            parts={i.filename:package.read(i) for i in infos}
        return infos,parts,minidom.parseString(parts[PART])
    except CertificateError: raise
    except Exception as exc: raise CertificateError('The DOCX package could not be read. No document was changed.') from exc
def write_package(path,infos,parts,doc):
    path=Path(path); temporary=path.with_name(path.name+'.pending-'+uuid.uuid4().hex)
    try:
        with zipfile.ZipFile(temporary,'x') as package:
            for info in infos: package.writestr(info,doc.toxml(encoding='UTF-8') if info.filename==PART else parts[info.filename])
        with zipfile.ZipFile(temporary) as verified:
            if verified.testzip(): raise CertificateError('Certificate package verification failed; original retained.')
            minidom.parseString(verified.read(PART))
        os.replace(temporary,path)
    finally: temporary.unlink(missing_ok=True)

def link_source(source,output,trust_id):
    """Known source only; no actual names/numbers are embedded in application code."""
    source_hash=digest(source)
    if source_hash not in (SOURCE_SHA256,LEDGER_SOURCE_SHA256,DEFAULT_SOURCE_SHA256): raise CertificateError('The Certificate source does not match an approved source fingerprint.')
    infos,parts,doc=read_package(source); body=elements(doc,'body')[0]; nodes=children(body)
    if source_hash==DEFAULT_SOURCE_SHA256:
        # This approved source is already linked and neutralized. Never wrap
        # it again or inherit an exported trust/member UUID as a new identity.
        for key in (*FIELDS,'tl:trustees'): control(doc,key)
        members=[key[len('tl:name:'):] for key in controls(doc) if key.startswith('tl:name:')]
        if not members or any(not re.fullmatch(r'source-\d+',member) for member in members):
            raise CertificateError('The reusable Certificate source contains a non-template identity binding.')
        for member in members: control(doc,'tl:address:'+member)
        shutil.copyfile(source,output)
        return dict(id=str(uuid.uuid4()),trust_id=trust_id,source_sha256=source_hash,fields=dict(FIELDS),members=members,full_ein=False)
    if len(nodes)!=132: raise CertificateError('The Certificate source structure differs from its approved field map.')
    name=text(nodes[9])[4:].strip(); prefix,_,rest=name.partition(' ')
    wrap_text(nodes[9],name,'tl:trust.name')
    for i,key in ((6,'tl:formation.spaced'),(11,'tl:formation.compact')):
        paragraph=elements(nodes[i],'p')[0] if i==6 else nodes[i]
        match=re.search(r'[A-Za-z]+,\s*\d{1,2}(?:st|nd|rd|th),\s*\d{4}',text(paragraph))
        if not match: raise CertificateError('The source formation-date span is unavailable.')
        wrap_span(paragraph,match.start(),match.end(),key)
    for index,key in ((3,'tl:trustees.header'),(14,'tl:settlors'),(36,'tl:ein')):
        paragraph=elements(nodes[index],'p')[0]; wrap_span(paragraph,0,len(text(paragraph)),key)
    paragraphs=elements(nodes[40],'p')
    if source_hash==LEDGER_SOURCE_SHA256:
        # Section 8 names a different source trust than Section 1. These are
        # explicitly mapped spans, not global replacement or name matching.
        prefix=text(paragraphs[2]).split('for the ',1)[1]
        rest=text(paragraphs[3]).split(' as a ',1)[0]
    for value,key in ((prefix,'tl:trust.prefix'),(rest,'tl:trust.rest')):
        matches=[p for p in paragraphs if value in text(p)]
        if len(matches)!=1: raise CertificateError('The split trust-name source span is ambiguous.')
        wrap_text(matches[0],value,key)
    table=nodes[17]; rows=children(table,'tr')
    if len(rows)!=3: raise CertificateError('The source trustee table has changed.')
    for i,row in enumerate(rows[:2]):
        paragraph=elements(row,'p')[0]; value=text(paragraph); position=value.find(',')
        if position<0: raise CertificateError('The source trustee/address row cannot be linked safely.')
        address_start=position+1
        while address_start<len(value) and value[address_start].isspace(): address_start+=1
        wrap_span(paragraph,address_start,len(value),'tl:address:source-'+str(i))
        wrap_span(paragraph,0,position,'tl:name:source-'+str(i))
    parent=table.parentNode; wrapper=make_control(doc,'tl:trustees',[]); parent.insertBefore(wrapper,table); children(wrapper,'sdtContent')[0].appendChild(table)
    # Signature names remain manual: empty/short linked names move title tab
    # stops in this source. Retain the original signature paragraph verbatim.
    fields=dict(FIELDS)
    write_package(output,infos,parts,doc)
    return dict(id=str(uuid.uuid4()),trust_id=trust_id,source_sha256=source_hash,fields=fields,members=['source-0','source-1'],full_ein=False)

def current_entities(registry,trust_id,role):
    from .trustee_roles import serving_trustee
    labels={'settlor/grantor','settlor','grantor'} if role=='settlor/grantor' else {role}
    result={}
    for relationship in registry.relationships(trust_id=trust_id,rel_type='role'):
        if role=='trustee':
            identity=registry.get(relationship['target_id'])
            if serving_trustee(relationship,identity):result[identity['id']]=identity
            continue
        start=relationship['start_date'] or relationship['effective_date']
        if not relationship['active'] or relationship['end_date'] or relationship['label'].strip().casefold() not in labels: continue
        if start and start>date.today().isoformat(): continue
        identity=registry.get(relationship['target_id'])
        if identity and identity.get('active'): result[identity['id']]=identity
    return list(result.values())
def long_date(value,compact=False):
    try: d=date.fromisoformat(value)
    except (ValueError,TypeError): return ''
    suffix='th' if 10<d.day%100<14 else {1:'st',2:'nd',3:'rd'}.get(d.day%10,'th')
    return d.strftime('%B')+', '+str(d.day)+suffix+(',' if compact else ', ')+str(d.year)

from .session_recovery import managed_change

class Certificate:
    def __init__(self,registry,trust_id):
        uuid.UUID(trust_id); self.registry=registry; self.trust_id=trust_id
        self.root=registry.path.parent/(registry.path.stem+'-certificates')
        if self.root.resolve().parent!=registry.path.parent.resolve(): raise CertificateError('Certificate storage is redirected. Restore its local folder.')
        self.folder=self.root/trust_id; self.master=self.folder/'Certificate of Trust.docx'; self.manifest=self.folder/'links.json'
    def exists(self): return self.manifest.is_file()

    def working_master_available(self):
        """Distinguish an unused location from an incomplete working pair."""
        from .runtime_paths import safe_local_path
        try:
            for path in (self.folder, self.master, self.manifest):
                safe_local_path(path)
        except ValueError as exc:
            raise CertificateError('The Certificate location is redirected. Restore the working DOCX and links.json to '+str(self.folder)+'.') from exc
        if not self.folder.exists():
            return False
        missing = [path for path in (self.master, self.manifest) if not path.is_file()]
        if missing:
            details = 'Missing Certificate file(s):\n' + '\n'.join(str(path) for path in missing)
            recovery = self.registry.path.parent / '.trustledger-session' / 'preserved'
            relative = self.folder.relative_to(self.registry.path.parent)
            pairs = []
            if recovery.is_dir():
                for snapshot in recovery.iterdir():
                    folder = snapshot / relative
                    if all((folder / path.name).is_file() for path in (self.master, self.manifest)):
                        pairs.append(str(folder))
            advice = '\nRestore the matching working DOCX and links.json together from a verified backup.'
            if pairs:
                advice += '\nSession recovery preserved candidate copies here:\n' + '\n'.join(sorted(pairs))
            raise CertificateError(details + advice)
        _,_,document=read_package(self.master)
        self._validate(document,self.metadata())
        return True

    def export_dialog_defaults(self):
        from .runtime_paths import safe_local_path
        base = self.registry.path.parent
        preferred = base / 'exports' / self.trust_id
        for directory in (preferred, base):
            filename = self.export_filename(directory)
            if os.name == 'nt' and len(str(directory / filename).encode('utf-16-le')) // 2 > 240:
                continue
            try:
                safe_local_path(directory)
                if directory == preferred:
                    directory.mkdir(parents=True, exist_ok=True)
                if directory.is_dir() and os.access(directory, os.W_OK | os.X_OK):
                    return directory, filename
            except (OSError, ValueError):
                continue
        raise CertificateError('No accessible local folder is available for the Certificate Save dialog.')

    @managed_change
    def create(self,source=None):
        if self.folder.exists(): raise CertificateError('A master already exists, or its files are incomplete. Restore the existing master instead of creating another.')
        source=Path(source) if source is not None else DEFAULT_SOURCE
        if not source.is_file(): raise CertificateError('The bundled Certificate template is missing. Restore the application template file; existing masters are retained.')
        identity=self.registry.get(self.trust_id)
        if not identity or identity.get('kind')!='trust': raise CertificateError('Select an existing trust first.')
        self.root.mkdir(exist_ok=True); staging=self.root/(self.trust_id+'.pending-'+uuid.uuid4().hex); staging.mkdir()
        try:
            manifest=link_source(source,staging/self.master.name,self.trust_id)
            shutil.copyfile(source,staging/'Protected source.docx')
            (staging/'links.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
            staging.rename(self.folder)
        finally:
            if staging.exists():
                for p in staging.iterdir(): p.unlink()
                staging.rmdir()
        return self.master
    def metadata(self):
        try: data=json.loads(self.manifest.read_text(encoding='utf-8'))
        except Exception as exc: raise CertificateError('Certificate reference metadata is missing or damaged. Restore it with the master.') from exc
        if not isinstance(data,dict) or data.get('trust_id')!=self.trust_id or data.get('source_sha256') not in (SOURCE_SHA256,LEDGER_SOURCE_SHA256,DEFAULT_SOURCE_SHA256):
            raise CertificateError('Certificate reference metadata is inconsistent at '+str(self.manifest)+'. Restore the matching working DOCX and links.json from a verified backup.')
        return data
    def unlocked(self):
        if editor_locks(self.folder): raise CertificateError('Save and close the Certificate in your document editor before opening through TrustLedger or exporting.')
    def _validate(self,doc,data):
        for key in (*FIELDS,'tl:trustees'): control(doc,key)
        if not isinstance(data.get('fields'),dict) or set(data['fields'])!=set(FIELDS):
            raise CertificateError('The reference map is damaged at '+str(self.manifest)+'. Restore it with the matching working DOCX.')
        for key in data['fields']: control(doc,key)
        # Keep changing membership inside the same atomic DOCX replacement. The
        # sidecar contains only stable bindings, never a second changing authority.
        wrapper=control(doc,'tl:trustees')
        aliases=elements(children(wrapper,'sdtPr')[0],'alias')
        marker=aliases[0].getAttributeNS(W,'val') if aliases else ''
        members=marker[len('TL members:'):].split(',') if marker.startswith('TL members:') else data.get('members')
        if not isinstance(members,list) or any(not isinstance(member,str) for member in members):
            raise CertificateError('The Certificate membership map is damaged. Restore the matching working DOCX and links.json.')
        for member in members:
            for kind in ('name','address'): control(doc,'tl:'+kind+':'+member)
        tables=elements(control(doc,'tl:trustees'),'tbl')
        if len(tables)!=1: raise CertificateError('The linked trustee table was damaged. No replacement table was generated.')
        return tables[0]
    def refresh(self,full_ein=False,for_export=False):
        """Opening always stores masked references, regardless of export options."""
        return self._resolve(self.master,False)
    @managed_change
    def _resolve(self,output,full_ein=False):
        self.unlocked(); data=self.metadata(); infos,parts,doc=read_package(self.master)
        if has_package_signature(parts):
            raise CertificateError('The working Certificate contains a digital signature. Open it directly in your document editor to preserve the signature.')
        table=self._validate(doc,data); issues=[]
        trust=self.registry.get(self.trust_id)
        if not trust or trust.get('kind')!='trust': raise CertificateError('The specifically referenced trust is unavailable. No replacement identity was selected.')
        trustees=current_entities(self.registry,self.trust_id,'trustee'); settlors=current_entities(self.registry,self.trust_id,'settlor/grantor')
        name=trust['name'].upper(); prefix,_,rest=name.partition(' ')
        tax=self.registry.primary_tax_identifier(self.trust_id)
        ein=''
        if tax and tax.get('active') and tax['identifier_type']=='EIN' and tax['identifier_value'].strip():
            value=tax['identifier_value']; digits=re.sub(r'\D','',value)
            if full_ein or '*' in value or 'X' in value.upper(): ein=value
            elif len(digits)==9: ein='**-***'+digits[-4:]
            else: ein=''
        if not ein: issues.append('EIN is blank; no other identifier type was substituted.')
        formation=trust.get('formation_date','')
        if not formation: issues.append('Formation date is blank.')
        if not trustees: issues.append('Current trustees are blank.')
        if not settlors: issues.append('Settlors are blank.')
        values=dict(trust_name=name,trust_prefix=prefix,trust_rest=rest,formation_spaced=long_date(formation),formation_compact=long_date(formation,True),
                    trustees=' & '.join(r['name'].upper() for r in trustees),
                    settlors='; '.join(r['name'] for r in settlors),ein=ein)
        for key,binding in data['fields'].items():
            node=control(doc,key)
            if isinstance(binding,dict) and binding.get('kind')=='identity':
                identity=self.registry.get(binding['id'])
                if not identity or not identity.get('active'): value=''; issues.append('A specifically referenced identity is unavailable; its field is blank.')
                else: value=identity['name']
            else: value=values[binding]
            (set_date if isinstance(binding,str) and binding.startswith('formation_') else set_text)(node,value)
            if binding=='formation_compact': fit_date_padding(node)
        rows=children(table,'tr'); old={}
        for row in rows:
            for node in elements(row,'sdt'):
                key=tag(node)
                if key.startswith('tl:name:'): old[key[len('tl:name:'):]]=row
        if not old or not rows: raise CertificateError('The existing trustee presentation is unavailable.')
        template=next(iter(old.values())); blank=rows[-1]
        if any(tag(n).startswith('tl:name:') for n in elements(blank,'sdt')): raise CertificateError('The source table trailing row was damaged.')
        members=trustees or [{'id':'missing','name':''}]
        new_rows=[]
        for member in members:
            key=member['id']; existing=old.get(key); row=(existing or template).cloneNode(True)
            for node in elements(row,'sdt'):
                old_tag=tag(node)
                if old_tag.startswith(('tl:name:','tl:address:')):
                    kind='name' if old_tag.startswith('tl:name:') else 'address'
                    elements(children(node,'sdtPr')[0],'tag')[0].setAttributeNS(W,'w:val','tl:'+kind+':'+key)
                    if not existing:
                        elements(children(node,'sdtPr')[0],'id')[0].setAttributeNS(W,'w:val',str(uuid.uuid4().int%2147483646+1))
                    if kind=='name': set_text(node,member['name'])
                    elif not existing or text(node).strip()=='[Enter trustee address]': set_text(node,'')
                    if kind=='address' and not text(node).strip(): issues.append('Some trustee addresses are blank; addresses remain editable in the document editor.')
            if not existing:
                for paragraph in elements(row,'p'):
                    if paragraph.hasAttribute('w14:paraId'): paragraph.setAttribute('w14:paraId',uuid.uuid4().hex[:8].upper())
            new_rows.append(row)
        for row in rows[:-1]: table.removeChild(row)
        for row in new_rows: table.insertBefore(row,blank)
        wrapper=control(doc,'tl:trustees')
        elements(children(wrapper,'sdtPr')[0],'alias')[0].setAttributeNS(W,'w:val','TL members:'+','.join(r['id'] for r in members))
        if Path(output).resolve()==self.master.resolve():
            if doc.toxml(encoding='UTF-8')==parts[PART]: return list(dict.fromkeys(issues))
            backup_dir=self.folder/'backups'; backup_dir.mkdir(exist_ok=True)
            backup=backup_dir/('Certificate-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.docx')
            original=self.master.read_bytes()
            with backup.open('xb') as stream: stream.write(original)
            if backup.read_bytes()!=original: raise CertificateError('Certificate backup verification failed; master retained.')
        write_package(output,infos,parts,doc)
        return list(dict.fromkeys(issues))
    def export_directory(self):
        folder=self.registry.path.parent/'exports'/self.trust_id
        folder.mkdir(parents=True,exist_ok=True)
        return folder
    def export_filename(self, directory=None):
        trust=self.registry.get(self.trust_id)
        if not trust: raise CertificateError('The selected trust is unavailable.')
        name=re.sub(r'[<>:"/\\|?*\x00-\x1f]',' ',trust['name'])
        name=' '.join(name.split()).strip(' .') or 'Trust'
        suffix=' Certificate of Trust.docx'
        directory=Path(directory) if directory is not None else self.registry.path.parent/'exports'/self.trust_id
        units=lambda value:len(value.encode('utf-16-le'))//2
        budget=min(220,250-units(str(directory.resolve()))-1)-units(suffix)
        if budget<1: return 'Certificate of Trust.docx'
        # ext4 and other common filesystems bound components by UTF-8 bytes,
        # whereas Windows paths are bounded in UTF-16 units. Keep both portable.
        while units(name)>budget or len((name+suffix).encode('utf-8'))>255: name=name[:-1]
        return (name.rstrip(' .') or 'T')+suffix
    def export(self,destination,full_ein=False,overwrite=False):
        destination=Path(destination)
        if destination.suffix.lower()!='.docx': raise CertificateError('Choose a DOCX output filename.')
        resolved=destination.resolve()
        if resolved.is_relative_to(self.root.resolve()) or resolved.is_relative_to(DEFAULT_SOURCE.parent.resolve()) or resolved.is_relative_to((self.registry.path.parent/'backups').resolve()) or resolved.is_relative_to(self.registry.exhibit_root().resolve()):
            raise CertificateError('Export separately from working masters and protected templates.')
        if destination.exists():
            if digest(destination) in (SOURCE_SHA256,LEDGER_SOURCE_SHA256,DEFAULT_SOURCE_SHA256,FOREIGN_EXPORT_SHA256): raise CertificateError('The protected source cannot be replaced by an export.')
            if not overwrite: raise CertificateError('Confirm replacement of the existing ordinary export, or choose another filename.')
            if zipfile.is_zipfile(destination):
                with zipfile.ZipFile(destination) as package:
                    if has_package_signature(package.namelist()):
                        raise CertificateError('The destination contains a digital signature. Choose a new filename.')
            if list(destination.parent.glob('~$'+destination.name[2:])) or (destination.parent/('.~lock.'+destination.name+'#')).exists():
                raise CertificateError('Close the existing export in your document editor before replacing it.')
        self.refresh()  # Stored master always remains masked.
        self._resolve(destination,full_ein)
        return destination
