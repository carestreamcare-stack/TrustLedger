# SPDX-License-Identifier: MPL-2.0
"""One current-state report shared by the read-only preview and XLSX export."""
from contextlib import closing
from datetime import date
from .minutes import ROLE_LABELS


def continuity_report(registry,trust_id,as_of=None):
    from .trustee_roles import serving_trustee
    day=as_of or date.today().isoformat()
    sections={name:[] for name in ('Current trustees','Successors and conditional roles',
              'Current oversight and appointment roles','Current recorded signatories','Other and historical roles')}
    evidence={}
    with closing(registry.connect()) as db:
        links=db.execute("""SELECT l.relationship_id,l.entry_id FROM schedule_links l
            JOIN schedule_entries e ON e.id=l.entry_id JOIN schedules s ON s.id=e.schedule_id
            WHERE s.trust_id=? AND l.relationship_id IS NOT NULL AND e.active=1 AND e.deleted_at=''
              AND s.active=1 AND s.deleted_at=''""",(trust_id,)).fetchall()
    entry_links={}
    for relationship_id,entry_id in links:
        if entry_id not in entry_links:entry_links[entry_id]=registry.schedule_links(entry_id)
        evidence.setdefault(relationship_id,[]).extend(entry_links[entry_id])
    for row in registry.relationships(trust_id=trust_id,rel_type='role'):
        label=row['label']
        key=label.casefold()
        identity=registry.get(row['target_id'])
        current=registry._current_relationship(row,identity,day)
        state=row['continuity_state']
        if row['end_date'] and row['end_date']<day:
            status='Ended'
        elif state:
            status=state
        else:
            status='Active' if current and (row['start_date'] or row['effective_date']) else 'Not confirmed current'
        if serving_trustee(row,identity,day):
            section='Current trustees'
        elif status!='Ended' and (state in ('Designated','Conditional') or key in ('successor trustee','successor protector')):
            section='Successors and conditional roles'
            if not state:status='Recorded successor title'
        elif status=='Active' and key in ('protector','appointing authority','supervisory authority'):
            section='Current oversight and appointment roles'
        elif status=='Active' and key=='authorized account signatory':
            section='Current recorded signatories'
        else:
            section='Other and historical roles'
        details=[f"{identity['name']} | {ROLE_LABELS.get(key,label)} | {status}"]
        for field,caption in (('succession_priority','Priority'),('activation_condition','Condition'),
                              ('supporting_reference','Supporting reference'),('notes','Notes')):
            if row[field]:details.append(f'{caption} — {row[field]}')
        if section=='Successors and conditional roles' and not row['succession_priority']:
            details.append('Priority — unrecorded')
        if state=='Conditional' and not row['activation_condition']:
            details.append('Condition — unrecorded')
        linked=[]
        for link in evidence.get(row['id'],()):
            kind=link['kind']
            if kind in ('minute','resolution','exhibit'):
                linked.append('Schedule-linked evidence — '+link['label'])
            elif key=='authorized account signatory' and kind=='identity' and registry.get(link['target_id'])['kind']=='asset':
                linked.append('Schedule-linked asset — '+link['label'])
        details.extend(dict.fromkeys(linked))
        start=row['start_date'] or row['effective_date']
        if start:details.append('Start — '+start)
        if row['end_date']:details.append('End — '+row['end_date'])
        sections[section].append((int(row['succession_priority'] or '1000000000'),details))
    lines=[registry.get(trust_id)['name']+' — Continuity Summary', 'As of '+day,
           'Administrative records only. Confirm authority and account access against the governing instruments and institutional records.']
    for section,rows in sections.items():
        lines.extend(('',section))
        if not rows:lines.append('No entry recorded in this section.')
        for _,details in sorted(rows,key=lambda record:(record[0],record[1][0].casefold())):
            lines.append('  '+'\n  '.join(details))
    return '\n'.join(lines)+'\n'


def schedule_report(registry,trust_id,as_of=None,schedule_id=None):
    day=as_of or date.today().isoformat()
    report=dict(trust_name=registry.get(trust_id)['name'],as_of=day,sections=[dict(definition=definition,rows=registry.schedule_view(definition['id'],as_of=day)) for definition in registry.schedules(trust_id) if schedule_id is None or definition['id']==schedule_id])
    from .document_colors import reference_spans
    from .completeness import status
    from .runtime_paths import development_composer_enabled
    composed=development_composer_enabled(registry)
    if composed:from .demo_schedule_composer import blocks,document_path
    for section in report['sections']:
        if composed:
            key=section['definition']['id']
            # Opening an older dataset never replaces its formal entries with an
            # empty authored body. load also rejects a missing previously saved body.
            from .demo_schedule_composer import load
            load(registry,key)
            if document_path(registry,key).exists():section['composition']=blocks(registry,key)
        for row in section['rows']:
            for link in row['links']:link['spans']=reference_spans(registry,link)
            for member in row['members']:
                state=status(registry,'identity',member['id']);member['color']=state[0] if state else None
    return report


def linked_spans(links,separator):
    spans=[];offset=0
    for link in links:
        spans.extend((a+offset,b+offset,c) for a,b,c in link.get('spans',[]));offset+=len(link['label'])+len(separator)
    return spans


def report_blocks(report):
    blocks=[]
    for section in report['sections']:
        definition=section['definition'];heading='Schedule '+definition['identifier']+(' — '+definition['title'] if definition['title'] else '')
        blocks.append(dict(kind='heading',text=heading))
        if 'composition' in section:
            blocks.extend(section['composition']);continue
        rows=[row for row in section['rows'] if row.get('legacy_notes',True) or row['origin']=='Group' or row['description'].strip() or row['links']]
        if not rows:blocks.append(dict(kind='body',text='No recorded entries.'))
        for number,row in enumerate(rows,1):
            text=str(number)+'. '+row['description']
            spans=[];prefix=len(str(number))+2
            if row['origin']!='Group' and row['description']=='; '.join(l['label'] for l in row['links']):
                spans=[(a+prefix,b+prefix,c) for a,b,c in linked_spans(row['links'],'; ')]
            if row['members']:
                for member in row['members']:
                    start=len(text)+3
                    text+='\n• '+member['name']+' — '+', '.join(ROLE_LABELS.get(role,role[:1].upper()+role[1:]) for role in member['roles'])
                    if member.get('color'):spans.append((start,start+len(member['name']),member['color']))
            elif row['relationships']:text+='\n'+row['relationships']
            if row['origin']=='Group':
                supporting=[link['label'] for link in row['links'] if 'id' in link]
                if supporting:
                    offset=len(text)+1;spans.extend((a+offset,b+offset,c) for a,b,c in linked_spans([l for l in row['links'] if 'id' in l],'; '));text+='\n'+'; '.join(supporting)
            elif not row.get('legacy_notes',True) and row['description']!='; '.join(l['label'] for l in row['links']):
                for link in row['links']:
                    offset=len(text)+3;text+='\n• '+link['label']
                    spans.extend((a+offset,b+offset,c) for a,b,c in link.get('spans',[]))
            if row.get('formal_notes',row['notes']):text+='\n'+row.get('formal_notes',row['notes'])
            if row['warnings']:text+='\n'+'\n'.join(row['warnings'])
            blocks.append(dict(kind='entry',text=text,spans=spans))
    return blocks
