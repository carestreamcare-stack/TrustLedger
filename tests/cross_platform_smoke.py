# SPDX-License-Identifier: MPL-2.0
"""Exercise a disposable native GUI and exchange a fictional backup in CI."""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import platform
import sqlite3
import sys
import traceback
import unicodedata


def verify(arguments):
    parser = argparse.ArgumentParser()
    parser.add_argument("sandbox", type=Path)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--backup", type=Path)
    parser.add_argument("--restore-from", type=Path, nargs="+")
    args = parser.parse_args(arguments)
    report = {"platform": sys.platform, "architecture": platform.machine(),
              "packaged": bool(getattr(sys, "frozen", False)), "checks": []}
    try:
        exercise(args, report)
    except Exception:
        report["error"] = traceback.format_exc()
        print(report["error"], file=sys.stderr)
        raise SystemExit(1)
    finally:
        args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def exercise(args, report):
    from unittest.mock import patch
    import tkinter as tk
    from tkinter import ttk
    from foundation_rebuild import launcher, ui, runtime_paths, personal_data
    from foundation_rebuild.certificate import Certificate
    from foundation_rebuild.registry import Registry
    from foundation_rebuild.glossary import Glossary

    root = args.sandbox.resolve()
    root.mkdir(exist_ok=False)
    for key in ("HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "XDG_DATA_HOME",
                "XDG_CONFIG_HOME", "TEMP", "TMP", "TMPDIR"):
        folder = root / key
        folder.mkdir()
        os.environ[key] = str(folder)
    # An isolated setup marker bypasses legacy Documents discovery on Windows.
    choice_file = runtime_paths.location_file()
    choice_file.parent.mkdir(parents=True)
    (choice_file.parent / "setup-completed").touch()

    ledger = root / "Fictional Café Ledger"
    database = ledger / "trustledger.sqlite3"
    attachment = root / "Pièce jointe résumé.txt"
    contents = "Fictional evidence\n".encode("utf-8")
    attachment.write_bytes(contents)
    if sys.platform == "win32":
        suggested = root / "LOCALAPPDATA/TrustLedger/Data"
    elif sys.platform == "darwin":
        suggested = root / "HOME/Library/Application Support/TrustLedger"
    else:
        suggested = root / "XDG_DATA_HOME/TrustLedger"
    assert runtime_paths.user_data_directory() == suggested

    dialogs = []
    opened = []
    original_wait = tk.Toplevel.wait_window

    def select_fictional_folder(dialog, *args):
        title = dialog.title()
        dialogs.append(title)
        if title == "TrustLedger Data Folder":
            entry = next(w for w in dialog.winfo_children() if isinstance(w, ttk.Entry))
            assert Path(entry.get()) == suggested
            entry.delete(0, "end")
            entry.insert(0, str(ledger))
            frame = next(w for w in dialog.winfo_children() if isinstance(w, ttk.Frame))
            button = next(w for w in frame.winfo_children()
                          if isinstance(w, ttk.Button) and w.cget("text") == "Use This Folder")
        else:
            assert title == "Welcome to TrustLedger", title
            button = next(w for w in dialog.winfo_children()
                          if isinstance(w, ttk.Button) and w.cget("text") == "Start New Registry")
        dialog.after(50, button.invoke)
        # Fail promptly if native validation leaves this dialog open.
        watchdog = dialog.after(8000, dialog.destroy)
        try:
            return original_wait(dialog, *args)
        finally:
            try:
                dialog.after_cancel(watchdog)
            except tk.TclError:
                pass

    def fail_startup(title, message, **kwargs):
        raise AssertionError(message)

    class VerificationWindow(ui.RegistryApp):
        def mainloop(self):
            self.update()
            assert self.winfo_viewable()
            registry = self.registry
            assert registry.path == database
            report["tk_scaling"] = float(self.tk.call("tk", "scaling"))
            store = Glossary(ledger)
            if not opened:
                assert not registry.trusts()
                trust = registry.create_identity("trust", {"name": "Fictional Café Trust"})
                registry.save_entry(trust, "asset", {"name": "Fictional Reserve", "category": "cash"},
                                    {"label": "custody", "start_date": "2020-01-01"})
                registry.import_exhibit(trust, attachment, description="Pièce jointe résumé")
                Certificate(registry, trust).create()
                store.save({"term": "Fictional cross-platform term", "primary_summary": "Portable search marker"})
            else:
                check_ledger(registry, contents)
            opened.append(registry.path)
            assert len(store.search("portable search marker")) == 1
            report["reference_entries"] = len(store.base)
            self.manual_save()
            self.session.close()
            self.destroy()

    with (patch.object(tk.Toplevel, "wait_window", select_fictional_folder),
          patch.object(ui, "RegistryApp", VerificationWindow),
          patch.object(launcher, "show_startup_error", side_effect=fail_startup)):
        assert launcher.main([]) != 1
        assert launcher.main([]) != 1
    assert opened == [database, database]
    assert dialogs == ["TrustLedger Data Folder", "Welcome to TrustLedger"]
    assert runtime_paths.selected_user_directory() == ledger
    report["checks"].extend(["first-run default and custom folder", "visible Tk main window",
                             "save, close and reopen remembered ledger",
                             "personal glossary live query, asset association and Certificate persistence"])
    check_ledger(Registry(database, data_root=ledger), contents)

    archive = args.backup or root / "local-backup.zip"
    personal_data.export_all(database, archive)
    verify_archive(personal_data, Registry, archive, root / "Local restore", contents)
    report["checks"].append("verified ZIP backup and local restore")
    for index, incoming in enumerate(args.restore_from or []):
        verify_archive(personal_data, Registry, incoming, root / f"Cross-platform restore {index}", contents)
        report["checks"].append("restored " + incoming.parent.name + "/" + incoming.name)


def check_ledger(registry, contents):
    from foundation_rebuild.certificate import Certificate
    from foundation_rebuild.glossary import Glossary

    [trust] = registry.trusts()
    assert trust["name"] == "Fictional Café Trust"
    [asset] = registry.entries(trust["id"], assets=True)
    assert asset["identity"]["name"] == "Fictional Reserve"
    assert asset["association"]["label"] == "custody"
    assert Certificate(registry, trust["id"]).working_master_available()
    assert len(Glossary(registry.path.parent).search("portable search marker")) == 1
    with closing(sqlite3.connect(registry.path)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (19,)
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        rows = db.execute("SELECT id, trust_id, original_name FROM exhibits").fetchall()
    [(key, trust, filename)] = rows
    assert unicodedata.normalize("NFC", filename) == "Pièce jointe résumé.txt"
    exhibit = registry.exhibit_path(registry.get_exhibit(trust, key))
    assert exhibit.resolve().is_relative_to(registry.path.parent)
    assert hashlib.sha256(exhibit.read_bytes()).digest() == hashlib.sha256(contents).digest()


def verify_archive(personal_data, registry_type, archive, destination, contents):
    personal_data.verify_import_archive(archive)
    report = personal_data.restore_all(archive, destination, database_name="trustledger.sqlite3")
    check_ledger(registry_type(Path(report["database"]), data_root=destination), contents)


if __name__ == "__main__":
    verify(sys.argv[1:])
