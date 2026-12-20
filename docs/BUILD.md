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

## Apple Silicon macOS

Use a native arm64 terminal, Git, Xcode Command Line Tools, and a standard
CPython 3.15.1 installation with Tk and SQLite. The python.org macOS installer
provides a universal2 interpreter. Run its arm64 slice on Apple Silicon.
The pinned PDFium wheel requires macOS 13 or newer. The build does not
establish a supported minimum macOS version for the finished app.

```sh
git clone https://github.com/carestreamcare-stack/TrustLedger.git
cd TrustLedger
xcode-select -p                       # If missing, run xcode-select --install
uname -m                             # Expect arm64
python3.15 -m venv .venv
. .venv/bin/activate
python -c 'import platform, sys; assert platform.machine() == "arm64"; assert sys.version_info[:3] == (3, 15, 1)'
python -m pip install --only-binary=:all: -r packaging/requirements-build.txt
python -m pip check
python -m tkinter                    # Close the Tk test window to continue
```

Use a disposable ledger for the first run. Resolve the temporary directory
to its real path because TrustLedger rejects symbolic-link components in
data paths. Keeping TMPDIR at that resolved location also gives import checks
a direct temporary path. These environment settings apply to this shell.

```sh
export TMPDIR="$(cd "${TMPDIR:-/tmp}" && pwd -P)"
test_data="$(mktemp -d "$TMPDIR/trustledger-source.XXXXXX")"
PYTHONPATH=src python -m unittest discover -s tests -v
PYTHONPATH=src python -m foundation_rebuild.launcher --version
PYTHONPATH=src python -m foundation_rebuild.launcher --data-dir "$test_data"
```

Select **Start New Registry**, save, and close. The explicit path keeps this
run separate from the remembered ledger. Without it, the first-run chooser
suggests `~/Library/Application Support/TrustLedger`. Existing selections
take precedence.

### Build and run the local app bundle

```sh
python -m PyInstaller --noconfirm packaging/TrustLedger.spec
app=dist/TrustLedger.app
program="$app/Contents/MacOS/TrustLedger"
lipo -archs "$program"              # Expect arm64
codesign --verify --deep --strict "$app"
"$program" --version
bundle_data="$(mktemp -d "$TMPDIR/trustledger-bundle.XXXXXX")"
"$program" --data-dir "$bundle_data"
```

This produces a locally usable, ad-hoc signed app bundle. Developer ID
signing, notarization, and distribution acceptance are separate steps.
The public checkout has an empty glossary seed and omits the payment QR
images. These inputs produce a local developer build with those asset
differences from the Windows RC2 distribution.

### Intel Mac limitations

The checked-in spec explicitly targets arm64. Its app cannot run on an Intel
Mac, and a PyInstaller command-line architecture option does not override
the target stored in the spec. The pinned Pillow, PDFium, and PyInstaller
wheels have x86_64-compatible variants. Source use requires an Intel
CPython 3.15.1 with working Tk. For an experimental Intel bundle, use an
x86_64 virtual environment on an Intel Mac, change the spec's macOS
`target_arch` to `'x86_64'` in that checkout, and repeat the checks with
`lipo -archs` expecting `x86_64`. Intel execution and bundle support
require native verification. A universal2 bundle would also require both
architecture slices in every bundled native dependency.

[PyInstaller macOS architecture and signing](https://pyinstaller.org/en/stable/feature-notes.html#macos-multi-arch-support)
[Python 3.15.1 macOS installer](https://www.python.org/downloads/release/python-3151/)

### Verification status

An anonymous clone of the public RC2 source passed the two source smoke
tests on Windows. A cross-platform wheel check found the pinned native
Pillow, PDFium, and PyInstaller packages for both macOS architectures.
The [native Apple Silicon workflow](https://github.com/carestreamcare-stack/TrustLedger/actions/runs/50298052132)
tracks dependency installation, a source GUI launch with a fictional ledger,
and app-bundle architecture, signing, and startup verification on macOS.
