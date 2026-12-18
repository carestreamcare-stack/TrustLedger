# SPDX-License-Identifier: MPL-2.0
"""Small editor journal; incomplete drafts stay outside authoritative records."""
import copy
import json
import tkinter as tk
from tkinter import messagebox
import uuid

# These editors apply data; destructive review and picker dialogs are never
# automatically submitted by the application Save operation.
EDITORS={'ScheduleComposer','RecordEditor','AddForm','MinuteEditor','ResolutionEditor','ParticipantEditor',
         'ParticipantPicker','Participants','AssociationEntry','ImportReview','ScheduleDefinition','ScheduleEntryEditor','ExhibitEditor'}
LISTS=('pending_exhibits','direct_links','direct_links_base','role_items','tax_items','resolutions','participants','pairs','primary_pair','role_index','tax_index','items','current','notes_internal')
VARIABLES=('mode','use_classification','follow_up','primary','needs_follow_up',
           'role_trust','role_label','role_start','role_end','role_notes','role_acquisition','registered','represented')


def snapshot(form):
    if type(form).__name__=='Participants':return dict(values={},extras={'participant_draft':form.draft()},variables={})
    if type(form).__name__=='ScheduleComposer':return dict(values={},extras={'composition':form.current()},variables={})
    values=form.values()
    extras={name:copy.deepcopy(getattr(form,name)) for name in LISTS if hasattr(form,name)}
    if getattr(form,'composer',None) is not None:extras['composition']=form.composer.current()
    if getattr(form,'composer',None) is not None and hasattr(form.composer,'section_draft'):extras['minute_section_draft']=form.composer.section_draft()
    variables={name:getattr(form,name).get() for name in VARIABLES if isinstance(getattr(form,name,None),tk.Variable)}
    tax=getattr(form,'tax',None)
    if tax is not None:extras['tax']=tax.values()
    if type(form).__name__=='ParticipantPicker':extras['picked_entity']=list(form.tree.selection())
    if type(form).__name__=='AddForm':extras['picked_existing']=list(form.picker.selection())
    return dict(values=values,extras=extras,variables=variables)


def register(form):
    if type(form).__name__ not in EDITORS:return
    if hasattr(form,'draft_id'):return
    app=form.app
    if not hasattr(app,'recovery_editors'):app.recovery_editors=[]
    form.draft_id=uuid.uuid4().hex;form.draft_initial=snapshot(form)
    if type(form).__name__=='ImportReview':form.draft_initial=None
    app.recovery_editors.append(form)


def live(app):
    return [form for form in getattr(app,'recovery_editors',[]) if not getattr(form,'_destroying',False) and form.winfo_exists()]


def journal(app,event=None):
    if getattr(app,'restoring_editors',False) or app.session.closed:return
    forms=live(app)
    dirty=any(snapshot(form)!=form.draft_initial for form in forms)
    editors=[]
    for form in forms if dirty else []:
        state=snapshot(form)
        identity=getattr(form,'identity',{}) or {};row=getattr(form,'row',{}) or {}
        parent=getattr(form,'relationship_origin',None) or getattr(form,'editor',None) or (form.master if type(form.master).__name__=='MinuteEditor' else None)
        editors.append(dict(type=type(form).__name__,token=form.draft_id,parent=getattr(parent,'draft_id',None),
            trust=getattr(form,'trust_id',app.selected_trust),identity=identity.get('id'),kind=getattr(form,'kind',None),
            minute=getattr(form,'minute_id',None),schedule=getattr(form,'schedule_id',None),key=getattr(form,'key',None),
            row=row.get('id'),record_key=getattr(form,'record_key',None),assets=getattr(form,'assets',False),index=getattr(form,'index',None),
            relationships=getattr(form,'manage_roles',False),related_return=getattr(form,'related_return',False),source=str(form.source) if getattr(form,'source',None) else None,state=state))
    editors.extend(getattr(app,'unrestored_drafts',[]))
    # Refresh the journal's generation association even if only records changed.
    signature=json.dumps([app.session.state['current'],editors],sort_keys=True)
    if signature==getattr(app,'draft_signature',None):return
    try:
        app.session.journal_drafts(editors);app.draft_signature=signature
    except OSError as exc:
        app.session.last_error='Editor recovery journal failed: '+str(exc)


def apply(app):
    if getattr(app,'unrestored_drafts',[]):
        messagebox.showwarning('Recovered drafts','Review the preserved editor journal before saving. You can discard the session to return to the last Save.',parent=app)
        return False
    for form in reversed(live(app)):
        if snapshot(form)==form.draft_initial:continue
        applied=form.save(confirm=True) if type(form).__name__=='MinuteEditor' else form.save()
        if form.winfo_exists():
            # MinuteEditor intentionally stays open after applying a valid Minute.
            if type(form).__name__ in ('MinuteEditor','ScheduleComposer') and applied:
                form.draft_initial=snapshot(form)
            else:
                form.lift();form.focus_set()
                return False
    journal(app)
    return True


def restore(app):
    drafts=copy.deepcopy(app.session.drafts)
    if not drafts:return
    app.restoring_editors=True;opened={};failed=[]
    try:
        from .ui import RecordEditor,AddForm,AssociationEntry
        from .minutes_ui import MinuteEditor,ResolutionEditor,ParticipantEditor,ParticipantPicker
        from .schedules_ui import ScheduleDefinition,ScheduleEntryEditor
        from .exhibits_ui import ExhibitEditor,ImportReview
        for draft in drafts:
            try:
                kind=draft['type'];trust=draft.get('trust')
                if trust:app.select_trust(trust)
                if kind=='ScheduleComposer':
                    from .runtime_paths import development_composer_enabled
                    if not development_composer_enabled(app.registry):raise ValueError('This editor requires the marked source development environment.')
                    from .demo_schedule_composer import open_composer
                    form=open_composer(app,draft['schedule'])
                    form.text.load(draft['state']['extras']['composition']['nodes'],reset=True)
                    form.title_value.set(draft['state']['extras']['composition']['title'])
                elif kind=='RecordEditor':form=RecordEditor(app,app.registry.get(draft['identity']) if draft.get('identity') else None,relationships=draft.get('relationships',False),kind=draft.get('kind') or 'trust',owner=opened.get(draft.get('parent')))
                elif kind=='AssociationEntry':
                    parent=opened.get(draft.get('parent'))
                    if parent is None:raise ValueError('Parent Asset draft unavailable.')
                    parent.relationship_manager.show();form=AssociationEntry(parent)
                elif kind=='AddForm':form=AddForm(app,draft['assets'])
                elif kind=='MinuteEditor':form=MinuteEditor(app,draft.get('minute'))
                elif kind=='ScheduleDefinition':form=ScheduleDefinition(app.schedules_panel,app.registry.schedule(draft['row']) if draft.get('row') else None)
                elif kind=='ScheduleEntryEditor':form=ScheduleEntryEditor(app,draft['schedule'],draft.get('key'))
                elif kind=='ExhibitEditor':form=ExhibitEditor(app.exhibits_panel,app.registry.get_exhibit(trust,draft['row']) if draft.get('row') else None,draft.get('source'))
                elif kind=='ImportReview':form=ImportReview(app.exhibits_panel,[item['source'] for item in draft['state']['extras']['items']],opened.get(draft.get('parent')))
                elif kind=='Participants':
                    from .minute_sections import Participants
                    parent=opened.get(draft.get('parent'))
                    if parent is None:raise ValueError('Parent Minute draft is unavailable.')
                    form=Participants(parent,draft.get('kind') or 'attendee')
                elif kind=='ParticipantPicker':
                    parent=opened.get(draft.get('parent'))
                    if parent is None:raise ValueError('Parent Minute draft is unavailable.')
                    form=ParticipantPicker(parent,draft['kind'])
                elif kind in ('ResolutionEditor','ParticipantEditor'):
                    parent=opened.get(draft.get('parent'))
                    if parent is None:raise ValueError('Parent Minute draft is unavailable.')
                    index=draft.get('index')
                    if draft.get('record_key'):
                        from .demo_minute_composer import token
                        rows=parent.resolutions if kind=='ResolutionEditor' else parent.participants
                        index=next((i for i,row in enumerate(rows) if token(row)==draft['record_key']),None)
                        if index is None:raise ValueError('The edited Minute member is unavailable.')
                    form=parent.open_resolutions(index,add=index is None) if kind=='ResolutionEditor' else ParticipantEditor(parent,index)
                else:raise ValueError('Unknown editor type.')
                if draft.get('related_return'):
                    parent=opened.get(draft.get('parent'))
                    if parent is None:raise ValueError('Original relationship editor unavailable.')
                    from .relationships_ui import restore_return
                    restore_return(parent,form)
                app.update_idletasks()  # Form.fit registers its initial state.
                state=draft['state']
                for name,value in state['variables'].items():getattr(form,name).set(value)
                for name,value in state['values'].items():
                    if name in form.vars:form.vars[name].set(value)
                    elif name in form.texts:form.texts[name].delete('1.0','end');form.texts[name].insert('1.0',value)
                for name,value in state['extras'].items():
                    if name=='participant_draft':form.restore_draft(value);continue
                    if name=='minute_section_draft':continue
                    if name=='composition':
                        if kind=='MinuteEditor':
                            if getattr(form,'composer',None) is None:raise ValueError('Minute Composer is not enabled for this dataset.')
                            form.composer.doc=copy.deepcopy(value);form.composer.section_bindings=copy.deepcopy(value.get('minute_sections',{}));form.composer.remember_sections(value['nodes']);form.composer.text.load(value['nodes'],reset=True)
                        continue
                    elif name=='tax':
                        form.tax.kind.set(value['identifier_type']);form.tax.number.set(value['identifier_value'])
                    elif name=='picked_entity':
                        form.tree.selection_set(value);form.suggest_capacity()
                    elif name=='picked_existing':form.picker.selection_set(value)
                    else:setattr(form,name,[tuple(pair) for pair in value] if name=='pairs' else tuple(value) if name=='primary_pair' and value else value)
                if kind=='ImportReview':form.refresh(form.current or 0)
                for name in ('refresh_people','refresh_resolutions','refresh_links','render_roles','mode_changed','switch_mode'):
                    if name=='render_roles' and not hasattr(form,'role_tree'):continue
                    if hasattr(form,name):getattr(form,name)()
                if hasattr(form,'asset_links'):form.asset_links.refresh()
                if state['extras'].get('minute_section_draft') is not None:form.composer.restore_section_draft(state['extras']['minute_section_draft'])
                if kind=='RecordEditor':
                    if getattr(form,'role_index',None) is not None:form.role_tree.selection_set(str(form.role_index))
                    if getattr(form,'primary_choice',None) is not None:form.primary_choice.current(form.tax_index)
                app.update_idletasks()
                for name,value in state['variables'].items():getattr(form,name).set(value)
                form.draft_id=draft['token'];opened[draft['token']]=form
                form.status.set('Recovered editor draft. Review and apply with this form’s Save.')
            except (ValueError,KeyError,TypeError,tk.TclError) as exc:failed.append((draft,str(exc)))
        if failed:
            # Preserve unfamiliar/stale drafts verbatim rather than force invalid records.
            app.unrestored_drafts=[draft for draft,_ in failed]
            messagebox.showwarning('Some editor drafts need review','Some drafts could not be reopened. Their complete text remains in the dataset’s .trustledger-session/drafts.json file. No source record was changed.',parent=app)
    finally:app.restoring_editors=False

