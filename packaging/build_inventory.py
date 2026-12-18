# SPDX-License-Identifier: MPL-2.0
"""Record the exact native build environment and retain its runtime license texts."""
import importlib.metadata as metadata
import json,platform,shutil,sys
from pathlib import Path
import tkinter

root=Path(__file__).resolve().parent.parent
licenses=root/'resources'/'licenses'
python=Path(sys.base_prefix)/'LICENSE.txt'
if python.exists():
    target=licenses/('Python-'+platform.python_version());target.mkdir(exist_ok=True);shutil.copy2(python,target/python.name)
tcl=Path(tkinter.Tcl().eval('info library'))
for folder in (tcl,*tcl.parent.glob('tk*')):
    for name in ('license.terms','LICENSE','LICENSE.txt'):
        if (folder/name).is_file():
            target=licenses/folder.name;target.mkdir(exist_ok=True);shutil.copy2(folder/name,target/name)
distribution=metadata.distribution('PyInstaller')
for file in distribution.files or ():
    if 'license' in str(file).lower() or str(file).lower().endswith('copying.txt'):
        source=Path(distribution.locate_file(file))
        if source.is_file():
            target=licenses/('PyInstaller-'+distribution.version);target.mkdir(exist_ok=True);shutil.copy2(source,target/source.name)
packages=('PyInstaller','pyinstaller-hooks-contrib','altgraph','packaging','pefile','pywin32-ctypes','Pillow','pypdfium2','openpyxl','et-xmlfile')
versions={}
for name in packages:
    try:versions[name]=metadata.version(name)
    except metadata.PackageNotFoundError:versions[name]='not installed'
    if versions[name]=='not installed':continue
    distribution=metadata.distribution(name)
    for file in distribution.files or ():
        parts=str(file).replace('\\','/').split('/')
        if not (any('license' in p.lower() or p.lower()=='copying' for p in parts)):continue
        source=Path(distribution.locate_file(file))
        if source.is_file() and source.suffix.lower() in ('','.txt','.md','.rst') and '..' not in parts:
            target=licenses/('Native-'+name+'-'+distribution.version)/Path(*parts)
            target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,target)
report=dict(application='0.5.6',build='PORTABILITY-20261104',python=sys.version,platform=platform.platform(),architecture=platform.machine(),dependencies=versions,tcl=tkinter.Tcl().eval('info patchlevel'))
config=root/'packaging'/'active-release-config.json'
if config.is_file():
    values=json.loads(config.read_text());report.update(application=values['version'],build=values['build'])
(root/'docs'/'BUILD_ENVIRONMENT.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
print(json.dumps(report,indent=2))
