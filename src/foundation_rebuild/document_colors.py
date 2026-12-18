# SPDX-License-Identifier: MPL-2.0
"""Color only semantic, explicitly generated record identifiers."""
from copy import deepcopy
import re


def color_text_node(paragraph,node,start,length,color):
    if not color or length<=0:return
    W='{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
    import xml.etree.ElementTree as E
    run=next(r for r in paragraph.findall(W+'r') if node in list(r));at=list(paragraph).index(run)
    replacement=[]
    for child in run:
        if child.tag==W+'rPr':continue
        pieces=[(child,None)]
        if child is node:
            value=node.text or '';pieces=[]
            for text,tint in ((value[:start],None),(value[start:start+length],color),(value[start+length:],None)):
                if text:
                    t=deepcopy(node);t.text=text;t.set('{http://www.w3.org/XML/1998/namespace}space','preserve');pieces.append((t,tint))
        for content,tint in pieces:
            r=E.Element(W+'r');props=run.find(W+'rPr')
            props=deepcopy(props) if props is not None else E.Element(W+'rPr')
            if tint:
                existing=props.find(W+'color')
                if existing is None:existing=E.SubElement(props,W+'color')
                existing.set(W+'val',tint.lstrip('#').upper())
            r.append(props);r.append(deepcopy(content));replacement.append(r)
    paragraph.remove(run)
    for offset,r in enumerate(replacement):paragraph.insert(at+offset,r)


def reference_spans(registry,link):
    from .completeness import reference,status
    ref=reference(registry,link['target_id']);state=status(registry,*ref) if ref else None
    if not state:return []
    label=link['label'];start=0
    if ref[0]=='identity':name=registry.get(ref[1])['name']
    elif ref[0]=='minute':
        match=re.match(r'(?:VOID — )?(Minute \S+)',label)
        if not match:return []
        name=match.group(1);start=match.start(1)
    else:
        match=re.match(r'Exhibit \S+',label)
        if not match:return []
        name=match.group()
    return [(start,start+len(name),state[0])] if label[start:].startswith(name) else []
