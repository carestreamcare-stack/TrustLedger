# SPDX-License-Identifier: MPL-2.0
"""One concise removal review shared by document records."""
import sqlite3
from tkinter import ttk
from .ui import Form, public_error


class RemovalDialog(Form):
    def __init__(self,app,trust_id,kind,key,owner=None,after=None):
        self.trust_id=trust_id;self.kind=kind;self.key=key;self.after_removed=after
        self.review=app.registry.removal_summary(trust_id,kind,key)
        super().__init__(app,'Delete '+kind.title(),owner=owner)
        row=self.review['record']
        title=row.get('description') or row.get('subject') or row.get('text') or kind.title()
        text=title+'\n\nRemove this record and '+str(len(self.review['links']))+' related association(s).'
        if self.review['links']:text+='\n'+'\n'.join('• '+r['summary'] for r in self.review['links'])
        if kind=='minute':text+=' Its '+str(len(self.review['records'])-1)+' resolutions and participant selections will also be removed.'
        if self.review['children']:text+=' Supporting Exhibits will be retained and promoted to new primary numbers.'
        text+=' Other identities, Exhibits and source files remain unchanged. Numbered Minutes/Resolutions will not be renumbered. A deletion log preserves the removed record and history.'
        ttk.Label(self.body,text=text,wraplength=560,justify='left').pack(fill='x')
        self.field('reason','Explanation (optional)',text=True)
        self.save_button.configure(text='Delete '+kind.title())

    def save(self):
        try:warnings=self.app.registry.remove_document_record(self.trust_id,self.kind,self.key,self.values()['reason'],True,review=self.review)
        except (OSError,ValueError,sqlite3.Error) as exc:self.status.set(public_error(exc));return
        self.destroy()
        if self.after_removed:self.after_removed(warnings)
