# TrustLedger

TrustLedger is a free, offline-first desktop application for organizing trust records and supporting documents. It keeps the registry, attachments, and backups in storage you control. It supports relationships and succession records, document composition, Certificates, Minutes, Schedules, and Exhibits.

**Freedom through knowledge. Sovereignty through responsibility. Prosperity through cooperation.**

## Pay It Forward

TrustLedger is free to use. Donations are voluntary and never required to use any feature. If TrustLedger is useful to you, pay it forward in whatever way suits you. Share what you learn, report a bug, improve the documentation or code, help another user, or choose to donate.

The creator is an independent trust administrator and technology enthusiast writing under the TrustLedger project identity. TrustLedger provides recordkeeping tools and educational references. It does not provide legal or tax advice.

## Downloads and platform support

- **Windows x64.** The original [Windows RC2 installer](https://github.com/carestreamcare-stack/TrustLedger/releases/tag/v1.0.0-rc.2) is an unsigned prerelease. Its packaged runtime was tested with fictional data. Installer lifecycle acceptance remains pending.
- **macOS Apple Silicon.** The experimental DMG contains an ad-hoc-signed app. It has no Developer ID signature or notarization. Gatekeeper may block downloaded copies. Mount the DMG and copy the app to a writable test location. If blocked, use the documented local source build with Gatekeeper enabled.
- **Linux x86-64.** The experimental AppImage targets systems with glibc 2.35 or newer and an X11 or XWayland session. Mark it executable with `chmod +x` and run it. If FUSE mounting is unavailable, set `APPIMAGE_EXTRACT_AND_RUN=1` when launching it.

macOS and Linux previews are for volunteer testing. Intel Macs and Linux ARM64 builds are deferred. Use fictional records and a disposable data folder, and report the OS, architecture, artifact checksum and failed step. See the [preview installation and testing guide](docs/NATIVE_PREVIEWS.md).

See [development instructions](docs/BUILD.md), [contributing](CONTRIBUTING.md), and [security reporting](SECURITY.md).

## License

TrustLedger-owned source code is available under the [Mozilla Public License 2.0](LICENSE). Third-party components retain their own terms. See the [third-party notices](docs/THIRD_PARTY_NOTICES.md) for details.
