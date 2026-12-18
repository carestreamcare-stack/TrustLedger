# SPDX-License-Identifier: MPL-2.0
# Native build only: run this spec on the operating system being released.
from pathlib import Path
import sys
from PyInstaller.utils.hooks import collect_all
import json

root=Path(SPECPATH).parent
config=json.loads((root/'packaging'/'active-release-config.json').read_text())
version_resource=None
if sys.platform=='win32':
    from PyInstaller.utils.win32.versioninfo import VSVersionInfo,FixedFileInfo,StringFileInfo,StringTable,StringStruct
    parts=tuple(map(int,config['version'].split('.')))
    parts=parts+(0,)*(4-len(parts))
    info=VSVersionInfo(ffi=FixedFileInfo(filevers=parts,prodvers=parts,mask=0x3f,flags=0,OS=0x40004,fileType=1,subtype=0,date=(0,0)),kids=[StringFileInfo([StringTable('040904B0',[StringStruct('FileVersion',config['version']),StringStruct('ProductVersion',config['version']),StringStruct('ProductName','TrustLedger'),StringStruct('Comments',config['build'])])])])
    version_resource=root/'build'/'application-version.txt';version_resource.parent.mkdir(parents=True,exist_ok=True)
    version_resource.write_text(str(info),encoding='utf-8')
pdf_data,pdf_binaries,pdf_hidden=collect_all('pypdfium2_raw')
pdf_data=[item for item in pdf_data if not item[0].endswith(('.py','.pyc')) and '__pycache__' not in item[0]]
datas=[(str(root/'resources'),'resources'),(str(root/'docs'/'THIRD_PARTY_NOTICES.md'),'.')]+pdf_data
runtime=[('foundation_rebuild' if path.stem=='__init__' else 'foundation_rebuild.'+path.stem) for path in (root/'src'/'foundation_rebuild').glob('*.py')]
runtime += [('composer_prototype' if path.stem=='__init__' else 'composer_prototype.'+path.stem) for path in (root/'src'/'composer_prototype').glob('*.py')]
a=Analysis([str(root/'packaging'/'entry.py')],pathex=[str(root/'src')],
    binaries=pdf_binaries,datas=datas,hiddenimports=pdf_hidden+runtime+['PIL.ImageTk','PIL._tkinter_finder','unittest.mock'],
    excludes=['numpy','pandas','matplotlib','IPython','pytest','scipy','notebook','tkinter.test'])
pyz=PYZ(a.pure)
exe=EXE(pyz,a.scripts,[],exclude_binaries=True,name='TrustLedger',debug=False,
    bootloader_ignore_signals=False,strip=False,upx=False,console=False,target_arch='arm64' if sys.platform=='darwin' else None,version=str(version_resource) if version_resource else None)
coll=COLLECT(exe,a.binaries,a.datas,strip=False,upx=False,name='TrustLedger')
if sys.platform=='darwin':
    app=BUNDLE(coll,name='TrustLedger.app',bundle_identifier='org.trustledger.desktop',
        info_plist={'CFBundleShortVersionString':config['macos_short_version'],'CFBundleVersion':config['macos_bundle_version'],'TrustLedgerApplicationVersion':config['version'],'TrustLedgerBuild':config['build'],'NSHighResolutionCapable':True})
