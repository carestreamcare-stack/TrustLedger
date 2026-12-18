# SPDX-License-Identifier: MPL-2.0
"""Shared native text editing and Windows Explorer file-drop support."""
import sys
import tkinter as tk


def install_text_editing(root):
    if getattr(root,'_text_editing_installed',False):return
    root._text_editing_installed=True
    def select_all(event):
        w=event.widget
        if w.winfo_class()=='Text':w.tag_add('sel','1.0','end-1c');w.mark_set('insert','1.0')
        else:w.selection_range(0,'end');w.icursor('end')
        return 'break'
    def context(event):
        w=event.widget;w.focus_set()
        previous=getattr(w,'_text_edit_menu',None)
        if previous is not None:previous.destroy()
        menu=tk.Menu(w,tearoff=False);w._text_edit_menu=menu
        state=str(w.cget('state')) if 'state' in w.keys() else 'normal'
        for title,virtual in (('Cut','<<Cut>>'),('Copy','<<Copy>>'),('Paste','<<Paste>>')):
            menu.add_command(label=title,command=lambda v=virtual:w.event_generate(v),state='disabled' if title!='Copy' and state!='normal' else 'normal')
        menu.add_separator();menu.add_command(label='Select All',command=lambda:select_all(event))
        try:menu.tk_popup(event.x_root,event.y_root)
        finally:menu.grab_release()
        return 'break'
    for cls in ('Entry','TEntry','TCombobox','Text'):
        root.bind_class(cls,'<Control-a>',select_all)
        root.bind_class(cls,'<Control-A>',select_all)
        root.bind_class(cls,'<Button-3>',context)


def accept_windows_files(root,callback):
    """WM_DROPFILES uses only the Windows standard library; no runtime add-on."""
    if sys.platform!='win32':return False
    import ctypes
    from ctypes import wintypes
    user=ctypes.windll.user32;shell=ctypes.windll.shell32
    # Tk's client HWND is stable. Its outer decoration HWND may be replaced as
    # Tk maps/restyles the window; registering that temporary wrapper loses drops.
    hwnd=root.winfo_id()
    if getattr(root,'_file_drop_window',None)==hwnd:return True
    old_cleanup=getattr(root,'_file_drop_cleanup',None)
    if old_cleanup:old_cleanup()
    pointer=ctypes.c_ssize_t
    proc=ctypes.WINFUNCTYPE(pointer,wintypes.HWND,wintypes.UINT,wintypes.WPARAM,wintypes.LPARAM)
    setter=user.SetWindowLongPtrW if ctypes.sizeof(ctypes.c_void_p)==8 else user.SetWindowLongW
    setter.argtypes=[wintypes.HWND,ctypes.c_int,pointer];setter.restype=pointer
    user.CallWindowProcW.argtypes=[ctypes.c_void_p,wintypes.HWND,wintypes.UINT,wintypes.WPARAM,wintypes.LPARAM];user.CallWindowProcW.restype=pointer
    shell.DragQueryFileW.argtypes=[wintypes.HANDLE,wintypes.UINT,wintypes.LPWSTR,wintypes.UINT]
    shell.DragAcceptFiles.argtypes=[wintypes.HWND,wintypes.BOOL];shell.DragFinish.argtypes=[wintypes.HANDLE]
    previous=None
    pending=[]
    @proc
    def receive(window,message,wparam,lparam):
        if message==0x233:
            paths=[]
            try:
                for i in range(shell.DragQueryFileW(wparam,0xffffffff,None,0)):
                    size=shell.DragQueryFileW(wparam,i,None,0);buffer=ctypes.create_unicode_buffer(size+1)
                    shell.DragQueryFileW(wparam,i,buffer,size+1);paths.append(buffer.value)
            finally:shell.DragFinish(wparam)
            # Do not enter Tcl/Tk from a ctypes WndProc. A posted Windows message
            # arrives outside a Tk callback; nested Tcl calls corrupt _tkinter's
            # saved thread state on Python 3.15. Deliver from an ordinary Tk timer.
            pending.append(paths);return 0
        return user.CallWindowProcW(previous,window,message,wparam,lparam)
    previous=setter(hwnd,-4,ctypes.cast(receive,ctypes.c_void_p).value)
    if not previous:raise OSError('Windows file-drop registration failed.')
    shell.DragAcceptFiles(hwnd,True)
    root._file_drop_callback=receive
    root._file_drop_window=hwnd
    stopped=False;poll_job=None
    def deliver():
        nonlocal poll_job
        poll_job=None
        try:
            while pending and not stopped:
                # Each review reserves proposed Exhibit numbers from current
                # records. Finish it before opening the next queued batch.
                if root.grab_current() is not None:break
                callback(pending.pop(0))
        finally:
            if not stopped:poll_job=root.after(50,deliver)
    poll_job=root.after(50,deliver)
    def cleanup(event=None):
        nonlocal stopped
        if not stopped and (event is None or event.widget is root):
            stopped=True
            if poll_job:
                try:root.after_cancel(poll_job)
                except tk.TclError:pass
            user.IsWindow.argtypes=[wintypes.HWND];user.IsWindow.restype=wintypes.BOOL
            if user.IsWindow(hwnd):shell.DragAcceptFiles(hwnd,False);setter(hwnd,-4,previous)
    root._file_drop_cleanup=cleanup
    root.bind('<Destroy>',cleanup,add='+')
    return True
