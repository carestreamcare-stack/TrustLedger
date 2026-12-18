# SPDX-License-Identifier: MPL-2.0
"""Application versions are independent of Windows Installer's three fields."""
import argparse,json,re
from pathlib import Path


def version_metadata(version):
    if not re.fullmatch(r'(0|[1-9][0-9]*)(\.(0|[1-9][0-9]*)){2,3}',version):
        raise ValueError('Use three historical or four future numeric version components.')
    parts=tuple(map(int,version.split('.')))
    if len(parts)==3:
        # Immutable historical installers, notably accepted 0.5.8, keep their metadata.
        major,minor,build=parts;file_version=version+'.0'
    else:
        major,minor,patch,revision=parts
        if parts<=(0,5,8,0):raise ValueError('The next changed application release must be 0.5.8.1 or later; accepted 0.5.8 is immutable.')
        if revision>99:raise ValueError('Revision must be 0–99; increment the patch after .99.')
        build=patch*100+revision;file_version=version
    if major>255 or minor>255 or build>65535:raise ValueError('Version exceeds Windows Installer limits (255.255.65535).')
    return dict(version=version,msi_version=f'{major}.{minor}.{build}',file_version=file_version)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--config',type=Path,required=True)
    config=json.loads(parser.parse_args().config.read_text(encoding='utf-8-sig'))
    result=version_metadata(config['version'])
    if config.get('msi_version')!=result['msi_version']:raise SystemExit('Configuration msi_version does not match application version mapping.')
    print(json.dumps(result))
