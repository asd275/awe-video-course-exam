"""把已导出的原生 Word 转成只读网页；不调用模型，不重新生成试卷。"""
import base64
import html
import posixpath
import re
import zipfile
from pathlib import Path
from lxml import etree

W='http://schemas.openxmlformats.org/wordprocessingml/2006/main'
R='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
M='http://schemas.openxmlformats.org/officeDocument/2006/math'
NS={'w':W,'m':M}


def paper_preview(path):
    try:return _paper_preview(path)
    except (zipfile.BadZipFile,etree.XMLSyntaxError,KeyError,OSError,TypeError,ValueError) as error:
        raise ValueError('试卷暂时无法解析，请重试或下载原 Word 查看') from error


def _paper_preview(path):
    path=Path(path)
    if path.suffix.lower()!='.docx':raise ValueError('只能预览已导出的 Word 试卷')
    warnings=set();parser=etree.XMLParser(resolve_entities=False,no_network=True)
    with zipfile.ZipFile(path) as archive:
        if sum(info.file_size for info in archive.infolist())>80*1024*1024:raise ValueError('文档过大，请下载原文件查看')
        root=etree.fromstring(archive.read('word/document.xml'),parser)
        rels={}
        if 'word/_rels/document.xml.rels' in archive.namelist():
            for relation in etree.fromstring(archive.read('word/_rels/document.xml.rels'),parser):
                if relation.get('TargetMode')!='External':rels[relation.get('Id')]=posixpath.normpath('word/'+relation.get('Target',''))
        numbering={};counters={}
        if 'word/numbering.xml' in archive.namelist():
            numbers=etree.fromstring(archive.read('word/numbering.xml'),parser)
            abstract={n.get('{'+W+'}abstractNumId'):n for n in numbers.findall('w:abstractNum',NS)}
            for num in numbers.findall('w:num',NS):
                ref=num.find('w:abstractNumId',NS)
                if ref is not None:numbering[num.get('{'+W+'}numId')]=abstract.get(ref.get('{'+W+'}val'))

        def math(node):
            if not isinstance(node.tag,str):return ''
            name=etree.QName(node).localname
            def part(key):
                child=node.find('m:'+key,NS)
                return ''.join(math(c) for c in child) if child is not None else '<mrow></mrow>'
            if name.endswith('Pr'):return ''
            if name=='t':return '<mtext>'+html.escape(node.text or '')+'</mtext>'
            if name=='f':return '<mfrac>'+part('num')+part('den')+'</mfrac>'
            if name in ('sSup','sSub','sSubSup'):
                tag={'sSup':'msup','sSub':'msub','sSubSup':'msubsup'}[name]
                return '<'+tag+'><mrow>'+part('e')+'</mrow>'+(' <mrow>'+part('sub')+'</mrow>' if name!='sSup' else '')+('<mrow>'+part('sup')+'</mrow>' if name!='sSub' else '')+'</'+tag+'>'
            if name=='rad':
                degree=node.find('m:deg',NS)
                return '<mroot><mrow>'+part('e')+'</mrow><mrow>'+part('deg')+'</mrow></mroot>' if degree is not None and ''.join(degree.itertext()).strip() else '<msqrt>'+part('e')+'</msqrt>'
            if name=='d':
                begin=node.find('m:dPr/m:begChr',NS);end=node.find('m:dPr/m:endChr',NS)
                return '<mrow><mo>'+html.escape(begin.get('{'+M+'}val','(') if begin is not None else '(')+'</mo>'+part('e')+'<mo>'+html.escape(end.get('{'+M+'}val',')') if end is not None else ')')+'</mo></mrow>'
            if name in ('nary','m','eqArr','acc','bar','groupChr'):warnings.add('复杂公式以原 Word 显示为准。')
            return '<mrow>'+''.join(math(child) for child in node)+'</mrow>'

        def image(node):
            relation=node.get('{'+R+'}embed') or node.get('{'+R+'}id');target=rels.get(relation,'')
            if not target.startswith('word/media/') or target not in archive.namelist():
                warnings.add('有一张外部或缺失图片未载入，请核对原 Word。');return '<span>[图片未载入]</span>'
            raw=archive.read(target);suffix=Path(target).suffix.lower()
            mime={'.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg','.gif':'image/gif','.webp':'image/webp','.bmp':'image/bmp'}.get(suffix)
            if not mime:
                warnings.add('文档含浏览器不支持的图片格式，请核对原 Word。');return '<span>[此图片请在 Word 查看]</span>'
            width=None
            for ancestor in node.iterancestors():
                tag=etree.QName(ancestor).localname
                if tag=='drawing':
                    extent=ancestor.find('.//{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}extent')
                    if extent is not None:
                        try:width=float(extent.get('cx'))/9525
                        except (TypeError,ValueError):pass
                    break
                if tag in ('shape','rect'):
                    match=re.search(r'(?:^|;)\s*width\s*:\s*([0-9.]+)(pt|px|in|cm|mm)',ancestor.get('style',''))
                    if match:width=float(match[1])*{'pt':96/72,'px':1,'in':96,'cm':96/2.54,'mm':96/25.4}[match[2]]
                    break
            size=' style="width:'+str(round(width,2))+'px"' if width is not None and 0<width<10000 else ''
            return '<img alt="试卷原图"'+size+' src="data:'+mime+';base64,'+base64.b64encode(raw).decode()+'">'

        def render(node):
            if not isinstance(node.tag,str):return ''
            name=etree.QName(node).localname;namespace=etree.QName(node).namespace
            if name=='AlternateContent':
                choice=next((child for child in node if isinstance(child.tag,str) and etree.QName(child).localname=='Choice'),None)
                if choice is None:choice=next((child for child in node if isinstance(child.tag,str) and etree.QName(child).localname=='Fallback'),None)
                return render(choice) if choice is not None else ''
            if namespace==M:
                if name=='oMath':return '<math xmlns="http://www.w3.org/1998/Math/MathML">'+math(node)+'</math>'
                return ''.join(render(child) for child in node)
            if name in ('blip','imagedata'):return image(node)
            if namespace==W:
                if name=='t':return html.escape(node.text or '')
                if name in ('br','cr'):return '<br>'
                if name=='tab':return '　'
                if name.endswith('Pr') or name in ('instrText','del','sectPr'):return ''
                inner=''.join(render(child) for child in node)
                if name=='r':
                    props=node.find('w:rPr',NS)
                    if props is not None:
                        for prop,tag in [('b','strong'),('i','em'),('u','u')]:
                            value=props.find('w:'+prop,NS)
                            if value is not None and value.get('{'+W+'}val') not in ('0','false','none'):inner='<'+tag+'>'+inner+'</'+tag+'>'
                        vertical=props.find('w:vertAlign',NS)
                        if vertical is not None:
                            tag='sup' if vertical.get('{'+W+'}val')=='superscript' else 'sub';inner='<'+tag+'>'+inner+'</'+tag+'>'
                    return inner
                if name=='p':
                    align=node.find('w:pPr/w:jc',NS);align=align.get('{'+W+'}val') if align is not None else 'left'
                    align=align if align in ('left','center','right','justify') else 'left'
                    num=node.find('w:pPr/w:numPr/w:numId',NS)
                    if num is not None:
                        identity=num.get('{'+W+'}val');definition=numbering.get(identity)
                        if definition is not None:
                            level=node.find('w:pPr/w:numPr/w:ilvl',NS);level=level.get('{'+W+'}val','0') if level is not None else '0'
                            lvl=definition.find("w:lvl[@w:ilvl='"+level+"']",NS)
                            if lvl is not None:
                                key=(identity,level);start=lvl.find('w:start',NS);initial=int(start.get('{'+W+'}val','1')) if start is not None else 1
                                counters[key]=counters.get(key,initial-1)+1;fmt=lvl.find('w:numFmt',NS);fmt=fmt.get('{'+W+'}val') if fmt is not None else 'decimal'
                                count=counters[key];label=chr(64+(count-1)%26+1) if fmt=='upperLetter' else chr(96+(count-1)%26+1) if fmt=='lowerLetter' else '•' if fmt=='bullet' else str(count)
                                text=lvl.find('w:lvlText',NS);pattern=text.get('{'+W+'}val','%1.') if text is not None else '%1.'
                                inner=html.escape(re.sub(r'%\d',lambda _:label,pattern))+'　'+inner
                    return '<p style="text-align:'+align+'">'+(inner or '<br>')+'</p>'
                if name=='tbl':return '<table>'+inner+'</table>'
                if name=='tr':return '<tr>'+inner+'</tr>'
                if name=='tc':
                    span=node.find('w:tcPr/w:gridSpan',NS);span=span.get('{'+W+'}val','1') if span is not None else '1'
                    return '<td colspan="'+str(min(30,max(1,int(span))))+'">'+inner+'</td>'
                return inner
            return ''.join(render(child) for child in node)

        content=render(root)
    document='<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>body{margin:0;padding:28px;color:#111;background:white;font:16px/1.9 "Microsoft YaHei",system-ui}p{margin:10px 0;white-space:pre-wrap;overflow-wrap:anywhere}img{max-width:100%;height:auto;vertical-align:middle}table{border-collapse:collapse;max-width:100%}td{border:1px solid #d3cec6;padding:8px;vertical-align:top}math{font-size:1.1em} @media(max-width:540px){body{padding:16px;font-size:15px}}</style></head><body>'+content+'</body></html>'
    return {'html':document,'warnings':sorted(warnings),'notice':'网页阅读预览保留原文及图片；分页、字体和复杂公式请以官网下载的 Word 为准。'}
