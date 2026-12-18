# SPDX-License-Identifier: MPL-2.0
"""Optional per-trust raw PNG/JPEG copy. No database or image editing dependencies."""
import os
from pathlib import Path
import struct
import tempfile
import zlib


def image_info(data):
    """Read native image dimensions; retain original bytes and aspect ratio."""
    if len(data)>16*1024*1024: raise ValueError('Choose a PNG or JPEG image smaller than 16 MB.')
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        offset=8; width=height=0; image=False; ended=False
        while offset+12<=len(data):
            size=struct.unpack('>I',data[offset:offset+4])[0]; kind=data[offset+4:offset+8]
            end=offset+12+size
            if end>len(data): break
            content=data[offset+8:offset+8+size]
            if zlib.crc32(kind+content)&0xffffffff!=struct.unpack('>I',data[end-4:end])[0]: break
            if kind==b'IHDR' and size==13 and offset==8: width,height=struct.unpack('>II',content[:8])
            if kind==b'IDAT': image=True
            if kind==b'IEND': ended=True; break
            offset=end
        if width and height and image and ended: return 'png',width,height
    elif data.startswith(b'\xff\xd8') and data.endswith(b'\xff\xd9'):
        offset=2
        while offset+4<=len(data):
            if data[offset]!=255: break
            while offset<len(data) and data[offset]==255: offset+=1
            if offset>=len(data): break
            marker=data[offset]; offset+=1
            if marker in (0xd8,0xd9) or 0xd0<=marker<=0xd7: continue
            if marker==0xda: break
            size=int.from_bytes(data[offset:offset+2],'big')
            if size<2 or offset+size>len(data): break
            if marker in (0xc0,0xc1,0xc2,0xc3,0xc5,0xc6,0xc7,0xc9,0xca,0xcb,0xcd,0xce,0xcf) and size>=8:
                height,width=struct.unpack('>HH',data[offset+3:offset+7])
                if width and height: return 'jpg',width,height
            offset+=size
    raise ValueError('Choose a valid ordinary PNG or JPEG image.')


from .session_recovery import managed_change

class MinuteCrest:
    def __init__(self,registry,trust_id):
        self.registry=registry
        trust=registry.get(trust_id)
        if not trust or trust['kind']!='trust': raise ValueError('Select a trust for its Minutes crest.')
        self.root=registry.path.parent/(registry.path.stem+'-minute-crests')
        # UUID comes only from the registry, never a user-entered pathname.
        self.path=self.root/trust['id']/'crest'

    def read(self):
        if not self.path.exists(): return None
        data=self.path.read_bytes(); extension,width,height=image_info(data)
        return data,extension,width,height

    @managed_change
    def select(self,source):
        source=Path(source)
        if source.suffix.casefold() not in ('.png','.jpg','.jpeg'): raise ValueError('Choose a PNG or JPEG image.')
        with source.open('rb') as stream: data=stream.read(16*1024*1024+1)
        image_info(data)  # Validate before changing the current managed copy.
        self.path.parent.mkdir(parents=True,exist_ok=True)
        fd,temporary=tempfile.mkstemp(prefix='.crest-',dir=self.path.parent)
        try:
            with os.fdopen(fd,'wb') as stream: stream.write(data)
            os.replace(temporary,self.path)
        finally: Path(temporary).unlink(missing_ok=True)
        return self.path

    @managed_change
    def clear(self):
        self.path.unlink(missing_ok=True)  # Only this trust's managed copy, never its source.
