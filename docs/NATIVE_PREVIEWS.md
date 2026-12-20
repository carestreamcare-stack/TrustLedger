# TrustLedger native previews

## Distribution and compatibility

The verified Windows x64 RC2 installer remains the Windows distribution.
Its SHA-256 is
`03addbe7dc413849352d3f0595c8fb34d636c060a17a8c73a083cbe7938123a4`.
The verification matrix builds a Windows standalone test copy using the
same source and does not replace the published installer.

The macOS build targets Apple Silicon ARM64 and creates a local app bundle
inside a read-only DMG. The Linux build targets x86-64 and wraps the
PyInstaller runtime in an AppImage. Neither introduces another application
source tree or changes schema 19. The application uses Tk, SQLite, Pillow,
PDFium, and openpyxl on all three platforms.

Windows-specific operations include the per-user MSI lifecycle, Explorer
integration, default editor dispatch, preferred-folder lookup and file locks.
macOS uses Finder and the configured editor through `open`, and Linux uses
`xdg-open` where available. macOS and Linux use POSIX file locks. Those paths
are distinct from the shared Registry and backup engines. The application
rejects symlink and junction components in data paths. On macOS, resolve
temporary directories with `pwd -P` before running scripted tests.

The public source uses an empty glossary seed. The experimental release
workflow recovers the approved 1,018-entry glossary and six donation
images from the checksum-verified Windows RC2 installer. It verifies those
seven files again from each final native package. Donations are optional
and every feature works without a contribution. The Venmo destination
could not be independently verified from the QR code.
The Registry records assets and relationships. This version contains no
general-ledger accounting engine.

## Build and verification

Start with the [developer setup](BUILD.md) and the pinned requirements
in `packaging/requirements-build.txt`. Build on the target operating system.

- **macOS ARM64.** Build the PyInstaller bundle, then run
  `bash packaging/build_dmg.sh`. The script verifies the architecture and
  signature, creates the DMG, mounts it read-only and verifies the enclosed
  app. To test a locally built app, use the documented Terminal command
  with a disposable data directory.
- **Linux x86-64.** Build PyInstaller onedir on Ubuntu 22.04 x86-64, verify
  the published SHA-256 of appimagetool 1.9.1, then run
  `bash packaging/build_appimage.sh /path/to/appimagetool-x86_64.AppImage`.
  The output is under `previews/`. The workflow checks the complete
  AppImage launch in extraction mode and runs the GUI from its extracted
  payload under Xvfb.
- **Intel Macs and Linux ARM64.** Deferred. Intel requires an x86-64
  environment and a separate spec target, with compatible Tk and PDFium.
  Linux ARM64 needs its own native dependencies, AppImage runtime and
  hosted or physical test environment. Shared Python code alone provides
  no binary compatibility guarantee.

The workflow records source SHA, runner, Python, Tk, SQLite, resolved
dependencies, GUI checks, and SHA-256 of the native binary outputs. It
exchanges only generated fictional backups between the three runners.
The packaged macOS and Linux checks also restore a separate fictional
backup exported by the extracted, published Windows RC2 runtime.
A public workflow retains reports and can retain encrypted previews for
a designated build recipient. Plaintext binaries are retained only in
private repositories. The Windows installer and releases remain separate.

## Volunteer installation and testing

1. Use a disposable OS account or VM. Keep real records outside the test.
   Compare the received artifact's SHA-256 with the provided manifest.
2. On Apple Silicon, mount the DMG and copy TrustLedger.app to a writable
   test location. A CI-built bundle may be ad-hoc signed and has no
   Developer ID or notarization. Gatekeeper may block downloaded copies.
   Use a local source build if the downloaded preview is blocked. Keep
   Gatekeeper enabled.
3. On Linux x86-64, mark the AppImage executable with
   `chmod +x TrustLedger-1.0.0-RC2-linux-x86_64.AppImage` and run it.
   Use `APPIMAGE_EXTRACT_AND_RUN=1 ./TrustLedger-1.0.0-RC2-linux-x86_64.AppImage`
   if FUSE mounting is unavailable. Use an X11 or XWayland Tk session.
   The Ubuntu 22.04 build has a glibc 2.35 baseline. Omarchy and older
   distros need direct tests, including filesystem mounting and default
   document handlers.
4. In the first-run chooser, verify the suggested location and choose an
   empty disposable folder. Add a fictional trust and attachment with a
   Unicode filename containing spaces. Save, close, reopen, and verify
   the same records and attachment. Export a backup and restore it into
   a different folder on the other platform.
5. Check display scaling, keyboard navigation, PDF previews, Finder or
   file-manager handoff, and opening a DOCX in your editor. Report the
   OS version, architecture, display scale, package SHA-256 and exact
   failed step. Use fictional screenshots and sample files.

## Suggested release notes

TrustLedger 1.0.0 RC2 native developer previews for Apple Silicon and
Linux x86-64 extend the same offline source and schema 19 used by Windows
RC2. The Windows installer remains the verified public pre-release.
Preview compatibility is experimental. Include the successful automated
checks with each candidate, its SHA-256, and relevant platform limits.
Manual platform acceptance is required before production approval.
