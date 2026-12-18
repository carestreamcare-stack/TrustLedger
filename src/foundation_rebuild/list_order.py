# SPDX-License-Identifier: MPL-2.0
"""Shared row reordering for explicitly ordered presentation lists only."""
def enable_reordering(tree, move):
    """Call move(source_iid, target_iid) on drop; Alt+arrows move one row."""
    dragged=[None]
    def press(event):
        dragged[0]=tree.identify_row(event.y) if tree.identify_region(event.x,event.y) in ('cell','tree') else None
    def release(event):
        source=dragged[0];dragged[0]=None
        target=tree.identify_row(event.y)
        if source and target and source!=target and tree.exists(source):move(source,target)
    def keyboard(direction):
        selected=tree.selection();rows=tree.get_children()
        if selected and selected[0] in rows:
            index=rows.index(selected[0]);target=index+direction
            if 0<=target<len(rows):move(selected[0],rows[target])
        return 'break'
    tree.bind('<ButtonPress-1>',press,add='+')
    tree.bind('<ButtonRelease-1>',release,add='+')
    tree.bind('<Alt-Up>',lambda e:keyboard(-1),add='+')
    tree.bind('<Alt-Down>',lambda e:keyboard(1),add='+')


def reordered(values,source,target):
    result=list(values);result.insert(target,result.pop(source));return result
