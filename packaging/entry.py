# SPDX-License-Identifier: MPL-2.0
if __name__=='__main__':
    import sys
    try:
        from foundation_rebuild.launcher import main
        def qa_driver():
            # Test scenarios stay outside the production MSI. The explicit
            # diagnostics flags use a sidecar only in isolated acceptance copies.
            import importlib.util
            from pathlib import Path
            path=(Path(sys.executable).parents[3] if sys.platform=='darwin' else Path(sys.executable).parent)/'TrustLedger-QA-verifier.py'
            if not path.is_file():raise ValueError('The isolated acceptance driver is not installed.')
            spec=importlib.util.spec_from_file_location('release_verifier',path)
            module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
            return module
        if sys.argv[1:2]==['--verify-release']:
            qa_driver().verify(sys.argv[2:])
        elif sys.argv[1:2]==['--verify-session-worker']:
            qa_driver().session_worker(sys.argv[2:])
        elif sys.argv[1:2]==['--verify-configuration-reset']:
            qa_driver().configuration_reset(sys.argv[2:])
        else:raise SystemExit(main())
    except Exception as error:
        try:
            from foundation_rebuild.startup_diagnostics import record
            path=record('entry_failed',error)
        except Exception:path=None
        message='TrustLedger could not start ('+type(error).__name__+').\n'
        message+=('Technical startup log: '+str(path)) if path else 'The technical startup log could not be written. Contact support with this error type.'
        if sys.platform=='win32':
            import ctypes
            ctypes.windll.user32.MessageBoxW(None,message,'TrustLedger startup error',0x10)
        else:
            from tkinter import messagebox
            messagebox.showerror('TrustLedger startup error',message)
        raise SystemExit(1)
