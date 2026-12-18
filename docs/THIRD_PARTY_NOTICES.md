# Third-party notices

The verified build used Python 3.15.1, Tcl/Tk 9, Pillow 13.0.0, pypdfium2 5.14.0 with PDFium, openpyxl 3.1.5, and et-xmlfile 2.0.0. The PyInstaller 6.22.3 bootloader uses its distribution exception. Retained license files are in `resources/licenses`, including PDFium component notices. Consult the licenses shipped with the exact runtime and wheels when preparing a new binary.

## Compatibility with MPL 2.0

The TrustLedger license applies to the project-owned source. Upstream packages and copied license notices retain their own terms. The Windows build uses separately installed dependencies.

| Component | License terms relevant to the source repository |
| --- | --- |
| CPython and Tcl/Tk | Python Software Foundation license and historical Python notices. Tcl/Tk uses permissive BSD-style terms. |
| Pillow | HPND-style terms. Retain its package license and component notices when redistributing its wheel or binaries. |
| pypdfium2 and PDFium | The wrapper offers Apache-2.0 or BSD-3-Clause. PDFium and included components carry separate notices under the exact binary distribution's BUILD_LICENSES directory. |
| openpyxl and et-xmlfile | MIT. Preserve the accompanying notices, including the Python notice shipped with et-xmlfile. |
| PyInstaller | GPL with a bootloader exception for bundled applications. The exception allows generated bundles to use the application's license. Changes to PyInstaller itself are governed by its upstream terms. |
| Build support packages | altgraph and pywin32-ctypes use MIT terms, pefile uses MIT, and packaging offers Apache-2.0 or BSD terms. Retain the original build-tool notices. |

These dependencies can accompany MPL-covered source under their own terms. Future executable distributions need the notices for their actual binaries and must tell users how to obtain the corresponding MPL-covered source. The two DOCX templates are separate assets with their own redistribution status.
