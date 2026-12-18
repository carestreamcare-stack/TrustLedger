# SPDX-License-Identifier: MPL-2.0
"""Technical startup events without record values, exception messages or file paths."""
from datetime import datetime,timezone
from pathlib import Path
import json,os,sys,traceback


def log_path():
    if sys.platform=='win32':base=Path(os.environ.get('LOCALAPPDATA',Path.home()/'AppData'/'Local'))
    elif sys.platform=='darwin':base=Path.home()/'Library'/'Logs'
    else:base=Path(os.environ.get('XDG_STATE_HOME',Path.home()/'.local'/'state'))
    return base/'TrustLedger-Logs'/'startup.log'


def record(event,error=None):
    entry=dict(time=datetime.now(timezone.utc).isoformat(),event=event)
    if error is not None:
        entry['exception_type']=type(error).__name__
        entry['frames']=[dict(module=Path(frame.filename).name,function=frame.name,line=frame.lineno)
                         for frame in traceback.extract_tb(error.__traceback__)]
        entry['os_error']=getattr(error,'winerror',None) or getattr(error,'errno',None)
    path=log_path()
    try:
        path.parent.mkdir(parents=True,exist_ok=True)
        # Bound technical logs; never record exception text, SQL, locals or records.
        if path.exists() and path.stat().st_size>256*1024:
            os.replace(path,path.with_suffix('.previous.log'))
        with path.open('a',encoding='utf-8') as stream:stream.write(json.dumps(entry)+'\n')
        return path
    except OSError:
        # Report log failure explicitly to the caller, without preventing the
        # actionable startup error dialog from being displayed.
        return None
