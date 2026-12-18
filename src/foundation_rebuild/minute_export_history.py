# SPDX-License-Identifier: MPL-2.0
"""Owner-requested documentary versions, separate from working-state rollback."""
from datetime import datetime,timezone
from pathlib import Path
import hashlib,json,os,uuid
from .runtime_paths import safe_local_path

def archive(exporter,payload,destination):
    uuid.UUID(exporter.trust_id)
    root=exporter.registry.path.parent
    if Path(destination).resolve().is_relative_to((root/'generated-previews').resolve()):return
    folder=safe_local_path(root/'exports'/exporter.trust_id/'minute-history');folder.mkdir(parents=True,exist_ok=True)
    stamp=datetime.now(timezone.utc);name=stamp.strftime('%Y%m%dT%H%M%S%fZ')+'-'+(exporter.minute_id or ('minute-draft' if getattr(exporter,'export_draft',False) else 'minute-book'))+'-'+uuid.uuid4().hex
    document=folder/(name+'.docx');manifest=folder/(name+'.json')
    ids=getattr(exporter,'export_minute_ids',None) or ([exporter.minute_id] if exporter.minute_id else [])
    record=dict(format='TrustLedger Minute export',version=1,trust_id=exporter.trust_id,minute_ids=ids,exported_at=stamp.isoformat(),draft=bool(getattr(exporter,'export_draft',False)),document=document.name,sha256=hashlib.sha256(payload).hexdigest(),destination=str(Path(destination).absolute()))
    try:
        with document.open('xb') as stream:stream.write(payload);stream.flush();os.fsync(stream.fileno())
        with manifest.open('x',encoding='utf-8') as stream:json.dump(record,stream,ensure_ascii=False,indent=2);stream.flush();os.fsync(stream.fileno())
    except BaseException:
        manifest.unlink(missing_ok=True);document.unlink(missing_ok=True);raise
    return manifest

def versions(registry,trust_id,minute_id):
    folder=safe_local_path(registry.path.parent/'exports'/trust_id/'minute-history');rows=[]
    if not folder.exists():return rows
    for file in sorted(folder.glob('*.json'),reverse=True):
        record=json.loads(file.read_text(encoding='utf-8'))
        if record.get('format')!='TrustLedger Minute export' or record.get('trust_id')!=trust_id:continue
        if minute_id and minute_id not in record['minute_ids']:continue
        path=safe_local_path(folder/record['document'])
        if path.parent!=folder:raise ValueError('Invalid export-history path.')
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=record['sha256']:raise ValueError('An archived Minute export is missing or changed: '+str(path))
        rows.append({**record,'path':path})
    return rows

def show(editor):
    from .ui import Form,table,existing_form,focus_window
    from .generated_preview import GeneratedPreview,minute_blocks
    try:records=versions(editor.app.registry,editor.trust_id,editor.minute_id)
    except (OSError,ValueError,KeyError) as exc:editor.save_feedback('Export history unavailable: '+str(exc));return
    class ExportHistory(Form):
        def __init__(self):
            self.editor=editor;super().__init__(editor.app,'Minute Export History',owner=editor)
            self.rows=records
            self.tree=table(self.body,{'date':('Date Exported (local)',320),'kind':('Version',150)})
            self.tree.configure(height=4)
            for i,row in enumerate(self.rows):self.tree.insert('','end',iid=str(i),values=(datetime.fromisoformat(row['exported_at']).astimezone().strftime('%Y-%m-%d %H:%M:%S.%f %Z'),'Uncommitted draft' if row['draft'] else 'Saved Minute'))
            self.preview=GeneratedPreview(self.body,'Archived export — read only');self.preview.pack(fill='both',expand=True);self.preview.text.configure(height=14)
            self.save_button.configure(text='Preview',command=self.view);self.tree.bind('<Double-1>',lambda e:self.view());self.tree.bind('<Return>',lambda e:self.view())
            if not self.rows:self.status.set('No exports recorded for this Minute.')
        def save(self):return self.view()
        def view(self):
            if self.tree.selection():self.preview.show_blocks(minute_blocks(self.rows[int(self.tree.selection()[0])]['path'].read_bytes()))
    previous=existing_form(editor.app,'ExportHistory',lambda w:w.editor is editor)
    return focus_window(previous) if previous else ExportHistory()
