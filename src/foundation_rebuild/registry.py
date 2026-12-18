# SPDX-License-Identifier: MPL-2.0
"""Small trust-centered operations using the proven v0.2.3 registry backend."""
import sqlite3
import csv
import hashlib
import json
import shutil
import re
from datetime import date
from contextlib import closing
from pathlib import Path
from .backend import Store, DB_FILE, SCHEMA_VERSION, CATEGORIES, DETAILS, TIN_FIELDS, REL_FIELDS
from .backend import CONTINUITY_FIELDS, relationship_changes
from .platform_support import editor_locks
from .minutes import MinutesOperations
from .exhibits import ExhibitOperations, checksum, file_path
from .schedules import ScheduleOperations
from .record_refinement import RecordRefinement, managed_exhibit_path, claimed_by_another
from .session_recovery import registry_operations


class RelationshipExists(ValueError):
    def __init__(self,record,attempted=None):
        self.record=record; self.attempted=attempted
        super().__init__('An overlapping appointment for this same role already exists. Edit it, or enter dates for a separate term.')


def role_key(value): return ' '.join(value.casefold().replace(' /','/').replace('/ ','/').split())


def overlaps(first,second):
    def period(row):
        start=row.get('start_date') or row.get('effective_date') or ''
        end=row.get('end_date') or '9999-12-31'
        return ('','9999-12-31') if start>end else (start,end)
    a,b=period(first); c,d=period(second)
    return a<=d and c<=b


from .asset_minutes import AssetMinuteOperations

@registry_operations
class Registry(AssetMinuteOperations,RecordRefinement,ScheduleOperations,ExhibitOperations,MinutesOperations,Store):
    def _get(self,db,record_id):
        result=super()._get(db,record_id)
        if result and result.get('kind') in ('person','organization','trust'):
            from .entity_contacts import read
            result.update(read(db,record_id))
        return result

    def certificate_root(self): return self.path.parent/(self.path.stem+'-certificates')

    def backup_for_migration(self):
        return self.backup(allow_unresolved_exhibits=True)

    def backup(self,destination=None,*,allow_unresolved_exhibits=False):
        """Pair SQLite with local masters and optional crests; never overwrite a backup."""
        # Resolve local file IDs before copying: Windows IDs do not survive a ZIP
        # restore or copy to a different volume. Store the confidently resolved name.
        with closing(self.connect()) as current:
            if {'file_identity','file_mode'}.issubset({r[1] for r in current.execute('PRAGMA table_info(exhibits)')}):
                for raw in current.execute("SELECT * FROM exhibits WHERE file_mode='shared'").fetchall():
                    try:self.exhibit_path(dict(raw))
                    except (OSError,ValueError):pass  # The verification below reports unresolved references.
        root=self.certificate_root()
        if root.exists() and editor_locks(root,recursive=True):
            raise ValueError('Save and close Certificate masters in your document editor before backing up.')
        snapshot=super().backup(destination)
        companion=snapshot.parent/(snapshot.stem+'-certificates')
        created=False; crest_created=False; vault_created=False
        vault_root=self.exhibit_root()
        vault_companion=snapshot.parent/(snapshot.stem+'-exhibits')
        crest_root=self.path.parent/(self.path.stem+'-minute-crests')
        crest_companion=snapshot.parent/(snapshot.stem+'-minute-crests')
        issues=[];report_path=snapshot.with_suffix('.files.json');report_created=False
        try:
            if root.exists():
                if companion.exists(): raise ValueError('The backup Certificate folder already exists.')
                companion.mkdir(); created=True
                shutil.copytree(root,companion,dirs_exist_ok=True)
                if {p.relative_to(root) for p in root.rglob('*') if p.is_file()}!={p.relative_to(companion) for p in companion.rglob('*') if p.is_file()}:
                    raise ValueError('Certificate files changed during backup. Close Word and repeat.')
                for source in root.rglob('*'):
                    if source.is_file() and hashlib.sha256(source.read_bytes()).digest()!=hashlib.sha256((companion/source.relative_to(root)).read_bytes()).digest():
                        raise ValueError('A Certificate changed during backup. Close Word and repeat.')
            if crest_root.exists():
                if crest_companion.exists(): raise ValueError('The backup Minutes crest folder already exists.')
                crest_companion.mkdir(); crest_created=True
                shutil.copytree(crest_root,crest_companion,dirs_exist_ok=True)
                if {p.relative_to(crest_root) for p in crest_root.rglob('*') if p.is_file()}!={p.relative_to(crest_companion) for p in crest_companion.rglob('*') if p.is_file()}:
                    raise ValueError('A Minutes crest changed during backup. Repeat the backup.')
                for source in crest_root.rglob('*'):
                    if source.is_file() and hashlib.sha256(source.read_bytes()).digest()!=hashlib.sha256((crest_companion/source.relative_to(crest_root)).read_bytes()).digest():
                        raise ValueError('A Minutes crest changed during backup. Repeat the backup.')
            if vault_root.exists():
                if vault_companion.exists(): raise ValueError('The backup Exhibit folder already exists.')
                if vault_root.is_symlink() or any(p.is_symlink() for p in file_path(vault_root).rglob('*')):
                    raise ValueError('The Exhibit Vault contains a redirected path. Restore its local files before backup.')
                vault_companion.mkdir(); vault_created=True
                shutil.copytree(file_path(vault_root),file_path(vault_companion),dirs_exist_ok=True)
                sources={p.relative_to(file_path(vault_root)) for p in file_path(vault_root).rglob('*') if p.is_file()}
                copies={p.relative_to(file_path(vault_companion)) for p in file_path(vault_companion).rglob('*') if p.is_file()}
                if sources!=copies or any(checksum(vault_root/p)!=checksum(vault_companion/p) for p in sources):
                    raise ValueError('Exhibit files changed during backup. Close their editors and repeat.')
            with closing(sqlite3.connect(snapshot)) as saved:
                if saved.execute('PRAGMA foreign_key_check').fetchall():raise ValueError('The database backup failed foreign-key integrity verification.')
                if saved.execute("SELECT 1 FROM sqlite_master WHERE name='exhibits'").fetchone():
                    saved.row_factory=sqlite3.Row
                    for row in saved.execute('SELECT * FROM exhibits'):
                        if dict(row).get('file_mode')=='manual':continue
                        try:
                            copied=managed_exhibit_path(vault_companion,row)
                            if claimed_by_another(saved,dict(row),copied):raise ValueError('The matching file belongs to another Exhibit; this reference is unavailable.')
                            actual=checksum(copied) if file_path(copied).is_file() else None
                            problem='Missing' if actual is None else 'Modified' if actual!=row['sha256'] else ''
                        except (OSError,ValueError) as exc:
                            actual=None;problem='Unresolved: '+str(exc)
                        if problem:
                            issues.append(dict(exhibit_id=row['id'],trust_id=row['trust_id'],status=problem,recorded_sha256=row['sha256'],copied_sha256=actual))
                if issues and not allow_unresolved_exhibits:
                    raise ValueError('An Exhibit is missing or differs from its recorded checksum. No complete backup was created; retain all existing copies and review the Vault.')
            self.backup_file_report=dict(database_verified=True,available_files_copy_verified=True,complete=not issues,exhibit_issues=issues)
            if allow_unresolved_exhibits:
                with report_path.open('x',encoding='utf-8') as stream:
                    report_created=True;json.dump(self.backup_file_report,stream,indent=2)
        except Exception:
            snapshot.unlink(missing_ok=True)
            if report_created:report_path.unlink(missing_ok=True)
            if vault_created and vault_companion.resolve().parent==snapshot.parent.resolve() and not vault_companion.is_symlink():
                shutil.rmtree(file_path(vault_companion))
            if created and companion.is_dir() and companion.resolve().parent==snapshot.parent.resolve() and not companion.is_symlink():
                shutil.rmtree(companion)
            if crest_created and crest_companion.is_dir() and crest_companion.resolve().parent==snapshot.parent.resolve() and not crest_companion.is_symlink():
                shutil.rmtree(crest_companion)
            raise
        return snapshot

    def _deletion_report(self,db,record_id):
        report=super()._deletion_report(db,record_id)
        from .certificate import read_package, controls
        for manifest in self.certificate_root().glob('*/links.json'):
            try:
                data=json.loads(manifest.read_text(encoding='utf-8'))
                _,_,doc=read_package(manifest.parent/'Certificate of Trust.docx')
                references={data['trust_id']}
                references.update(key[len('tl:name:'):] for key in controls(doc) if key.startswith('tl:name:'))
                references.update(binding['id'] for binding in data['fields'].values() if isinstance(binding,dict) and binding.get('kind')=='identity')
                if record_id in references:
                    report['dependencies'].append('Certificate of Trust master: this identity is still referenced. Correct the role and refresh the master before deleting a former trustee; retain the owning trust.')
            except (ValueError,OSError,KeyError):
                report['dependencies'].append('Certificate of Trust master: damaged files must be restored before checking deletion references.')
        report['can_delete']=not report['dependencies']
        report['review_token']=hashlib.sha256((report['review_token']+json.dumps(report['dependencies'])).encode()).hexdigest()
        return report

    def __init__(self,path=None,*,data_root=None):
        from .runtime_paths import database_path_allowed,user_data_directory
        path=database_path_allowed(Path(path) if path is not None else user_data_directory()/'trustledger.sqlite3',data_root)
        previous_version=None
        if path.exists():
            with closing(sqlite3.connect(path)) as db:
                previous_version=db.execute('PRAGMA user_version').fetchone()[0]
                if previous_version not in (5,6,7,8,9,10,11,12,13,14,15,16,17,18,SCHEMA_VERSION):
                    raise ValueError('Unsupported Foundation database schema. Existing records were not changed.')
        super().__init__(path)
        # Database commit has succeeded. Only now retire verified former managed
        # copies; the dated migration backup retains the complete previous layout.
        self.migration_file_warnings=[]
        for source,target,digest in getattr(self,'_exhibit_migration_sources',[]):
            try:
                if checksum(source)==digest and checksum(target)==digest:
                    source.unlink()
                    if not any(source.parent.iterdir()):source.parent.rmdir()
            except OSError as exc:self.migration_file_warnings.append(str(source)+': '+str(exc))
        self.migration_report=None; self.migration_report_error=''
        if self.migration_backup and previous_version in (5,6,7,8,9):
            rows=self.resolution_number_mapping()
            if rows:
                report=self.migration_backup.with_suffix('.resolution-map.csv')
                try:
                    with report.open('x',encoding='utf-8',newline='') as stream:
                        writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
                    self.migration_report=report
                except OSError:
                    self.migration_report_error='Number conversion succeeded; the CSV report could not be written. The full mapping remains in the database.'

    def trusts(self):
        return self.directory(kind='trust')

    def entries(self,trust_id,assets=False):
        kind='asset_relationship' if assets else 'role'
        result=[]
        for association in self.relationships(trust_id=trust_id,rel_type=kind,include_inactive=False):
            identity=self.get(association['target_id'])
            result.append({'identity':identity,'association':association})
        return sorted(result,key=lambda r:(r['identity']['name'].casefold(),r['association']['label'].casefold()))

    def candidates(self,assets=False,search='',entity_type='All',role='All'):
        kinds={'asset'} if assets else {'person','organization','trust'}
        result=[r for r in self.directory(search=search) if r['kind'] in kinds and (entity_type=='All' or r['kind']==entity_type.lower())]
        if role!='All': result=[r for r in result if any(role_key(a['label'])==role_key(role) and a['active'] and not a['end_date'] for a in self.relationships(target_id=r['id'],rel_type='role'))]
        return result

    def overview(self,trust_id,assets=False,search='',entity_type='All',role='All',include_ended=False):
        rows=self.grouped_entries(trust_id,assets,include_ended)
        return [r for r in rows if (entity_type=='All' or r['identity']['kind']==entity_type.lower())
                and (role=='All' or any(role_key(a['label'])==role_key(role) for a in r['associations']))
                and search.casefold() in ' '.join([r['identity']['name'],r['identity'].get('notes',''),r['identity'].get('description',''),r['identity'].get('category',''),*[r['identity'].get(k,'') for k in ('telephone','email','physical_address','mailing_address','website')],*(a['label'] for a in r['associations'])]).casefold()]

    def role_vocabulary(self):
        return sorted({r['label'] for r in self.relationships(rel_type='role')},key=str.casefold)

    def global_entries(self,search='',category='All',trust_id=None,include_archived=False,*,include_documents=False):
        """Grouped identities; the existing Global UI may also request documents."""
        identities={r['id']:r for r in self.directory(include_inactive=include_archived)}
        by_target={}; by_trust={}
        for relation in self.relationships(include_inactive=include_archived):
            owner=identities.get(relation['trust_id']); target=identities.get(relation['target_id'])
            if not owner or not target: continue
            by_target.setdefault(target['id'],{}).setdefault(owner['id'],{'trust':owner,'relationships':[]})['relationships'].append(relation)
            by_trust.setdefault(owner['id'],{}).setdefault(target['id'],{'identity':target,'associations':[]})['associations'].append(relation)
        query=search.casefold().strip(); result=[]
        for identity in identities.values():
            if category!='All' and identity['kind']!=category.lower(): continue
            if trust_id and identity['id']!=trust_id and identity['id'] not in by_trust.get(trust_id,{}): continue
            groups=sorted(by_target.get(identity['id'],{}).values(),key=lambda g:g['trust']['name'].casefold())
            words=' '.join(str(identity.get(key,'')) for key in ('name','kind','notes','description','category'))
            for group in groups:
                if not trust_id or group['trust']['id']==trust_id:
                    words+=' '+group['trust']['name']+' '+' '.join(r['label'] for r in group['relationships'])
            if query and query not in words.casefold(): continue
            associated=sorted(by_trust.get(identity['id'],{}).values(),key=lambda r:r['identity']['name'].casefold()) if identity['kind']=='trust' else []
            result.append({'identity':identity,'trusts':groups,'associated':associated})
        if include_documents:
            for trust in identities.values():
                if trust['kind']!='trust' or trust_id and trust['id']!=trust_id:continue
                owner=trust['id'];trust_match=query in trust['name'].casefold()
                candidates=[]
                if category in ('All','Minute'):
                    candidates.extend(('minute',r,'Minute '+r['number']+(' (VOID)' if r['is_void'] else ''),r['subject'],r['action_date']) for r in self.minutes_for_trust(owner,'' if trust_match else search))
                if category in ('All','Exhibit'):
                    candidates.extend(('exhibit',r,'Exhibit '+r['number'],r['description'],r['created_at']) for r in self.list_exhibits(owner,search='' if trust_match else search))
                if category in ('All','Schedule','Schedule Entry'):
                    for schedule in self.schedules(owner):
                        name='Schedule '+schedule['identifier'];words=' '.join((name,schedule['title'],schedule.get('notes',''),schedule['id'],trust['name']))
                        entries=self.schedule_view(schedule['id'],search='' if query in words.casefold() else search)
                        if category!='Schedule Entry' and (not query or query in words.casefold() or entries):candidates.append(('schedule',schedule,name,schedule['title'],schedule['created_at']))
                        if category in ('All','Schedule Entry'):
                            for entry in entries:
                                record={**self.schedule_entry(entry['id']),'trust_id':owner}
                                candidates.append(('entry',record,name+' — Entry',entry['description'],entry['entry_date']))
                for kind,record,name,description,day in candidates:
                    result.append(dict(identity=dict(id=record['id'],name=name,kind='schedule entry' if kind=='entry' else kind),record_kind=kind,record=record,
                        trusts=[dict(trust=trust,relationships=[])],associated=[],summary=trust['name']+(' — '+description if description else ''),dates=day))
        return sorted(result,key=lambda r:(r['identity']['name'].casefold(),r['identity']['id']))

    @staticmethod
    def validate_relationship_dates(values,new=False,rel_type='role'):
        start=values.get('start_date',''); end=values.get('end_date','')
        required=(rel_type=='role' or values.get('label','').casefold() in ('ownership','custody')) and not values.get('continuity_state')
        if new and required and not start: raise ValueError('Enter a Start Date for this relationship (YYYY-MM-DD).')
        Store._validate(dict(start_date=start,end_date=end))
        effective=start or values.get('effective_date','')
        if effective and end and end<effective: raise ValueError('End Date cannot be before Start Date.')

    def update(self,record_id,values,reason='',*,disambiguation=''):
        existing=self.get(record_id)
        if existing and 'relationship_type' in existing:
            self.validate_relationship_dates({**existing,**values},rel_type=existing['relationship_type'])
        return super().update(record_id,values,reason,disambiguation=disambiguation)

    def end_relationship(self,record_id,end_date,reason=''):
        existing=self.get(record_id)
        if existing and 'relationship_type' in existing:
            self.validate_relationship_dates({**existing,'end_date':end_date},rel_type=existing['relationship_type'])
        return super().end_relationship(record_id,end_date,reason)

    def trust_setup(self,trust_id):
        from .trustee_roles import is_trustee_role,serving_trustee
        groups={'Grantor / Settlor':[],'Trustee':[],'Beneficiary':[]}; today=date.today().isoformat()
        for row in self.relationships(trust_id=trust_id,rel_type='role'):
            label=role_key(row['label']); group=None
            if label in ('settlor/grantor','grantor/settlor','settlor','grantor'): group='Grantor / Settlor'
            elif is_trustee_role(label): group='Trustee'
            elif label=='beneficiary': group='Beneficiary'
            identity=self.get(row['target_id'])
            if group and identity: groups[group].append((row,identity))
        result={}
        for label,rows in groups.items():
            current=[r for r,i in rows if serving_trustee(r,i,today)] if label=='Trustee' else [r for r,i in rows if r['active'] and i['active'] and (r['start_date'] or r['effective_date']) and (r['start_date'] or r['effective_date'])<=today and (not r['end_date'] or today<=r['end_date'])]
            result[label]='Recorded' if current else 'Missing' if not rows else 'Recorded — start date unrecorded' if any(not (r['start_date'] or r['effective_date']) for r,i in rows) else 'Recorded — not currently effective'
        return result

    def asset_warnings(self,asset_id):
        messages=[]
        for row in self.relationships(target_id=asset_id,rel_type='asset_relationship'):
            messages.extend(self.ownership_warnings(row,row['id']))
        return list(dict.fromkeys(messages))

    def _equivalent(self,db,rel_type,values,exclude=None):
        if not values.get('active',1): return None
        for raw in db.execute('SELECT * FROM relationships WHERE trust_id=? AND target_id=? AND relationship_type=? AND active=1',
                              (values['trust_id'],values['target_id'],rel_type)):
            row=dict(raw)
            if row['id']!=exclude and role_key(row['label'])==role_key(values['label']) and overlaps(row,values): return row
        return None

    def _insert_relationship(self,db,rel_type,values,action='Initial entry',reason=''):
        values=relationship_changes(values)
        self.validate_relationship_dates(values,new=True,rel_type=rel_type)
        existing=self._equivalent(db,rel_type,values)
        if existing: raise RelationshipExists(existing,dict(values))
        return super()._insert_relationship(db,rel_type,values,action,reason)

    def create_relationship(self,rel_type,values,reason=''):
        if rel_type not in ('role','asset_relationship') or set(values)-set(REL_FIELDS): raise ValueError('Unknown relationship fields.')
        if not all(values.get(k) for k in ('trust_id','target_id','label')): raise ValueError('Choose an entity, trust and role.')
        data=dict(values); self._validate(data)
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            return self._insert_relationship(db,rel_type,data,reason=reason)

    def grouped_entries(self,trust_id,assets=False,include_ended=False):
        grouped={}
        for row in self.entries(trust_id,assets):
            if row['association']['end_date'] and not include_ended: continue
            key=row['identity']['id']
            grouped.setdefault(key,{'identity':row['identity'],'associations':[]})['associations'].append(row['association'])
        return list(grouped.values())

    def save_entry(self,trust_id,kind,identity_values,association_values,target_id=None,association_id=None,tax_values=None,*,disambiguation=''):
        """Create/connect or edit the selected identity and association in one save."""
        if kind not in ('person','organization','trust','asset'):
            raise ValueError('Choose a person, organization or asset.')
        identity_values=dict(identity_values); association_values=dict(association_values)
        allowed={'name','notes'}|({'category','description'} if kind=='asset' else set())
        if set(identity_values)-allowed or set(association_values)-{'label','start_date','end_date','notes','supporting_reference',*CONTINUITY_FIELDS}:
            raise ValueError('Unknown entry fields.')
        self._validate(association_values)
        self.validate_relationship_dates(association_values,new=not association_id,rel_type='asset_relationship' if kind=='asset' else 'role')
        if not association_values.get('label','').strip():
            raise ValueError('Enter a role or association.')
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            trust=self._get(db,trust_id)
            if not trust or trust.get('kind')!='trust': raise ValueError('Choose a trust first.')
            existing=None
            if association_id:
                existing=self._get(db,association_id)
                if not existing or existing.get('trust_id')!=trust_id:
                    raise ValueError('Choose an association in the open trust.')
                if target_id and existing['target_id']!=target_id:
                    raise ValueError('The selected association belongs to another record.')
                target_id=existing['target_id']
            identity=self._get(db,target_id) if target_id else None
            if target_id and (not identity or identity.get('kind')!=kind):
                raise ValueError('Choose an existing record of the correct type.')
            if identity is None:
                self._validate(identity_values)
                if not identity_values.get('name','').strip(): raise ValueError('Enter a name.')
                if kind=='asset' and identity_values.get('category','other') not in CATEGORIES:
                    raise ValueError('Choose an asset category.')
                target_id=self._insert_identity(db,kind,identity_values,disambiguation=disambiguation)
            elif identity_values:
                data={**identity,**identity_values}
                from .identity_names import check
                if data['name']!=identity['name']:check(db,kind,data['name'],target_id)
                self._validate(data)
                if kind=='asset' and data['category'] not in CATEGORIES: raise ValueError('Choose an asset category.')
                db.execute('UPDATE identities SET name=?,notes=? WHERE id=?',(data['name'],data['notes'],target_id))
                if kind=='asset':
                    db.execute('UPDATE asset_profiles SET category=?,description=? WHERE identity_id=?',(data['category'],data['description'],target_id))
                after=self._get(db,target_id)
                if after!=identity: self._audit(db,target_id,identity,after,'Updated record')
            rel_type='asset_relationship' if kind=='asset' else 'role'
            if existing:
                if existing['relationship_type']!=rel_type: raise ValueError('Choose the correct association type.')
                association_values=relationship_changes(association_values,existing)
                fields=list(association_values)
                db.execute('UPDATE relationships SET '+','.join(k+'=?' for k in fields)+' WHERE id=?',
                           (*(association_values[k] for k in fields),association_id))
                after=self._get(db,association_id)
                if after!=existing: self._audit(db,association_id,existing,after,'Updated record')
            else:
                association_id=self._insert_relationship(db,rel_type,dict(association_values,trust_id=trust_id,target_id=target_id))
            if tax_values and tax_values.get('identifier_value','').strip(): self._save_tax(db,target_id,tax_values)
            return target_id,association_id

    def save_profile(self,kind,values,identity_id=None,relationships=(),taxes=(),primary_tax_id=None,*,related_minutes=None,related_base=None,disambiguation='',staged_exhibits=()):
        """One editor save; identity, role and tax changes succeed or roll back together."""
        from .entity_contacts import FIELDS,save as save_contacts
        values=dict(values);contacts={k:values.pop(k) for k in FIELDS if k in values}
        if contacts and kind not in ('person','organization','trust'):raise ValueError('Contacts belong to an Entity.')
        if kind not in DETAILS or set(values)-{'name','notes',*DETAILS[kind]}:
            raise ValueError('Unknown record fields.')
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            before=self._get(db,identity_id) if identity_id else None
            if identity_id and (not before or before.get('kind')!=kind): raise ValueError('Record is unavailable.')
            data={**(before or {}),**values}; self._validate(data)
            if kind=='asset' and data.get('category','other') not in CATEGORIES: raise ValueError('Choose an asset category.')
            if not before: identity_id=self._insert_identity(db,kind,values,disambiguation=disambiguation)
            else:
                from .identity_names import check
                if data['name']!=before['name']:check(db,kind,data['name'],identity_id,disambiguation)
                db.execute('UPDATE identities SET name=?,notes=? WHERE id=?',(data['name'],data['notes'],identity_id))
                fields=[key for key in DETAILS[kind] if key in values]
                if fields: db.execute('UPDATE '+self._profile(kind)+' SET '+','.join(k+'=?' for k in fields)+' WHERE identity_id=?',(*(data[k] for k in fields),identity_id))
                after=self._get(db,identity_id)
                if before!=after: self._audit(db,identity_id,before,after,'Updated record','Distinct same-name Entity: '+disambiguation if disambiguation else '')
            for change in relationships:
                association_id=change.get('id')
                old=self._get(db,association_id) if association_id else None
                if association_id and (not old or old.get('target_id')!=identity_id): raise ValueError('A relationship belongs to another record.')
                trust_id=change.get('trust_id')
                trust=self._get(db,trust_id)
                if not trust or trust.get('kind')!='trust': raise ValueError('Choose a trust for the relationship.')
                if old and trust_id!=old['trust_id']: raise ValueError('End the existing relationship before connecting to another trust.')
                fields={k:change.get(k,'') for k in ('label','start_date','end_date','notes')}
                fields.update({k:change[k] for k in (*CONTINUITY_FIELDS,'supporting_reference') if k in change})
                fields=relationship_changes(fields,old)
                if kind=='asset':fields['acquisition_date']=change.get('acquisition_date',(old or {}).get('acquisition_date',''))
                self._validate(fields)
                self.validate_relationship_dates({**(old or {}),**fields},new=not old,rel_type='asset_relationship' if kind=='asset' else 'role')
                if old:
                    candidate={**old,**fields}
                    ending_only=fields['label']==old['label'] and fields['start_date']==old['start_date'] and fields['end_date'] and (not old['end_date'] or fields['end_date']<=old['end_date'])
                    if not ending_only and any(candidate[k]!=old[k] for k in ('label','start_date','end_date')):
                        equivalent=self._equivalent(db,old['relationship_type'],candidate,old['id'])
                        if equivalent: raise RelationshipExists(equivalent,dict(candidate))
                    db.execute('UPDATE relationships SET '+','.join(k+'=?' for k in fields)+' WHERE id=?',(*fields.values(),association_id))
                    after=self._get(db,association_id)
                    if old!=after: self._audit(db,association_id,old,after,'Updated record')
                else: self._insert_relationship(db,'asset_relationship' if kind=='asset' else 'role',dict(fields,trust_id=trust_id,target_id=identity_id))
            for tax in taxes:
                values={key:tax[key] for key in TIN_FIELDS if key in tax}
                if values.get('identifier_value','').strip() or tax.get('id'):
                    self._save_tax(db,identity_id,values,tax.get('id'))
            if primary_tax_id: self._set_primary_tax(db,identity_id,primary_tax_id)
            if contacts:save_contacts(self,db,identity_id,contacts)
            self._add_staged_exhibits(db,'asset',identity_id,staged_exhibits)
            if related_minutes is not None:self._save_asset_minutes(db,'asset',identity_id,related_minutes,related_base)
            return identity_id
