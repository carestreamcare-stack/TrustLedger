# SPDX-License-Identifier: MPL-2.0
"""Shared read-only eligibility for general trustee projections, not authority."""
from datetime import date
import re


def is_trustee_role(label):
    # Preserve Registry's established exact aliases, rather than matching any
    # title containing Trustee. Original/successor/special titles are not proof
    # of a general appointment. Never parse free-form Notes into authority.
    label=' '.join(label.casefold().split())
    return bool(re.fullmatch(r'(?:(?:sole|co[- ]?|managing|adverse|acting|joint)\s*)?trustee',label))


def serving_trustee(relationship,identity,as_of=None):
    if not is_trustee_role(relationship['label']):return False
    if not relationship['active'] or not identity or not identity.get('active'):return False
    start=relationship.get('start_date') or relationship.get('effective_date')
    if not start:return False  # An undated legacy title does not establish service.
    try:
        day=date.fromisoformat(as_of) if as_of else date.today()
        end=relationship.get('end_date')
        return date.fromisoformat(start)<=day and (not end or day<=date.fromisoformat(end))
    except (TypeError,ValueError):return False
