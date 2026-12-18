# SPDX-License-Identifier: MPL-2.0
"""Read-only XLSX representation of saved Schedule records. No workbook imports."""
from datetime import date,datetime
from pathlib import Path
import math
import os
import re
import tempfile


def rich_literal(cell,text,spans):
    """Keep identifiers as text, including formula-like user values."""
    if not spans:cell.value=text;cell.data_type='s';return
    from openpyxl.cell.rich_text import CellRichText,TextBlock
    from openpyxl.cell.text import InlineFont
    runs=[];cursor=0
    for start,end,color in sorted(spans):
        if start<cursor:continue
        if start>cursor:runs.append(text[cursor:start])
        runs.append(TextBlock(InlineFont(color=color.lstrip('#').upper()),text[start:end]));cursor=end
    if cursor<len(text):runs.append(text[cursor:])
    cell.value=CellRichText(runs);cell.data_type='s'


def wrapped_lines(block):
    import textwrap
    result=[];offset=0
    for line in block['text'].split('\n'):
        cursor=0
        for piece in textwrap.wrap(line,width=84,replace_whitespace=False,expand_tabs=False,drop_whitespace=False) or ['']:
            at=line.find(piece,cursor);at=max(cursor,at);start=offset+at;end=start+len(piece)
            spans=[(max(a,start)-start,min(b,end)-start,c) for a,b,c in block.get('spans',[]) if a<end and b>start]
            result.append((piece,spans));cursor=at+len(piece)
        offset+=len(line)+1
    return result


class ScheduleExport:
    def __init__(self,registry,trust_id):self.registry=registry;self.trust_id=trust_id

    def export_directory(self):
        folder=self.registry.path.parent/'exports'/self.trust_id;folder.mkdir(parents=True,exist_ok=True);return folder

    def export_filename(self):
        name=self.registry.get(self.trust_id)['name']
        clean=' '.join(re.sub(r'[<>:"/\\|?*\x00-\x1f]',' ',name).split()).strip(' .') or 'Trust'
        return clean+' - Schedules - '+datetime.now().astimezone().date().isoformat()+'.xlsx'

    def export(self,destination):
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font,PatternFill,Alignment
            from openpyxl.utils import get_column_letter
        except ImportError:raise ImportError('XLSX export needs openpyxl 3.1.5. Install the Schedule export requirements for the Python used by your launcher; other records remain available offline.') from None
        definitions=self.registry.schedules(self.trust_id)
        if not definitions:raise ValueError('Add at least one Schedule before exporting.')
        destination=Path(destination)
        if destination.suffix.lower()!='.xlsx':raise ValueError('Choose an .xlsx workbook filename.')
        if destination.resolve().is_relative_to(self.registry.exhibit_root().resolve()) or destination.resolve().is_relative_to(self.registry.certificate_root().resolve()):raise ValueError('Export outside the document Vault and Certificate masters.')
        workbook=Workbook();workbook.remove(workbook.active);names=set();day=datetime.now().astimezone().date()
        def literal(cell,value):
            # Registry text is data, including strings beginning with '='.
            cell.value=str(value);cell.data_type='s'
        from .schedule_report import schedule_report,report_blocks
        report=schedule_report(self.registry,self.trust_id,day.isoformat())
        master=workbook.create_sheet('Master Schedules');names.add('master schedules')
        master.column_dimensions['A'].width=3;master.column_dimensions['B'].width=88
        literal(master['B1'],report['trust_name']);master['B1'].font=Font(name='Calibri',size=16,bold=True,color='183C54');master['B1'].alignment=Alignment(wrap_text=True);master.row_dimensions[1].height=46
        literal(master['B2'],'Relationships evaluated as of '+report['as_of']);master['B2'].font=Font(name='Calibri',size=11,color='555555');master.row_dimensions[2].height=24
        index=3
        from openpyxl.worksheet.pagebreak import Break
        for block in report_blocks(report):
            # Keep text within Excel's row-height limit; continuation rows preserve all content.
            lines=wrapped_lines(block)
            if block['kind']=='heading' and index>3:master.row_breaks.append(Break(id=index-1))
            for offset in range(0,len(lines),18):
                chunk=lines[offset:offset+18];value='';spans=[]
                for text,colors in chunk:
                    if value:value+='\n'
                    spans.extend((a+len(value),b+len(value),c) for a,b,c in colors);value+=text
                cell=master.cell(index,2);rich_literal(cell,value,spans);cell.alignment=Alignment(wrap_text=True,vertical='top')
                cell.font=Font(name='Calibri',size=13 if block['kind']=='heading' else 11,bold=block['kind']=='heading',color='183C54' if block['kind']=='heading' else '222222')
                master.row_dimensions[index].height=max(30,len(lines[offset:offset+18])*15+12);index+=1
            index+=1
        master.sheet_view.showGridLines=False;master.freeze_panes='B3';master.print_area=f'B1:B{index}'
        master.page_setup.orientation='portrait';master.page_setup.paperSize=master.PAPERSIZE_LETTER;master.page_setup.fitToWidth=1;master.page_setup.fitToHeight=0
        master.sheet_properties.pageSetUpPr.fitToPage=True
        from openpyxl.worksheet.page import PageMargins
        master.page_margins=PageMargins(left=.65,right=.65,top=.65,bottom=.65,header=.25,footer=.3)
        master.print_title_rows='1:2';master.oddFooter.center.text='Page &P of &N'
        for section in report['sections']:
            definition=section['definition']
            raw=definition['identifier']+' - '+definition['title']
            base=re.sub(r'[\\/*?:\[\]\x00-\x1f]',' ',raw).strip(" '")[:31] or 'Schedule'
            name=base;counter=2
            while name.casefold() in names:
                suffix=' ('+str(counter)+')';name=base[:31-len(suffix)]+suffix;counter+=1
            names.add(name.casefold());sheet=workbook.create_sheet(name)
            title='SCHEDULE '+definition['identifier']+(' — '+definition['title'] if definition['title'] else '')
            sheet.merge_cells('A1:H1');literal(sheet['A1'],self.registry.get(self.trust_id)['name']);sheet['A1'].font=Font(name='Calibri',size=16,bold=True,color='183C54')
            sheet.merge_cells('A2:H2');literal(sheet['A2'],title);sheet['A2'].font=Font(name='Calibri',size=13,bold=True,color='183C54')
            sheet.merge_cells('A3:H3');literal(sheet['A3'],'Relationships evaluated as of '+report['as_of'])
            sheet.merge_cells('A4:H4');literal(sheet['A4'],'Administrative registry detail (includes entered dates). Use Master Schedules for formal printing. Registry remains authoritative. Listing property does not establish title. Workbook edits do not update TrustLedger.')
            headers=['View','Entry Type','Description / Subject','Current Members','Entry date (entered)','Notes','Linked Records','Indicators']
            sheet.append(headers)
            rows=[('Current',r) for r in section['rows']]
            if 'composition' in section:
                rows=[('Administrative (not formal)',r) for r in section['rows']]
                sheet.append(['Current','Composer','\n'.join(b['text'] for b in section['composition']),'','','','Parent Schedule: '+definition['id'],'Authored document; see Master Schedules'])
            if not rows and 'composition' not in section:sheet.append(['Current','', 'No saved entries','','','','',''])
            for view,row in rows:
                fields=[view,row['origin'],row['description'],row['relationships'],row['entry_date'],row.get('formal_notes',row['notes']),'\n'.join(l['label'] for l in row['links']),row['status']+('\n'+'\n'.join(row['warnings']) if row['warnings'] else '')]
                index=sheet.max_row+1
                for column,value in enumerate(fields,1):literal(sheet.cell(index,column),value)
                from .schedule_report import linked_spans
                if row['description']=='; '.join(l['label'] for l in row['links']):rich_literal(sheet.cell(index,3),row['description'],linked_spans(row['links'],'; '))
                rich_literal(sheet.cell(index,7),fields[6],linked_spans(row['links'],'\n'))
                spans=[];offset=0
                for member in row['members']:
                    if member.get('color'):spans.append((offset,offset+len(member['name']),member['color']))
                    offset+=len(member['name']+' — '+', '.join(member['roles']))+1
                rich_literal(sheet.cell(index,4),fields[3],spans)
                if row['entry_date'] and len(row['entry_date'])==10:
                    try:sheet.cell(index,5).value=date.fromisoformat(row['entry_date']);sheet.cell(index,5).number_format='mmm d, yyyy'
                    except ValueError:pass
            widths=(12,12,34,44,17,42,48,24)
            for column,width in enumerate(widths,1):sheet.column_dimensions[get_column_letter(column)].width=width
            for row in sheet.iter_rows():
                for cell in row:
                    cell.alignment=Alignment(vertical='top',wrap_text=True)
                    if cell.row>=5:cell.font=Font(name='Calibri',size=11,color='333333')
                if row[0].row>=6:
                    lines=max(sum(max(1,math.ceil(len(line)/max(8,widths[i]-3))) for line in str(cell.value or '').split('\n')) for i,cell in enumerate(row))
                    sheet.row_dimensions[row[0].row].height=min(409,max(32,lines*15+8))
            for cell in sheet[5]:cell.fill=PatternFill('solid',fgColor='183C54');cell.font=Font(name='Calibri',size=11,bold=True,color='FFFFFF')
            sheet.row_dimensions[1].height=28;sheet.row_dimensions[2].height=32;sheet.row_dimensions[3].height=32;sheet.row_dimensions[4].height=32;sheet.row_dimensions[5].height=32
            sheet.freeze_panes='C6';sheet.auto_filter.ref=f'A5:H{sheet.max_row}';sheet.sheet_view.showGridLines=False
            sheet.sheet_properties.pageSetUpPr.fitToPage=True;sheet.page_setup.orientation='landscape';sheet.page_setup.paperSize=sheet.PAPERSIZE_A3
            sheet.page_setup.fitToWidth=1;sheet.page_setup.fitToHeight=0;sheet.print_title_rows='1:5';sheet.print_area=f'A1:H{sheet.max_row}'
            sheet.oddFooter.center.text='Page &P of &N'
        destination.parent.mkdir(parents=True,exist_ok=True)
        fd,temporary=tempfile.mkstemp(prefix='.trustledger-schedules-',suffix='.xlsx',dir=destination.parent);os.close(fd)
        try:workbook.active=0;workbook.save(temporary);os.replace(temporary,destination)
        finally:Path(temporary).unlink(missing_ok=True);workbook.close()
        return destination
