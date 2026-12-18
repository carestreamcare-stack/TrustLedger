# SPDX-License-Identifier: MPL-2.0
"""Small desktop integration helpers; no office application is required by core code."""
import os
import subprocess
import sys
import shutil
from pathlib import Path


class DocumentOpenError(OSError):
    pass


def _select_windows_file(path):
    """Use the Shell's file identity API; filenames are not command-line syntax."""
    import ctypes as c
    shell=c.WinDLL('shell32');ole=c.WinDLL('ole32');pidl=c.c_void_p()
    ole.CoInitializeEx.argtypes=[c.c_void_p,c.c_uint];ole.CoInitializeEx.restype=c.c_long
    ole.CoUninitialize.argtypes=[];ole.CoUninitialize.restype=None
    ole.CoTaskMemFree.argtypes=[c.c_void_p];ole.CoTaskMemFree.restype=None
    shell.SHParseDisplayName.argtypes=[c.c_wchar_p,c.c_void_p,c.POINTER(c.c_void_p),c.c_uint,c.c_void_p];shell.SHParseDisplayName.restype=c.c_long
    shell.SHOpenFolderAndSelectItems.argtypes=[c.c_void_p,c.c_uint,c.c_void_p,c.c_uint];shell.SHOpenFolderAndSelectItems.restype=c.c_long
    initialized=ole.CoInitializeEx(None,2)
    if initialized<0 and initialized!=-2147417850:raise OSError('The Windows file manager could not initialize.')
    try:
        if shell.SHParseDisplayName(str(path),None,c.byref(pidl),0,None)<0:raise OSError('The managed file could not be located by Windows.')
        if shell.SHOpenFolderAndSelectItems(pidl,0,None,0)<0:raise OSError('Windows could not show the managed file.')
    finally:
        if pidl:ole.CoTaskMemFree(pidl)
        if initialized>=0:ole.CoUninitialize()


def open_file_location(path):
    """Reveal an already validated managed file; never open its original source."""
    path=Path(path).resolve()
    if not path.parent.is_dir():raise DocumentOpenError('The managed Vault folder is missing. Restore it from your backup.')
    if not path.is_file():raise DocumentOpenError('The managed file is missing. Restore it from your backup before opening its location.')
    try:
        if sys.platform=='win32':
            try:
                _select_windows_file(path)
            except OSError:
                os.startfile(path.parent)
            return
        if sys.platform=='darwin':command=['/usr/bin/open','-R',str(path)]
        else:
            # Standard desktop interface selects the item when supported. No Python DBus package.
            if shutil.which('dbus-send'):
                try:
                    result=subprocess.run(['dbus-send','--session','--print-reply','--reply-timeout=500','--dest=org.freedesktop.FileManager1','/org/freedesktop/FileManager1','org.freedesktop.FileManager1.ShowItems','array:string:'+path.as_uri(),'string:'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=0.75,check=False)
                    if result.returncode==0:return
                except (OSError,subprocess.TimeoutExpired):pass
            command=['xdg-open',str(path.parent)]
        process=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:status=process.wait(timeout=0.5)
        except subprocess.TimeoutExpired:return
        if status:raise DocumentOpenError('The file manager could not open the Vault folder. Configure your default file manager and try again.')
    except DocumentOpenError:raise
    except OSError as exc:raise DocumentOpenError('The Vault location could not be opened. Check folder access and your default file manager. On Linux, a desktop session and xdg-open are needed.') from exc


def open_document(path):
    """Ask the OS default handler to open a local file, without shell interpolation."""
    path=Path(path).resolve()
    if not path.is_file():
        raise DocumentOpenError('The document was not found. Restore the working file before opening it.')
    try:
        if sys.platform=='win32':
            os.startfile(path)
            return
        command=['/usr/bin/open',str(path)] if sys.platform=='darwin' else ['xdg-open',str(path)]
        process=subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        # Some desktop handlers return immediately; others live as long as the
        # editor. Do not wait for the owner to finish editing or freeze the GUI.
        try:
            status=process.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            return
        if status!=0:
            raise DocumentOpenError('The system could not open the document. Configure a default DOCX editor, then try again.')
    except DocumentOpenError:
        raise
    except OSError as exc:
        raise DocumentOpenError('The document could not be opened. Check file access and configure a default DOCX editor. On Linux, a desktop session and xdg-open are needed.') from exc


def editor_locks(folder,recursive=False):
    """Recognize common Word/LibreOffice markers; not a cross-editor locking protocol."""
    folder=Path(folder)
    find=folder.rglob if recursive else folder.glob
    return any(find('~$*.docx')) or any(find('.~lock.*#'))


def open_export_directory(registry,trust_id):
    """Open the trust's ordinary local exports folder, without generating a document."""
    import uuid
    try:uuid.UUID(trust_id)
    except (ValueError,TypeError,AttributeError):raise DocumentOpenError('Choose an existing trust.') from None
    trust=registry.get(trust_id)
    if not trust or trust.get('kind')!='trust':raise DocumentOpenError('Choose an existing trust.')
    root=registry.path.parent.resolve();folder=root/'exports'/trust_id
    if not folder.resolve().is_relative_to(root):raise DocumentOpenError('The export folder redirects outside this data folder. Restore its normal local location.')
    for part in (folder.parent,folder):
        if part.is_symlink() or getattr(part,'is_junction',lambda:False)():raise DocumentOpenError('The export folder is redirected. Restore its normal local location.')
    folder.mkdir(parents=True,exist_ok=True)
    try:
        if sys.platform=='win32':os.startfile(folder)
        else:
            process=subprocess.Popen(['/usr/bin/open' if sys.platform=='darwin' else 'xdg-open',str(folder)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                if process.wait(timeout=.5):raise DocumentOpenError('The file manager could not open the export folder.')
            except subprocess.TimeoutExpired:pass
    except OSError as exc:raise DocumentOpenError('The export folder could not be opened. Check folder access and your default file manager.') from exc
    return folder
