#!/usr/bin/env python3
"""生成 README 视频组卷横幅，沿用 DESIGN.md 的奶油色与炭黑文字。

在项目根目录运行 python tools/banner.py，依赖 Pillow 和中文字体。
"""
from pathlib import Path
import subprocess
from PIL import Image,ImageDraw,ImageFont

ROOT=Path(__file__).resolve().parents[1]
SCALE=2


def chinese_font():
    for candidate in (
        'C:/Windows/Fonts/msyh.ttc',
        '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
        '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc',
        '/System/Library/Fonts/PingFang.ttc',
    ):
        if Path(candidate).is_file():return candidate
    try:
        found=subprocess.run(['fc-match','-f','%{file}','Noto Sans CJK SC'],
            capture_output=True,text=True,check=True).stdout.strip()
        if found and Path(found).is_file():return found
    except (OSError,subprocess.CalledProcessError):pass
    raise RuntimeError('请安装 Noto Sans CJK 或微软雅黑中文字体后重新生成横幅')


def main():
    font_path=chinese_font()
    image=Image.new('RGB',(1280*SCALE,360*SCALE),'#f5f1ec')
    draw=ImageDraw.Draw(image)
    def text(position,value,size,color='#111111'):
        draw.text(tuple(round(v*SCALE) for v in position),value,
            font=ImageFont.truetype(font_path,size*SCALE),fill=color)
    text((64,32),'awe  /  视频课程智能组卷',17,'#626260')
    text((60,78),'视频自动组卷',58)
    text((64,171),'B站单集课程 → 教学范围 → 学科网原题 → 官网试卷',25,'#626260')
    draw.line((64*SCALE,242*SCALE,1216*SCALE,242*SCALE),fill='#d3cec6',width=SCALE)
    for x,number,title in ((64,'01','提供课程材料'),(448,'02','确认范围与要求'),(832,'03','官网组卷与下载')):
        text((x,262),number,13,'#7b7b78')
        text((x,288),title,21)
    output=ROOT/'docs/shots/video-course-banner.png'
    output.parent.mkdir(parents=True,exist_ok=True)
    image.resize((1280,360),Image.Resampling.LANCZOS).save(output)
    print('saved',output.relative_to(ROOT))


if __name__=='__main__':main()
