"""私有参考资料存储、有限读取和模型摘录；不执行文件内的指令或外链。"""
from __future__ import annotations
import hashlib
import io
import json
import re
import threading
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from . import config
from .course_core import NeedAction, atomic_json

MAX_UPLOAD=20*1024*1024
MAX_EXPANDED=100*1024*1024
MAX_UNITS=80
MAX_TEXT=200000
EXTENSIONS={'.pdf','.docx','.pptx','.txt','.md','.png','.jpg','.jpeg','.webp'}
VERSION=1

class ReferenceError(ValueError):
    """仅用于可公开的固定读取提示。"""

_ocr=None
_ocr_lock=threading.Lock()


def image_text(raw):
    """图片先转正、限尺寸，再用本机文字识别；不向外部服务上传原件。"""
    from PIL import Image, ImageOps
    import numpy as np
    with Image.open(io.BytesIO(raw)) as image:
        if image.width*image.height>40000000:raise ReferenceError('图片像素超过四千万，请缩小后上传')
        image=ImageOps.exif_transpose(image).convert('RGBA')
        image.thumbnail((2000,2000))
        background=Image.new('RGBA',image.size,'white');background.alpha_composite(image)
        pixels=np.asarray(background.convert('RGB'))
    global _ocr
    with _ocr_lock:
        if _ocr is None:
            from rapidocr_onnxruntime import RapidOCR
            _ocr=RapidOCR(intra_op_num_threads=2,inter_op_num_threads=2)
        lines,_=_ocr(pixels)
    return '\n'.join(str(line[1]) for line in (lines or []) if len(line)>1)


def extract(path):
    path=Path(path);ext=path.suffix.lower();units=[];warnings=[]
    def add(label,text,method='正文'):
        text=str(text).strip()
        if text:units.append({'label':label,'text':text,'method':method})
    if ext in ('.txt','.md'):
        raw=path.read_bytes()
        if raw.startswith((b'\xff\xfe',b'\xfe\xff')):text=raw.decode('utf-16')
        else:
            if any(x<9 or 13<x<32 for x in raw[:8192]):raise ReferenceError('文件不是可读取的文本')
            try:text=raw.decode('utf-8-sig')
            except UnicodeDecodeError:text=raw.decode('gb18030')
        add('正文',text)
    elif ext in ('.docx','.pptx'):
        with zipfile.ZipFile(path) as archive:
            infos=archive.infolist()
            if len(infos)>10000 or sum(x.file_size for x in infos)>MAX_EXPANDED:
                raise ReferenceError('文档展开后超过读取限制，请拆分资料')
            if ext=='.docx':
                from docx import Document
                document=Document(path)
                blocks=list(document.element.body)
                if len(blocks)>4000:warnings.append('文档超过4000个正文块，仅读取前4000块。')
                for number,block in enumerate(blocks[:4000],1):
                    add(f'正文块{number}',' '.join(x.text for x in block.iter() if x.tag.rsplit('}',1)[-1]=='t' and x.text))
                if document.element.xpath('.//m:oMath'):warnings.append('文档含公式，提取的符号顺序可能不完整，请核对预览。')
                warnings.append('Word读取正文、表格及内嵌图片；页眉页脚、图表和版面关系未完整读取。')
            else:
                from pptx import Presentation
                slides=Presentation(path).slides
                if len(slides)>MAX_UNITS:warnings.append(f'幻灯片文本仅读取前{MAX_UNITS}页；内嵌图片另按40张上限读取。')
                def shape_text(shapes):
                    result=[]
                    for shape in shapes:
                        if shape.has_text_frame:result.append(shape.text)
                        if shape.has_table:result.extend(' | '.join(cell.text for cell in row.cells) for row in shape.table.rows)
                        if hasattr(shape,'shapes'):result.extend(shape_text(shape.shapes))
                    return result
                for number,slide in enumerate(slides,1):
                    if number>MAX_UNITS:break
                    text=shape_text(slide.shapes)
                    if slide.has_notes_slide:text.append(slide.notes_slide.notes_text_frame.text)
                    add(f'幻灯片{number}','\n'.join(text))
                warnings.append('PPT读取文本、表格、备注及内嵌图片；图表、公式和空间关系请核对预览。')
            images=[x for x in infos if '/media/' in x.filename and Path(x.filename).suffix.lower() in EXTENSIONS-{'.pdf','.docx','.pptx','.txt','.md'}]
            if images:warnings.append('内嵌图片使用文字识别，图形关系与复杂公式可能不准确。')
            if len(images)>40:warnings.append('内嵌图片超过40张，仅识别前40张。')
            for number,item in enumerate(images[:40],1):
                if item.file_size>MAX_UPLOAD:
                    warnings.append(f'内嵌图片{number}过大，未读取。');continue
                try:
                    text=image_text(archive.read(item))
                    add(f'内嵌图片{number}',text, '图片文字识别')
                    if not text.strip():warnings.append(f'内嵌图片{number}未识别到文字，图形内容未能转成文字。')
                except Exception:warnings.append(f'内嵌图片{number}未能读取，请改为单独上传图片。')
    elif ext=='.pdf':
        import pypdfium2 as pdfium
        with pdfium.PdfDocument(path) as document:
            if len(document)>MAX_UNITS:warnings.append(f'PDF超过{MAX_UNITS}页，仅读取前{MAX_UNITS}页。')
            for number in range(min(len(document),MAX_UNITS)):
                page=document[number]
                try:
                    textpage=page.get_textpage()
                    try:text=textpage.get_text_range()
                    finally:textpage.close()
                    method='PDF正文'
                    if len(text.strip())<40:
                        scale=min(2,1800/max(page.get_size()))
                        bitmap=page.render(scale=scale)
                        try:
                            buffer=io.BytesIO();bitmap.to_pil().save(buffer,format='PNG')
                        finally:bitmap.close()
                        scanned=image_text(buffer.getvalue())
                        if len(scanned.strip())>len(text.strip()):text=scanned
                        method='页面文字识别'
                        warnings.append(f'PDF第{number+1}页使用图片文字识别，公式和图形请核对。')
                    add(f'PDF第{number+1}页',text,method)
                    if not text.strip():warnings.append(f'PDF第{number+1}页没有读取到文字。')
                finally:page.close()
        warnings.append('PDF中的配图、混合扫描区域和复杂公式可能未完整读取，请核对预览。')
    else:
        add('图片',image_text(path.read_bytes()),'图片文字识别')
        warnings.append('图片采用文字识别，复杂公式、手写内容和图形关系可能不准确，请核对预览。')
    if not units:raise ReferenceError('没有读取到文字，请更换清晰资料或转为文本后上传')
    limited=[];remaining=MAX_TEXT
    for unit in units:
        text=unit['text'][:remaining]
        if text:limited.append({**unit,'text':text});remaining-=len(text)
        if not remaining:break
    if sum(len(x['text']) for x in units)>MAX_TEXT:warnings.append(f'资料文字超过{MAX_TEXT}字，仅保留前{MAX_TEXT}字。')
    return limited,list(dict.fromkeys(warnings))


def model_context(references,keywords=()):
    """每份资料都有额度，兼顾相关段落和均匀覆盖，明确标记摘录。"""
    if not references:return []
    budget=24000//len(references);result=[]
    for reference in references:
        chunks=[]
        for unit in reference['units']:
            for offset in range(0,len(unit['text']),1000):
                chunks.append(f"[{unit['label']}] "+unit['text'][offset:offset+1000])
        ranked=sorted(range(len(chunks)),key=lambda i:sum(chunks[i].count(k) for k in keywords if k),reverse=True)
        # 优先相关片段，其余以均匀位置覆盖；最终按原始顺序交给模型。
        slots=max(1,budget//1100)
        priority=ranked[:max(1,slots//2)] if keywords else []
        spread=[round(i*(len(chunks)-1)/max(1,slots-1)) for i in range(slots)]
        chosen=list(dict.fromkeys(priority+spread+ranked))[:slots]
        text='\n\n'.join(chunks[i] for i in sorted(chosen))[:budget]
        result.append({'id':reference['id'],'name':reference['name'],'text':text,
            'partial':len(chosen)<len(chunks) or len(text)<sum(len(chunks[i]) for i in chosen),
            'warnings':reference.get('warnings',[]),**({'purpose':reference['purpose']} if 'purpose' in reference else {})})
    return result


def descriptions(references):
    return [{k:x[k] for k in ('id','name','sha256','size','text_chars','unit_count','warnings','content_sha256','purpose') if k in x} for x in references]


class ReferenceStore:
    def __init__(self,root=None):
        self.root=Path(root or config.HOME/'private'/'course-references')
        self.root.mkdir(parents=True,exist_ok=True)
        self.worker=ThreadPoolExecutor(max_workers=1,thread_name_prefix='references')
        self.lock=threading.RLock();self.pending=set()
    def close(self):self.worker.shutdown(wait=True)
    def directory(self,identity):
        if not isinstance(identity,str) or not re.fullmatch('[0-9a-f]{32}',identity):raise ReferenceError('参考资料编号无效')
        return self.root/identity
    def _read(self,identity):return json.loads((self.directory(identity)/'meta.json').read_text('utf-8'))
    def _public(self,value):
        return {**{k:value.get(k) for k in ('id','name','status','size','sha256','text_chars','unit_count','warnings','message')},
            'preview':'\n\n'.join(f"[{x['label']}]\n{x['text']}" for x in value.get('units',[]))[:6000]}
    def _submit(self,identity):
        if identity not in self.pending:
            self.pending.add(identity);self.worker.submit(self._parse,identity)
    def upload(self,name,raw,background=True):
        if not isinstance(name,str) or not name or len(name)>180 or re.search(r'[/\\\x00-\x1f]',name):raise ReferenceError('资料文件名无效')
        ext=Path(name).suffix.lower()
        if ext not in EXTENSIONS:raise ReferenceError('请上传PDF、DOCX、PPTX、文本或图片；旧版DOC和PPT请先另存为新格式')
        if not 0<len(raw)<=MAX_UPLOAD:raise ReferenceError('每份资料须大于0字节且不超过20MB')
        digest=hashlib.sha256(raw).hexdigest()
        with self.lock:
            for path in self.root.glob('*/meta.json'):
                try:
                    old=json.loads(path.read_text('utf-8'))
                    if old.get('sha256')==digest and old.get('name')==name and old.get('version')==VERSION and old.get('status')!='failed':
                        if old['status']=='processing':self._submit(old['id'])
                        return self._public(old)
                except (OSError,ValueError):continue
            identity=uuid.uuid4().hex;directory=self.directory(identity);directory.mkdir()
            (directory/('source'+ext)).write_bytes(raw)
            value={'id':identity,'name':name,'size':len(raw),'sha256':digest,'version':VERSION,
                'status':'processing','warnings':[],'message':'正在读取资料'}
            atomic_json(directory/'meta.json',value)
            if background:self._submit(identity)
        if not background:self._parse(identity)
        return self.get(identity)
    def _parse(self,identity):
        value=None
        try:
            with self.lock:value=self._read(identity)
            source=self.directory(identity)/('source'+Path(value['name']).suffix.lower())
            if hashlib.sha256(source.read_bytes()).hexdigest()!=value['sha256']:raise ReferenceError('资料原件已变化，请重新上传')
            units,warnings=extract(source)
            value.update(status='ready',units=units,warnings=warnings,message='已读取，请核对预览',
                text_chars=sum(len(x['text']) for x in units),unit_count=len(units),
                content_sha256=hashlib.sha256(json.dumps(units,ensure_ascii=False).encode()).hexdigest())
        except Exception as error:
            if value is not None:value.update(status='failed',message=str(error) if isinstance(error,ReferenceError) else '资料读取失败，请检查文件是否完整、未加密，或转成文本后重传')
        finally:
            with self.lock:
                try:
                    if value is not None:atomic_json(self.directory(identity)/'meta.json',value)
                finally:self.pending.discard(identity)
    def get(self,identity):
        with self.lock:
            value=self._read(identity)
            if value['status']=='processing':self._submit(identity)
            return self._public(value)
    def snapshot(self,identities):
        with self.lock:
            values=[]
            for identity in identities:
                try:value=self._read(identity)
                except FileNotFoundError:raise NeedAction('needs_references','参考资料不存在，请重新上传') from None
                if value['status']!='ready':raise NeedAction('needs_references','参考资料尚未读取成功，请等待完成或移除失败资料')
                values.append(value)
            return values


_stores={}
_stores_lock=threading.Lock()
def reference_store():
    root=config.HOME/'private'/'course-references'
    with _stores_lock:
        if str(root) not in _stores:_stores[str(root)]=ReferenceStore(root)
        return _stores[str(root)]
