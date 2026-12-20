# SPDX-License-Identifier: MPL-2.0
"""Check the final packaged resource tree and reject stray release inputs."""
import hashlib
from pathlib import Path
import subprocess
import sys

from rc2_release_inputs import RESOURCES


def inventory(root):
    return {
        file.relative_to(root).as_posix(): hashlib.sha256(file.read_bytes()).hexdigest()
        for file in root.rglob("*") if file.is_file()
    }


def main():
    packaged, payload = (Path(arg).resolve(strict=True) for arg in sys.argv[1:])
    expected = inventory(Path("resources").resolve(strict=True))
    tracked = subprocess.check_output(["git", "ls-files", "-z", "resources"]).decode().split("\0")
    approved = {Path(path).relative_to("resources").as_posix() for path in tracked if path}
    assert expected.keys() == approved | RESOURCES.keys(), "Unexpected input resources"
    assert inventory(packaged) == expected, "Packaged resources differ from verified inputs"
    forbidden = {".db", ".sqlite", ".sqlite3", ".pem", ".pfx", ".p12", ".kdbx", ".key",
                 ".env", ".git", "backupdata.zip", "fictional.zip", "trustledger-qa-verifier.py"}
    for path in payload.rglob("*"):
        name = path.name.lower()
        if name == "trustledger-qa-verifier.py" and path.parent in {
            payload, payload / "squashfs-root/usr/lib/trustledger"
        }:
            continue  # The verifier is added outside the distribution after extraction.
        assert name not in forbidden and path.suffix.lower() not in forbidden, path
    print(f"{len(expected)} authorized resources verified byte-for-byte")
    print("Packaged path scan passed for databases, backups, key files and QA inputs")


if __name__ == "__main__":
    main()
