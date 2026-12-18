# SPDX-License-Identifier: MPL-2.0
"""Read-only resources and explicitly selected, local writable record directories."""
import ctypes
import json
import os
from pathlib import Path
import sys
import uuid

VERSION='1.0.0'
BUILD_ID='TRUSTLEDGER-1.0.0-RC2-20261210-R2'


def application_directory():
    return Path(sys.executable).resolve().parent if getattr(sys,'frozen',False) else Path(__file__).resolve().parent


def resource_path(name):
    if Path(name).name!=name:raise ValueError('Choose a bundled resource name.')
    if getattr(sys,'frozen',False):return Path(sys._MEIPASS)/'resources'/'templates'/name
    root=Path(__file__).resolve().parent
    return (root/'templates' if (root/'templates').is_dir() else root.parent.parent/'resources'/'templates')/name


def _xdg_directory(variable, default):
    value = os.environ.get(variable)
    if value and '\0' not in value and Path(value).is_absolute():
        return Path(value)
    return default


def documents_directory():
    if sys.platform=='win32':
        # FOLDERID_Documents honors Windows folder redirection/OneDrive selection.
        class GUID(ctypes.Structure):
            _fields_=[('data',ctypes.c_ubyte*16)]
        identifier=GUID((ctypes.c_ubyte*16).from_buffer_copy(uuid.UUID('FDD39AD0-238F-46AF-ADB4-6C85480369C7').bytes_le))
        pointer=ctypes.c_wchar_p()
        result=ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(identifier),0,None,ctypes.byref(pointer))
        if result:raise OSError('Windows Documents is unavailable. Select an accessible local data folder.')
        try:folder=Path(pointer.value)
        finally:ctypes.windll.ole32.CoTaskMemFree(pointer)
    else:
        folder=Path.home()/'Documents'
        config=_xdg_directory('XDG_CONFIG_HOME',Path.home()/'.config')/'user-dirs.dirs'
        if sys.platform.startswith('linux') and config.is_file():
            for line in config.read_text(encoding='utf-8').splitlines():
                if line.startswith('XDG_DOCUMENTS_DIR='):
                    value=line.split('=',1)[1].strip().strip('"').replace('$HOME',str(Path.home()))
                    if Path(value).is_absolute():folder=Path(value)
    if not folder.is_dir():raise OSError('Documents is unavailable. Select an accessible local data folder.')
    return folder.resolve()


def user_data_directory():
    if sys.platform=='win32':
        local=Path(os.environ.get('LOCALAPPDATA') or Path.home()/'AppData'/'Local')
        if not local.is_absolute() or local==local.parent or str(local).startswith('\\\\') or '\0' in str(local):
            raise OSError('Windows local application data is unavailable. Choose a writable local folder.')
        return local/'TrustLedger'/'Data'
    if sys.platform=='darwin':return Path.home()/'Library'/'Application Support'/'TrustLedger'
    return _xdg_directory('XDG_DATA_HOME',Path.home()/'.local'/'share')/'TrustLedger'


def development_data_directory():
    if getattr(sys,'frozen',False):
        raise ValueError('Development startup is only available from the source launcher.')
    return safe_local_path(Path(__file__).resolve().parent.parent/'.test-tmp'/'standard-development')


def development_composer_enabled(registry):
    """Accepted shared Composer, including frozen builds and retained datasets.

    Keep the existing internal name for callers; synthetic/reset tools retain
    their independent source-only guards and are not application build inputs.
    """
    return True


def location_file():
    if sys.platform=='darwin':base=Path.home()/'Library'/'Application Support'
    else:base=Path(os.environ.get('LOCALAPPDATA',Path.home()/'AppData'/'Local')) if sys.platform=='win32' else _xdg_directory('XDG_CONFIG_HOME',Path.home()/'.config')
    return safe_local_path(base/'TrustLedger-Config'/'location.json')


def legacy_location_file():
    base=Path(os.environ.get('LOCALAPPDATA',Path.home()/'AppData'/'Local')) if sys.platform=='win32' else _xdg_directory('XDG_CONFIG_HOME',Path.home()/'.config')
    return safe_local_path(base/'TrustLedger'/'location.json')


def existing_production_directory():
    """Prefer explicit saved selections; never switch an upgrade to a new default."""
    if location_file().exists():return selected_user_directory()
    if (location_file().parent/'setup-completed').exists():return None
    previous=legacy_location_file()
    if previous.exists():
        folder=safe_local_path(Path(json.loads(previous.read_text(encoding='utf-8'))['directory']))
        from .personal_data import recover_restore,cleared_marker
        recover_restore(folder)
        if not (folder/'trustledger-data.json').is_file() and not (folder/'.trustledger-session'/'clear-plan.json').is_file() and not cleared_marker(folder):raise ValueError('The previously selected data folder is unavailable. Existing data was not replaced.')
        return folder
    candidates=[]
    try:candidates.append(user_data_directory())
    except OSError:pass
    # Discover an unconfigured older installation without moving its registry.
    if sys.platform=='win32':candidates.append(Path(os.environ.get('LOCALAPPDATA',Path.home()/'AppData'/'Local'))/'TrustLedger')
    try:candidates.append(documents_directory()/'TrustLedger')
    except OSError:pass
    found=[]
    for folder in dict.fromkeys(candidates):
        if folder.is_dir() and ((folder/'trustledger-data.json').exists() or any(folder.glob('*.sqlite3')) or (folder/'.trustledger-registry-location.json').exists()):found.append(folder)
    if len(found)>1:raise ValueError('More than one existing production registry was found. Select the intended registry explicitly with --data-dir; none was changed.')
    return found[0] if found else None


def selected_user_directory():
    pointer=location_file()
    if not pointer.exists():return user_data_directory()
    folder=safe_local_path(Path(json.loads(pointer.read_text(encoding='utf-8'))['directory']))
    from .personal_data import recover_restore,cleared_marker
    recover_restore(folder) # interrupted publication may temporarily hide the selector
    if not (folder/'trustledger-data.json').is_file() and not (folder/'.trustledger-session'/'clear-plan.json').is_file() and not cleared_marker(folder):raise ValueError('The previously selected data folder is unavailable. Use --data-dir to select its restored complete data tree.')
    return folder


def remember_data_directory(folder):
    folder=safe_local_path(Path(folder))
    if not (folder/'trustledger-data.json').is_file():raise ValueError('Initialize or import the data directory before remembering it.')
    pointer=location_file();pointer.parent.mkdir(parents=True,exist_ok=True)
    temporary=pointer.with_name('location-'+uuid.uuid4().hex+'.pending')
    # Non-personal setup state prevents falling back to an old retained registry
    # after Clear Personal Data removes the saved path selection.
    try:
        with temporary.open('x',encoding='utf-8') as stream:json.dump(dict(directory=str(folder)),stream)
        (pointer.parent/'setup-completed').touch(exist_ok=True)
        os.replace(temporary,pointer)
    finally:
        temporary.unlink(missing_ok=True)


def reset_configuration():
    """Standalone uninstall: forget paths, never follow them or remove data trees."""
    pointer=location_file()
    # Retain only a path-free tombstone so legacy discovery cannot silently reopen
    # personal data after reinstall. The next launch must ask for a folder.
    pointer.parent.mkdir(parents=True,exist_ok=True)
    (pointer.parent/'setup-completed').touch(exist_ok=True)
    for path in (pointer,legacy_location_file(),pointer.parent/'table-display.json'):
        path.unlink(missing_ok=True)


def safe_local_path(path):
    path=Path(os.path.abspath(path.expanduser()))
    for parent in (path,*path.parents):
        if parent.is_symlink() or getattr(parent,'is_junction',lambda:False)():
            raise ValueError('Choose a direct local data path, without symbolic links or directory junctions.')
    return path


def database_path_allowed(path,data_root=None):
    path=safe_local_path(Path(path))
    if getattr(sys,'frozen',False) and path.is_relative_to(Path(sys.executable).resolve().parent):
        raise ValueError('Choose a user-data folder outside the application installation directory.')
    if path.suffix.lower()!='.sqlite3':raise ValueError('Choose a TrustLedger .sqlite3 database.')
    if data_root is not None:
        if path.parent!=safe_local_path(Path(data_root)):raise ValueError('Database must be directly inside the selected data folder.')
        return path
    project=Path(__file__).resolve().parent.parent
    roots=[project/'.test-tmp',Path(__file__).resolve().parent/'data']
    if any(path.is_relative_to(root.resolve()) for root in roots):return path
    try:
        default=user_data_directory()
        if (default/'trustledger-data.json').is_file():roots.append(default)
    except OSError:pass
    if any(path.is_relative_to(root.resolve()) for root in roots):return path
    raise ValueError('Select this data folder explicitly through the application launcher before opening its database.')
