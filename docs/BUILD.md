# Build and development

Use Python 3.15.1 with Tk and SQLite on Windows x64. Install pinned dependencies in a virtual environment.

```powershell
py -3.15 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r packaging/requirements-build.txt
$env:PYTHONPATH = (Resolve-Path src).Path
.\.venv\Scripts\python.exe -m foundation_rebuild.launcher --version
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

To run the app, use the same shell with `python -m foundation_rebuild.launcher --data-dir <empty-writable-test-folder>`. Choose a disposable folder outside the checkout. Use fictional data for development and keep demo imports separate from personal data.

To build a local standalone Windows application from the current inputs, run `.\.venv\Scripts\python.exe -m PyInstaller packaging/TrustLedger.spec`. The original RC2 installer is supplied separately after approval. The review tree uses an empty glossary seed and omits the payment QR images pending public asset clearance. Those differences affect the resulting distribution. The frozen Python modules and neutral templates match RC2. Native Linux packaging is pending.
