"""保留原题HTML中的公式图片，分别排版学生卷与官方答案教师版。"""
from __future__ import annotations
import json
import re
from pathlib import Path
from .course_core import validate_selection,atomic_json

def _html(document,fragment,media):
    from bs4 import BeautifulSoup,NavigableString
    from docx.shared import Inches,Pt
    from PIL import Image
    soup=BeautifulSoup(fragment,'html.parser')
    paragraph=None
    def fresh():
        nonlocal paragraph
        paragraph=document.add_paragraph();paragraph.paragraph_format.keep_together=True
        return paragraph
    def visit(node,bold=False,sub=False,sup=False,italic=False,underline=False,strike=False):
        nonlocal paragraph
        if isinstance(node,NavigableString):
            if not str(node).strip() and paragraph is None:return
            p=paragraph if paragraph is not None else fresh()
            run=p.add_run(str(node));run.bold=bold;run.font.subscript=sub;run.font.superscript=sup
            run.italic=italic;run.underline=underline;run.font.strike=strike
            return
        tag=getattr(node,'name','')
        if tag in ['script','style','input']:return
        styles={}
        for pair in str(node.get('style','')).split(';'):
            if ':' in pair:
                key,value=pair.split(':',1);styles[key.strip().lower()]=value.strip().lower()
        bold=bold or tag in ('b','strong') or styles.get('font-weight') in ('bold','bolder','600','700','800','900')
        sub=sub or tag=='sub' or styles.get('vertical-align')=='sub'
        sup=sup or tag=='sup' or styles.get('vertical-align')=='super'
        italic=italic or tag in ('em','i') or styles.get('font-style') in ('italic','oblique')
        underline=underline or tag in ('u','ins') or 'underline' in styles.get('text-decoration','')
        strike=strike or tag in ('s','del','strike') or 'line-through' in styles.get('text-decoration','')
        if 'overline' in styles.get('text-decoration',''):raise ValueError('当前无法保真还原原题上划线')
        if tag=='img':
            path=Path(media[node['src']])
            with Image.open(path) as im:width,height=im.size
            # 长解析图按原图分段排版；在附近空白行切分，避免整张缩成无法阅读的小字。
            if height>1100 and height>width*1.4:
                import numpy as np
                with Image.open(path) as im:
                    start=0
                    while start<height:
                        end=min(start+1000,height)
                        if end<height:
                            array=np.asarray(im.convert('RGB').crop((0,max(start,end-60),width,min(height,end+60))))
                            rows=(array>240).all(axis=2).mean(axis=1)
                            end=max(start+1,max(start,end-60)+int(rows.argmax()))
                        part=path.with_name(path.stem+f'-{start}.png');im.crop((0,start,width,end)).save(part)
                        p=fresh();p.add_run().add_picture(str(part),width=Inches(min(6.2,width/130)))
                        start=end
                paragraph=None;return
            p=paragraph if paragraph is not None else fresh()
            max_width=min(6.2,width/125)
            if height<70:max_width=min(6.2,width/125)
            p.add_run().add_picture(str(path),width=Inches(max_width));return
        if tag=='br':
            (paragraph if paragraph is not None else fresh()).add_run().add_break();return
        if tag=='table':
            rows=[row for row in node.find_all('tr') if row.find_parent('table') is node]
            if not rows:return
            columns=max(sum(int(c.get('colspan',1)) for c in row.find_all(['td','th'],recursive=False)) for row in rows)
            if not 1<=columns<=30:raise ValueError('原题表格列数无效')
            paragraph=None;table=document.add_table(rows=len(rows),cols=columns)
            table.style='Table Grid'
            occupied=set()
            for y,row in enumerate(rows):
                x=0
                for cell in row.find_all(['td','th'],recursive=False):
                    while (y,x) in occupied:x+=1
                    width=max(1,int(cell.get('colspan',1)));height=max(1,int(cell.get('rowspan',1)))
                    if x+width>columns or y+height>len(rows):raise ValueError('原题表格跨行结构无效')
                    target=table.cell(y,x)
                    if width>1 or height>1:target=target.merge(table.cell(y+height-1,x+width-1))
                    for yy in range(y,y+height):
                        for xx in range(x,x+width):occupied.add((yy,xx))
                    _html(target,''.join(str(child) for child in cell.contents),media)
                    x+=width
            return
        block=tag in ('p','div','tr','li','table')
        if block and paragraph is not None and (paragraph.text.strip() or paragraph._p.xpath('.//w:drawing')):paragraph=None
        for child in getattr(node,'children',[]):visit(child,bold,sub,sup,italic,underline,strike)
        if tag in ('td','th') and paragraph is not None:paragraph.add_run('    ')
        if block:paragraph=None
    for child in soup.contents:visit(child)

def _keep_group(document,start):
    """短题的题干与选项、答案标题与解析保持相邻，减少选项单独跨页。"""
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement
    from docx.text.paragraph import Paragraph
    paragraphs=[]
    blocks=[block for block in list(document._element.body)[start:] if block.tag in (qn('w:p'),qn('w:tbl'))]
    for block in blocks:
        if block.tag==qn('w:p'):paragraphs.append(block)
        else:paragraphs.extend(block.xpath('.//w:p'))
        for row in block.xpath('.//w:tr'):
            properties=row.get_or_add_trPr()
            if properties.find(qn('w:cantSplit')) is None:properties.append(OxmlElement('w:cantSplit'))
    for index,element in enumerate(paragraphs):
        Paragraph(element,document).paragraph_format.keep_with_next=index<len(paragraphs)-1
    if blocks and blocks[-1].tag==qn('w:tbl'):
        rows=blocks[-1].xpath('./w:tr')
        if rows:
            for element in rows[-1].xpath('.//w:p'):
                Paragraph(element,document).paragraph_format.keep_with_next=False


def render_course_paper(questions,analysis,request,directory):
    from docx import Document
    from docx.shared import Inches,Pt
    from docx.oxml.ns import qn
    from docx.oxml import OxmlElement
    from docx.shared import RGBColor
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    validate_selection([q['id'] for q in questions],questions,request.count,request.difficulty)
    order={'单选题':0,'多选题':1,'填空题':2,'实验题':3,'解答题':4,'综合题':5}
    questions=sorted(questions,key=lambda q:order.get(q['type'],6))
    weights={'单选题':3,'多选题':4,'填空题':4,'实验题':10,'解答题':10,'综合题':10}
    total=sum(weights.get(q['type'],5) for q in questions)
    title=str(analysis.get('title') or '课程专项训练')[:80]
    files={}
    for teacher in [False,True]:
        doc=Document();section=doc.sections[0]
        section.page_width=Inches(8.27);section.page_height=Inches(11.69)
        section.top_margin=section.bottom_margin=Inches(0.7)
        section.left_margin=section.right_margin=Inches(0.8)
        style=doc.styles['Normal'];style.font.name='宋体';style.font.size=Pt(11)
        style._element.rPr.rFonts.set(qn('w:eastAsia'),'宋体')
        for name in ['Title','Heading 1','Heading 2']:
            doc.styles[name].font.color.rgb=RGBColor(0,0,0)
            for border in doc.styles[name]._element.xpath('.//w:pBdr'):border.getparent().remove(border)
        footer=section.footer.paragraphs[0];footer.alignment=1
        footer.add_run('第 ')
        field=OxmlElement('w:fldSimple');field.set(qn('w:instr'),'PAGE');footer._p.append(field)
        footer.add_run(' 页')
        doc.add_heading(title+'专项训练'+(' 教师版' if teacher else ''),0)
        doc.add_paragraph(f'难度：{request.difficulty}　题量：{request.count}题　时间：{request.minutes}分钟　满分：{total}分')
        doc.add_paragraph('姓名：____________　班级：____________')
        previous=None
        for i,q in enumerate(questions,1):
            if q['type']!=previous:
                doc.add_heading(q['type'],1);previous=q['type']
                if q['type']=='多选题':doc.add_paragraph('全部选对得4分，选对但不全得2分，有选错或不选得0分。')
            start=len(doc._element.body)-1
            p=doc.add_paragraph(f"{i}．（{weights.get(q['type'],5)}分）")
            p.paragraph_format.keep_with_next=True
            _html(doc,q['body_html'],q['media'])
            if not teacher and q['type'] in ('解答题','综合题','实验题'):
                doc.add_paragraph('\n\n\n\n')
            _keep_group(doc,start)
        if teacher:
            doc.add_page_break();doc.add_heading('参考答案与官方解析',1)
            for i,q in enumerate(questions,1):
                start=len(doc._element.body)-1
                doc.add_heading(f'第{i}题',2)
                doc.add_paragraph(f"来源：{q['source']}\n原题：{q['url']}\n平台难度：{q['difficulty']}（{q['coefficient']}）")
                _html(doc,q['answer_html'],q['media'])
                _keep_group(doc,start)
        path=directory/('教师版.docx' if teacher else '学生卷.docx');doc.save(path)
        files['teacher' if teacher else 'student']=str(path)
    source=[]
    for i,q in enumerate(questions,1):
        source.append({'题号':i,'平台题号':q['id'],'题型':q['type'],'分值':weights.get(q['type'],5),
            '来源':q['source'],'原题链接':q['url'],'难度':q['difficulty'],'平台难度系数':q['coefficient'],
            '筛题理由':q.get('selection_reason','')})
    atomic_json(directory/'题目来源.json',source)
    lines=['# 题目来源与难度','',f'共{request.count}题，{request.minutes}分钟，满分{total}分。难度采用平台标签。',
           '','| 题号 | 平台题号 | 难度系数 | 来源 |','|---|---|---|---|']
    for x in source:lines.append(f"| {x['题号']} | [{x['平台题号']}]({x['原题链接']}) | {x['平台难度系数']} | {x['来源']} |")
    path=directory/'题目来源.md';path.write_text('\n'.join(lines),'utf-8');files['sources']=str(path)
    atomic_json(directory/'课程范围.json',analysis)
    files['sources_json']=str(directory/'题目来源.json')
    files['scope']=str(directory/'课程范围.json')
    atomic_json(directory/'核验摘要.json',{'题量':len(source),'总分':total,'仅使用候选原题':True,
        '官方答案已取得':True,'图片完整':True,'说明':'已检查题量、来源、难度和图片；正式使用前仍建议查看排版，作答时长未经过学生试做校准'})
    files['verification']=str(directory/'核验摘要.json')
    import zipfile
    bundle=directory/'试卷与来源.zip'
    with zipfile.ZipFile(bundle,'w',zipfile.ZIP_DEFLATED) as archive:
        for raw in files.values():archive.write(raw,Path(raw).name)
    files['bundle']=str(bundle)
    return files
