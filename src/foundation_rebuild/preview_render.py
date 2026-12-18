# SPDX-License-Identifier: MPL-2.0
"""Bounded read-only rendering in a disposable local process. No database access."""
import json
import math
from pathlib import Path
import sys
import warnings
from .exhibits import file_path

MAX_FILE_BYTES=100*1024*1024
MAX_IMAGE_PIXELS=40_000_000
MAX_RENDER_PIXELS=12_000_000
MAX_RENDER_SIDE=4096


def display_scale(width,height,zoom,fit_width,pdf=False):
    if not all(math.isfinite(n) and n>0 for n in (width,height)):raise ValueError('This document has an invalid page size.')
    requested=max(100,min(3000,int(fit_width)))/width if zoom=='Fit Width' else float(zoom.rstrip('%'))/100*(96/72 if pdf else 1)
    if not math.isfinite(requested) or requested<=0:raise ValueError('Choose a valid preview scale.')
    scale=min(requested,MAX_RENDER_SIDE/width,MAX_RENDER_SIDE/height,math.sqrt(MAX_RENDER_PIXELS/(width*height)))
    return scale,scale<requested*.999


def pillow_modules():
    try:from PIL import Image,ImageOps
    except (ImportError,OSError) as exc:raise ValueError('Image preview needs Pillow. Install the preview requirements using the same Python that launches TrustLedger. Open File is still available.') from exc
    return Image,ImageOps


def render(path,output,page=0,zoom='Fit Width',fit_width=700):
    path=Path(path);output=Path(output)
    if path.resolve()==output.resolve():raise ValueError('Preview output must be separate from the source file.')
    if not file_path(path).is_file():raise ValueError('Managed file is missing. Restore it from a matched backup.')
    if file_path(path).stat().st_size>MAX_FILE_BYTES:raise ValueError('This file exceeds the 100 MB inline-preview limit. Use Open File.')
    Image,ImageOps=pillow_modules()
    suffix=path.suffix.lower()
    if suffix in ('.png','.jpg','.jpeg'):
        with warnings.catch_warnings():
            warnings.simplefilter('error',Image.DecompressionBombWarning)
            with file_path(path).open('rb') as stream,Image.open(stream,formats=('PNG','JPEG')) as original:
                if original.width*original.height>MAX_IMAGE_PIXELS:raise ValueError('This image exceeds the 40-megapixel inline-preview limit. Use Open File.')
                image=ImageOps.exif_transpose(original)
                try:
                    scale,limited=display_scale(*image.size,zoom,fit_width)
                    size=(max(1,int(image.width*scale)),max(1,int(image.height*scale)))
                    converted=image.convert('RGBA')
                    try:
                        resized=converted.resize(size,Image.Resampling.LANCZOS)
                        try:
                            with file_path(output).open('xb') as preview:resized.save(preview,format='PNG')
                        finally:resized.close()
                    finally:converted.close()
                finally:image.close()
        return dict(kind='image',pages=1,page=0,width=size[0],height=size[1],limited=limited)
    if suffix=='.pdf':
        try:import pypdfium2 as pdf
        except (ImportError,OSError) as exc:raise ValueError('PDF preview needs pypdfium2 and its PDFium library. Install the preview requirements using the same Python that launches TrustLedger. Open File is still available.') from exc
        try:
            with file_path(path).open('rb') as stream,pdf.PdfDocument(stream) as document:
                count=len(document)
                if count<1:raise ValueError('This PDF has no pages to preview.')
                if not 0<=page<count:raise ValueError('Choose a page within this PDF.')
                width,height=document.get_page_size(page);scale,limited=display_scale(width,height,zoom,fit_width,pdf=True)
                pdf_page=document[page]
                try:
                    bitmap=pdf_page.render(scale=scale,may_draw_forms=False)
                    try:
                        image=bitmap.to_pil()
                        try:
                            with file_path(output).open('xb') as preview:image.save(preview,format='PNG')
                            size=image.size
                        finally:image.close()
                    finally:bitmap.close()
                finally:pdf_page.close()
            return dict(kind='pdf',pages=count,page=page,width=size[0],height=size[1],limited=limited)
        except pdf.PdfiumError as exc:
            if getattr(exc,'err_code',None)==4:raise ValueError('This PDF is password-protected. Open it in your default application to unlock it; TrustLedger does not store passwords.') from exc
            raise ValueError('This PDF could not be read. It may be damaged or unsupported. Use Open File.') from exc
    raise ValueError('No inline preview is available for this format. Use Open File.')


def main(args=None):
    args=sys.argv[1:] if args is None else args
    try:
        if len(args) not in (5,6):raise ValueError('Invalid preview request.')
        result=render(args[0],args[1],int(args[2]),args[3],int(args[4]))
    except Exception as exc:result={'error':str(exc) or 'This document could not be previewed. Use Open File.'}
    if len(args)==6:
        # Windowed frozen programs have no stdout; metadata lives only in job temp.
        with Path(args[5]).open('x',encoding='utf-8') as stream:json.dump(result,stream,ensure_ascii=True)
    elif sys.stdout:print(json.dumps(result,ensure_ascii=True))


if __name__=='__main__':main()
