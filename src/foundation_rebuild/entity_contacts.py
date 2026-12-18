# SPDX-License-Identifier: MPL-2.0
"""Optional UUID-owned contact snapshots in the existing immutable audit store."""
import json

FIELDS={'physical_address':'Physical address','mailing_address':'Mailing address',
        'telephone':'Telephone','email':'Email','website':'Website (optional)'}
ACTION='Entity contact information updated'


def read(db,identity_id):
    row=db.execute('SELECT after_json FROM audit_entries WHERE subject_id=? AND action=? ORDER BY recorded_at DESC,rowid DESC LIMIT 1',(identity_id,ACTION)).fetchone()
    saved=json.loads(row[0]).get('contacts',{}) if row else {}
    return {key:saved.get(key,'') for key in FIELDS}


def save(registry,db,identity_id,values):
    before=read(db,identity_id);after=dict(before)
    for key,value in values.items():
        if not isinstance(value,str):raise ValueError('Contact information must be text.')
        after[key]=value  # Preserve user-entered formatting, including multiline addresses.
    if before!=after:registry._audit(db,identity_id,{'contacts':before},{'contacts':after},ACTION)
