# SPDX-License-Identifier: MPL-2.0
"""Offline reference JSON plus a private, atomic personal overlay. No SQLite schema."""
import copy,json,os,sys,tempfile,uuid
from pathlib import Path
from .runtime_paths import safe_local_path

FIELDS=('id','term','display_label','synonyms','primary_summary','context_notes','supplemental',
        'related_terms','contrasted_with','primary_sources','jurisdiction','review_status','legal_verification','editorial')


def reference_path():
    if getattr(sys,'frozen',False):
        bundle=Path(sys._MEIPASS)
        reference=bundle/'resources'/'glossary'/'glossary_reference.json'
        if sys.platform=='darwin' and bundle.name=='Frameworks' and bundle.parent.name=='Contents':
            # PyInstaller links its read-only resources between Frameworks and Resources.
            reference=reference.resolve()
            if not reference.is_relative_to(bundle.parent.resolve()):
                raise ValueError('The bundled glossary points outside the application.')
        return reference
    return Path(__file__).with_name('glossary_reference.json')


def read_json(path):
    path=safe_local_path(Path(path))
    if path.stat().st_size>8*1024*1024:raise ValueError('Glossary JSON exceeds the 8 MiB limit.')
    return json.loads(path.read_text(encoding='utf-8-sig'))


def validate_entry(raw):
    if not isinstance(raw,dict) or any(k in raw for k in ('source_definition_ocr','raw_ocr','source_text')):
        raise ValueError('Import edited vocabulary, not private OCR research files.')
    row={key:copy.deepcopy(raw[key]) for key in FIELDS if key in raw}
    if not isinstance(row.get('id'),str) or not row['id'].strip() or not isinstance(row.get('term'),str) or not row['term'].strip():
        raise ValueError('Each entry needs a permanent ID and a term.')
    for key in ('display_label','primary_summary','jurisdiction','review_status','legal_verification'):
        if key in row and not isinstance(row[key],str):raise ValueError(key+' must be text.')
    if row.get('supplemental') is not None and not isinstance(row['supplemental'],str):raise ValueError('Supplemental interpretation must be text.')
    for key in ('synonyms','related_terms','contrasted_with'):
        row.setdefault(key,[])
        if not isinstance(row[key],list) or any(not isinstance(v,str) for v in row[key]):raise ValueError(key+' must be a list of terms.')
    for key in ('context_notes','primary_sources'):
        row.setdefault(key,[])
        if not isinstance(row[key],list) or any(not isinstance(v,dict) for v in row[key]):raise ValueError(key+' must be a list of records.')
        for record in row[key]:
            if any(not isinstance(record.get(field,''),(str,int,float)) for field in ('source_id','title','note','jurisdiction','url','printed_page')):
                raise ValueError('Citation and context fields must contain ordinary text or page numbers.')
    if not str(row.get('primary_summary','')).strip() and not str(row.get('supplemental') or '').strip():
        raise ValueError('Enter a definition or a clearly labeled supplemental interpretation.')
    row.setdefault('primary_summary','');row.setdefault('review_status','needs_review')
    row.setdefault('legal_verification','not_verified');row.setdefault('supplemental',None)
    row['term']=row['term'].strip();row.setdefault('display_label',row['term'])
    return row


def atomic_json(path,value):
    path=safe_local_path(Path(path));path.parent.mkdir(parents=True,exist_ok=True);temporary=None
    try:
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,prefix='.glossary-',suffix='.tmp',delete=False) as stream:
            temporary=Path(stream.name);json.dump(value,stream,ensure_ascii=False,indent=2);stream.write('\n');stream.flush();os.fsync(stream.fileno())
        os.replace(temporary,path)
    finally:
        if temporary and temporary.exists():temporary.unlink()


from .session_recovery import managed_change

class Glossary:
    def __init__(self,data_root,reference=None,*,session=None):
        self.session=session
        self.path=safe_local_path(Path(data_root)/'glossary'/'owner.json')
        self.reference=Path(reference) if reference else reference_path();self.reload()

    def reload(self):
        seed=read_json(self.reference)
        if not isinstance(seed,dict) or seed.get('schema_version')!=1:raise ValueError('Unsupported reference glossary version.')
        if not isinstance(seed.get('source_register',{}),dict) or any(not isinstance(v,dict) for v in seed.get('source_register',{}).values()):raise ValueError('Invalid glossary source register.')
        self.metadata={k:v for k,v in seed.items() if k!='entries'}
        rows=[validate_entry(e) for e in seed['entries']]
        self.base={e['id']:e for e in rows}
        if len(rows)!=len(self.base):raise ValueError('Duplicate reference glossary IDs.')
        overlay=read_json(self.path) if self.path.exists() else dict(schema_version=1,overrides={},hidden=[])
        if not isinstance(overlay,dict) or overlay.get('schema_version')!=1 or not isinstance(overlay.get('overrides'),dict) or not isinstance(overlay.get('hidden'),list):raise ValueError('Unsupported personal glossary. Original file was preserved.')
        self.overrides={key:validate_entry(row) for key,row in overlay['overrides'].items()}
        if any(k!=r['id'] for k,r in self.overrides.items()):raise ValueError('A personal glossary entry has a mismatched ID.')
        if any(not isinstance(key,str) for key in overlay['hidden']):raise ValueError('Invalid hidden glossary IDs.')
        self.hidden=set(overlay['hidden']);self._index()

    def _index(self):
        self.entries={k:copy.deepcopy(v) for k,v in {**self.base,**self.overrides}.items() if k not in self.hidden}
        sources=self.metadata.get('source_register',{})
        self.text={k:(json.dumps(v,ensure_ascii=False)+' '+json.dumps([sources.get(c.get('source_id'),{}) for c in v['primary_sources']+v['context_notes']],ensure_ascii=False)).casefold() for k,v in self.entries.items()}

    @managed_change
    def _commit(self,overrides,hidden):
        atomic_json(self.path,dict(schema_version=1,overrides=overrides,hidden=sorted(hidden)))
        self.overrides=overrides;self.hidden=hidden;self._index()

    def search(self,query=''):
        query=query.strip().casefold();words=query.split()
        matches=[v for key,v in self.entries.items() if all(w in self.text[key] for w in words)]
        def rank(e):
            term=e['term'].casefold();aliases=[s.casefold() for s in e['synonyms']]
            priority=0 if query==term else 1 if query in aliases else 2 if query in term else 3
            return priority,term,e['id']
        return sorted(matches,key=rank)

    def find(self,term):
        if term in self.entries:return self.entries[term]
        matches=self.search(term)
        return next((e for e in matches if term.casefold() in [e['term'].casefold(),*[s.casefold() for s in e['synonyms']]]),None)

    def save(self,values,key=None):
        key=key or str(uuid.uuid4())
        row=validate_entry(dict(values,id=key));row['review_status']='owner_edited';row['legal_verification']='not_verified'
        if any(e['id']!=key and e['term'].casefold()==row['term'].casefold() and e['primary_summary'].strip().casefold()==row['primary_summary'].strip().casefold() and (e.get('supplemental') or '').strip().casefold()==(row.get('supplemental') or '').strip().casefold() for e in self.entries.values()):
            raise ValueError('This term and explanation already exist. Edit the existing entry or describe a distinct meaning.')
        row['editorial']={'owner_modified':True,'public_release_approved':False}
        overrides=copy.deepcopy(self.overrides);overrides[key]=row
        self._commit(overrides,self.hidden-{key});return key

    def delete(self,key):
        overrides=copy.deepcopy(self.overrides);overrides.pop(key,None)
        hidden=self.hidden|{key} if key in self.base else self.hidden-{key}
        self._commit(overrides,hidden)

    def import_file(self,path):
        payload=read_json(path)
        if not isinstance(payload,dict) or payload.get('schema_version')!=1 or payload.get('kind')!='trustledger-personal-glossary':
            raise ValueError('Select an exported TrustLedger glossary JSON. Private OCR/research indexes are not production vocabulary.')
        rows=[validate_entry(row) for row in payload.get('entries',[])]
        if len({r['id'] for r in rows})!=len(rows):raise ValueError('Duplicate IDs in imported glossary; nothing was changed.')
        concepts={}
        for row in [*self.entries.values(),*rows]:
            if row['id'] in {r['id'] for r in rows} and row not in rows:continue
            concept=(row['term'].casefold(),row['primary_summary'].strip().casefold(),(row.get('supplemental') or '').strip().casefold())
            if concept in concepts and concepts[concept]!=row['id']:raise ValueError('Duplicate term and meaning under different IDs; review the import before trying again.')
            concepts[concept]=row['id']
        hidden=payload.get('hidden',[])
        if not isinstance(hidden,list) or any(not isinstance(k,str) for k in hidden):raise ValueError('Invalid hidden entries.')
        overrides=copy.deepcopy(self.overrides)
        for row in rows:
            row['review_status']='owner_imported';row['legal_verification']='not_verified'
            row['editorial']={'owner_modified':True,'public_release_approved':False};overrides[row['id']]=row
        self._commit(overrides,(self.hidden|set(hidden))-{row['id'] for row in rows});return len(rows)

    def export_file(self,path):
        path=Path(path)
        if path.exists():raise ValueError('Choose a new filename; existing glossary exports are not replaced.')
        if path.resolve() in (self.path.resolve(),self.reference.resolve()):raise ValueError('Export to a separate file.')
        payload=dict(schema_version=1,kind='trustledger-personal-glossary',entries=list(self.entries.values()),hidden=sorted(self.hidden))
        # Exclusive creation; never replace an existing file even after a picker race.
        with path.open('x',encoding='utf-8') as stream:json.dump(payload,stream,ensure_ascii=False,indent=2)
