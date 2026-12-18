# SPDX-License-Identifier: MPL-2.0
"""Name collision validation without merging authoritative identities."""
def normalized(value):return ' '.join(value.split()).casefold()

class DuplicateEntity(ValueError):
    def __init__(self,records):
        self.records=records
        super().__init__('An Entity of this type already has this name. Reuse it, or enter a distinguishing note for a different Entity.')

def check(db,kind,name,key=None,disambiguation=''):
    if kind not in ('person','organization','trust'):return
    rows=[dict(r) for r in db.execute('SELECT id,name,kind FROM identities WHERE kind=? AND id<>?',(kind,key or '')) if normalized(r['name'])==normalized(name)]
    for row in rows:
        note=db.execute("SELECT reason FROM audit_entries WHERE subject_id=? AND reason LIKE '%Distinct same-name Entity:%' ORDER BY recorded_at DESC LIMIT 1",(row['id'],)).fetchone()
        row['disambiguation']=note[0].split('Distinct same-name Entity:',1)[-1].strip() if note else ''
    if rows and not disambiguation.strip():raise DuplicateEntity(rows)
    return rows
