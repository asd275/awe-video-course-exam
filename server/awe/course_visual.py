"""把实际引用的本地原图排成带题号的视觉输入，不改写题文或推测公式。"""
from __future__ import annotations
import base64
import io
from pathlib import Path
from bs4 import BeautifulSoup
from PIL import Image,ImageDraw,ImageFont

VISUAL_INPUT_VERSION=1


def question_images(questions):
    result=[]
    try:font=ImageFont.load_default(size=20)
    except TypeError:font=ImageFont.load_default()
    for question in questions:
        for kind,field in (('body','body_html'),('answer','answer_html')):
            soup=BeautifulSoup(question.get(field,''),'html.parser')
            rows=[];height=0;part=1
            def flush():
                nonlocal rows,height,part
                if not rows:return
                board=Image.new('RGB',(max(440,max(picture.width for _,picture in rows)+24),height),'white');top=0
                for index,picture in rows:
                    ImageDraw.Draw(board).text((12,top+4),f'Q{question["id"]} {kind} image {index}',font=font,fill='black')
                    board.paste(picture,(12,top+34));top+=picture.height+46
                payload=io.BytesIO();board.save(payload,'PNG')
                result.append({'label':f'Q{question["id"]} {kind} original images, sheet {part}',
                    'url':'data:image/png;base64,'+base64.b64encode(payload.getvalue()).decode('ascii')})
                rows=[];height=0;part+=1
            for index,node in enumerate(soup.find_all('img'),1):
                raw=question.get('media',{}).get(node.get('src',''))
                if not raw:raise ValueError('视觉核验缺少本题引用的原图')
                path=Path(raw)
                if path.stat().st_size>20*1024*1024:raise ValueError('视觉核验原图过大')
                with Image.open(path) as source:
                    if source.width*source.height>40000000:raise ValueError('视觉核验原图尺寸过大')
                    rgba=source.convert('RGBA');picture=Image.new('RGB',rgba.size,'white');picture.paste(rgba,mask=rgba.getchannel('A'))
                # Keep the entire image, including the rightmost branch of a circuit.
                scale=min(4,max(1,80/max(1,picture.height)),1176/picture.width,1600/picture.height)
                if picture.width>100 and picture.height>60:scale=min(3,1176/picture.width,1600/picture.height)
                picture=picture.resize((max(1,round(picture.width*scale)),max(1,round(picture.height*scale))),Image.Resampling.LANCZOS)
                if height+picture.height+46>1800:flush()
                rows.append((index,picture));height+=picture.height+46
            flush()
    return result
