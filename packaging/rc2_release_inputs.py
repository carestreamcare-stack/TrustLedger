# SPDX-License-Identifier: MPL-2.0
"""Recover and verify authorized release resources from the published installer."""
import argparse
import hashlib
from pathlib import Path
import subprocess


INSTALLER_SHA = "03addbe7dc413849352d3f0595c8fb34d636c060a17a8c73a083cbe7938123a4"
MSI_SHA = "41a7f6ed6b0c93b7f8e2e80e8c7066458d7fd0fb4d406fb68e3ab4140f466ba7"
RESOURCES = {
    "donations/Bitcoin.png": "928e90620dede9e5a783ba4d1675514a4385b8407152234d8e0d9725cc90ead5",
    "donations/Cardano.png": "5d94d3d026a21601dd50cea9f2506fc0d412b5b89eeccb7b4500d936890d2d58",
    "donations/PayPal.png": "3ccaf4926353a07bb4f465eaecf3d13a57b29959e4c45c3d6e599a85137754d8",
    "donations/Solana.png": "33dc87d3c312b68f01c163f6ea499345e611b38114f36e04a7a9b29a879cbb68",
    "donations/Venmo.png": "31cd9da9c14f52f04739eb3c69c52fb3c29b53eb1b52299090aed21d4d6babe1",
    "donations/Zelle.png": "9623f8494b076692df17b4057b2a5246d61d3db3450e37943d4f217f5b1c6d05",
    "glossary/glossary_reference.json": "9016407e259e0b603a06baa75d6015508e56a3de4062eb9faacd82b5c3a3e640",
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verify_resources(root):
    assert {p.name for p in (root / "donations").iterdir()} == {
        Path(name).name for name in RESOURCES if name.startswith("donations/")
    }
    for name, expected in RESOURCES.items():
        assert sha((root / name).read_bytes()) == expected, name
        print(f"{expected}  {name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installer", type=Path)
    parser.add_argument("--msi", type=Path)
    parser.add_argument("--seven-zip")
    parser.add_argument("--resources", type=Path)
    args = parser.parse_args()
    if args.installer:
        installer = args.installer.read_bytes()
        assert sha(installer) == INSTALLER_SHA, "Unexpected Windows RC2 installer"
        msi = installer[1548:1548 + 29687808]
        assert sha(msi) == MSI_SHA, "Unexpected embedded MSI"
        args.msi.write_bytes(msi)
        if args.seven_zip:
            payload = args.msi.parent / "payload"
            subprocess.run([args.seven_zip, "e", "-y", f"-o{payload}", str(args.msi)],
                           check=True)
            by_hash = {sha(p.read_bytes()): p for p in payload.iterdir() if p.is_file()}
            for name, expected in RESOURCES.items():
                destination = args.resources / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(by_hash[expected].read_bytes())
    if args.resources:
        verify_resources(args.resources)


if __name__ == "__main__":
    main()
