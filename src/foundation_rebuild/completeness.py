# SPDX-License-Identifier: MPL-2.0
"""Calculated minimum administrative completeness; never a legal status."""
from contextlib import closing
from .entity_contacts import read

GREEN='#19733b'
RED='#982b24'


def status(registry,kind,key,trust_id=None):
    with closing(registry.connect()) as db:
        if kind=='identity':
            row=db.execute('SELECT kind FROM identities WHERE id=?',(key,)).fetchone()
            if row and row[0]=='asset':return asset_status(registry,key,trust_id)
            if not row or row[0] not in ('person','organization'):return None
            relationship=db.execute('SELECT 1 FROM relationships WHERE target_id=? LIMIT 1',(key,)).fetchone()
            contact=any(read(db,key)[k].strip() for k in ('telephone','email','physical_address','mailing_address'))
            reasons=[]
            if not relationship:reasons.append('No relationship recorded')
            if not contact:reasons.append('No telephone, email or address recorded')
        elif kind=='minute':
            if not db.execute('SELECT 1 FROM minutes WHERE id=?',(key,)).fetchone():return None
            linked=db.execute("SELECT 1 FROM minute_participants WHERE minute_id=? AND kind IN ('attendee','signatory') LIMIT 1",(key,)).fetchone()
            reasons=[] if linked else ['No attendee or signatory linked']
        elif kind=='exhibit':
            raw=db.execute('SELECT * FROM exhibits WHERE id=?',(key,)).fetchone()
            if not raw:return None
            row=dict(raw);available=False
            if row.get('file_mode')!='manual':
                try:
                    from .exhibits import file_path
                    from .record_refinement import managed_exhibit_path,claimed_by_another
                    path=managed_exhibit_path(registry.exhibit_root(),row)
                    if claimed_by_another(db,row,path):raise ValueError('File belongs to another Exhibit.')
                    with file_path(path).open('rb') as stream:stream.read(1)
                    available=True
                except (OSError,ValueError):pass
            reasons=[] if available else ['No accessible attached file']
        else:return None
    return (RED,'; '.join(reasons)) if reasons else (GREEN,'')


def reference(registry,key):
    """Resolve permanent UUIDs, including a relationship's target Entity."""
    with closing(registry.connect()) as db:
        for table,kind in (('identities','identity'),('minutes','minute'),('exhibits','exhibit')):
            if db.execute('SELECT 1 FROM '+table+' WHERE id=?',(key,)).fetchone():return kind,key
        row=db.execute('SELECT target_id FROM relationships WHERE id=?',(key,)).fetchone()
        if row:return 'identity',row[0]
        row=db.execute('SELECT minute_id FROM minute_resolutions WHERE id=?',(key,)).fetchone()
        return ('minute',row[0]) if row else None


def asset_status(registry,key,trust_id=None):
    with closing(registry.connect()) as db:
        trusts=[trust_id] if trust_id else [r[0] for r in db.execute('SELECT DISTINCT trust_id FROM relationships WHERE target_id=?',(key,))]
        if not trusts:
            trusts=[r[0] for r in db.execute('SELECT DISTINCT m.trust_id FROM minutes m JOIN minute_assets a ON a.minute_id=m.id WHERE a.asset_id=?',(key,))]
        if not trusts:return RED,'No trust association recorded'
        reasons=[]
        for trust in trusts:
            minute=db.execute('SELECT 1 FROM minute_assets a JOIN minutes m ON m.id=a.minute_id WHERE a.asset_id=? AND m.trust_id=? AND m.is_void=0 LIMIT 1',(key,trust)).fetchone()
            exhibits=[r[0] for r in db.execute('SELECT e.id FROM exhibit_links l JOIN exhibits e ON e.id=l.exhibit_id WHERE l.identity_id=? AND e.trust_id=?',(key,trust))]
            attached=any(status(registry,'exhibit',e)[0]==GREEN for e in exhibits)
            if not minute or not attached:reasons.append('Trust '+trust+': '+', '.join(x for x,missing in [('no directly linked non-VOID Minute',not minute),('no directly linked accessible Exhibit',not attached)] if missing))
        return (RED,'; '.join(reasons)) if reasons else (GREEN,'')


def explanation(registry,key,trust_id=None):
    """Selected-record explanation from the same calculated status as its color."""
    result=status(registry,'identity',key,trust_id)
    if not result or not result[1]:return ''
    reason=result[1]
    for trust in registry.trusts():reason=reason.replace('Trust '+trust['id']+':',trust['name']+':')
    return reason
