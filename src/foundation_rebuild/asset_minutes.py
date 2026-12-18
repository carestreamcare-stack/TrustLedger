# SPDX-License-Identifier: MPL-2.0
"""Explicit optional Minute/Asset associations, sharing the dataset transaction."""
from contextlib import closing
import hashlib,json
from .backend import now


def schema(db):
    db.execute('''CREATE TABLE IF NOT EXISTS minute_assets(
        minute_id TEXT NOT NULL REFERENCES minutes(id) ON DELETE RESTRICT,
        asset_id TEXT NOT NULL REFERENCES identities(id) ON DELETE RESTRICT,
        created_at TEXT NOT NULL,
        PRIMARY KEY(minute_id,asset_id))''')
    db.execute('''CREATE TRIGGER IF NOT EXISTS minute_asset_kind BEFORE INSERT ON minute_assets
        WHEN NOT EXISTS(SELECT 1 FROM identities WHERE id=NEW.asset_id AND kind='asset')
        BEGIN SELECT RAISE(ABORT,'Choose an Asset'); END''')
    db.execute("CREATE TRIGGER IF NOT EXISTS minute_asset_fixed BEFORE UPDATE ON minute_assets BEGIN SELECT RAISE(ABORT,'Unlink and relink endpoints'); END")


class AssetMinuteOperations:
    def _add_staged_exhibits(self,db,kind,key,exhibits):
        # Adding a non-primary reference does not change managed filenames.
        for exhibit in set(exhibits):
            raw=db.execute('SELECT trust_id FROM exhibits WHERE id=?',(exhibit,)).fetchone()
            if not raw:raise ValueError('A staged Exhibit is unavailable.')
            row=self._exhibit(db,raw[0],exhibit)
            if kind=='minute' and db.execute('SELECT trust_id FROM minutes WHERE id=?',(key,)).fetchone()[0]!=raw[0]:raise ValueError('Choose an Exhibit in the Minute’s trust.')
            pair=('minute' if kind=='minute' else 'identity',key)
            pairs=[(r['target_kind'],r['target_id']) for r in row['links']]
            if pair in pairs:continue
            primary=next(((r['target_kind'],r['target_id']) for r in row['links'] if r['id']==row['primary_link_id']),None)
            self._set_exhibit_links(db,row,pairs+[pair],primary)
            db.execute('UPDATE exhibits SET modified_at=? WHERE id=?',(now(),exhibit))
            self._history(db,exhibit,row,self._exhibit(db,raw[0],exhibit),'Linked saved '+kind)

    def _save_asset_minutes(self,db,kind,key,targets,baseline=None):
        own,other=('asset_id','minute_id') if kind=='asset' else ('minute_id','asset_id')
        targets=set(targets)
        old={r[0] for r in db.execute('SELECT '+other+' FROM minute_assets WHERE '+own+'=?',(key,))}
        if baseline is not None:
            added=targets-set(baseline);removed=set(baseline)-targets
            current={r[0]:r[1] for r in db.execute('SELECT '+other+',created_at FROM minute_assets WHERE '+own+'=?',(key,))}
            if any(current.get(t)!=baseline.get(t) for t in added|removed):
                raise ValueError('Direct relationships changed in another editor. Reopen this record and review the intended links before saving.')
            targets=(old|added)-removed
        for target in targets-old:
            asset,minute=(key,target) if kind=='asset' else (target,key)
            a=self._get(db,asset);m=db.execute('SELECT trust_id FROM minutes WHERE id=?',(minute,)).fetchone()
            if not a or a.get('kind')!='asset' or not m:raise ValueError('Choose an existing Asset and Minute.')
            if db.execute('SELECT 1 FROM relationships WHERE target_id=?',(asset,)).fetchone() and not db.execute('SELECT 1 FROM relationships WHERE target_id=? AND trust_id=?',(asset,m[0])).fetchone():
                raise ValueError('The Asset must have an association with the Minute’s trust. Existing historical links are retained.')
            db.execute('INSERT INTO minute_assets VALUES(?,?,?)',(minute,asset,now()))
        for target in old-targets:db.execute('DELETE FROM minute_assets WHERE '+own+'=? AND '+other+'=?',(key,target))
        if old!=targets:
            if kind=='minute':
                trust=db.execute('SELECT trust_id FROM minutes WHERE id=?',(key,)).fetchone()[0]
                after=self._minute_snapshot(db,trust,key);before=dict(after)
                before['direct_assets']=sorted(old);after['direct_assets']=sorted(targets)
                self._minute_history(db,key,before,after,'Updated direct Asset links')
            else:self._audit(db,key,{'direct_'+other:sorted(old)},{'direct_'+other:sorted(targets)},'Updated direct Minute–Asset links')

    def direct_asset_minutes(self,kind,key,*,state=False):
        own,other=('asset_id','minute_id') if kind=='asset' else ('minute_id','asset_id')
        with closing(self.connect()) as db:
            rows=list(db.execute('SELECT '+other+',created_at FROM minute_assets WHERE '+own+'=? ORDER BY '+other,(key,)))
            return dict(rows) if state else [r[0] for r in rows]

    def _deletion_report(self,db,record_id):
        report=super()._deletion_report(db,record_id)
        count=db.execute('SELECT COUNT(*) FROM minute_assets WHERE asset_id=? OR minute_id=?',(record_id,record_id)).fetchone()[0]
        if count:report['dependencies'].append(f'Direct Minute–Asset links: {count}. Explicitly unlink before deletion; VOID retains history.')
        report['can_delete']=not report['dependencies']
        report['review_token']=hashlib.sha256((report['review_token']+json.dumps(report['dependencies'])).encode()).hexdigest()
        return report
