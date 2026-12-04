"""B站链接、分集、字幕、音频转写和课件画面提取。"""
from __future__ import annotations
import json
import re
import shutil
import subprocess
import requests
from pathlib import Path
from urllib.parse import parse_qs,urlsplit
from . import config
from .bilibili import BilibiliClient
from .course_core import NeedAction,atomic_json,shared_url


def material_complete(value):
    return (isinstance(value,dict) and isinstance(value.get('transcript'),str)
            and len(value['transcript'].strip())>=100 and isinstance(value.get('frames'),list)
            and bool(value['frames']) and all(isinstance(x,dict) and isinstance(x.get('text'),str) for x in value['frames']))

def video_identity(url):
    parsed=urlsplit(shared_url(url));match=re.search(r'/video/(BV[0-9A-Za-z]+)',parsed.path)
    if not match:raise ValueError('分享链接尚未解析到视频编号')
    try:part=int(parse_qs(parsed.query).get('p',['1'])[0])
    except ValueError:raise ValueError('视频分集编号无效') from None
    if part<1:raise ValueError('视频分集编号无效')
    return match.group(1),part

def resolve_video(url,client=None):
    client=client or BilibiliClient(cookie=config.read_cookie('bilibili'))
    url=shared_url(url)
    if '/video/BV' not in url:
        response=client.s.get(url,timeout=25);response.raise_for_status();url=response.url
    bvid,part=video_identity(url)
    info=client.video_info(bvid)
    pages=info.get('pages') or []
    if part>len(pages):raise ValueError('链接指定的分集不存在')
    selected=pages[part-1]
    if selected.get('duration',0)>10800:raise ValueError('单集超过3小时，请提供较短分集')
    return {'bvid':bvid,'part':part,'cid':selected['cid'],'title':info['title'],
            'part_title':selected['part'],'duration':selected['duration'],
            'url':f'https://www.bilibili.com/video/{bvid}/?p={part}','owner':info.get('owner','')}

def download_track(client,item,path):
    path=Path(path)
    if path.exists() and path.stat().st_size>10000:return
    urls=[item.get('baseUrl') or item.get('base_url')]+(item.get('backupUrl') or item.get('backup_url') or [])
    urls=list(dict.fromkeys(url for url in urls if url))
    urls.sort(key=lambda url:0 if (urlsplit(url).hostname or '').endswith('.bilivideo.com') else 1)
    for url in urls:
        if not url:continue
        if url.startswith('http:'):url='https:'+url[5:]
        try:
            with client.s.get(url,timeout=(8,25),stream=True) as response:
                response.raise_for_status();size=0
                temp=path.with_suffix('.part')
                with temp.open('wb') as f:
                    for block in response.iter_content(1024*1024):
                        size+=len(block)
                        if size>800*1024*1024:raise RuntimeError('视频素材超过800MB限制')
                        f.write(block)
                temp.replace(path)
            return
        except requests.RequestException:continue
        except (OSError,RuntimeError):raise
        except Exception:continue
    raise NeedAction('needs_network','视频媒体下载失败，已尝试备用线路；请检查网络后继续，已完成的转写会保留')


def download_video(client,videos,path,progress=lambda message:None):
    tracks=sorted(videos,key=lambda x:(not str(x.get('codecs','')).startswith('avc'),x.get('bandwidth',0)))
    # 优先尝试平台返回的常规媒体节点，其余画质保留作备用，不修改签名地址。
    tracks.sort(key=lambda x:0 if (urlsplit(x.get('baseUrl') or x.get('base_url') or '').hostname or '').endswith('.bilivideo.com') else 1)
    for index,item in enumerate(tracks,1):
        progress(f'正在下载课程视频，尝试第{index}/{len(tracks)}组可用线路')
        try:
            download_track(client,item,path)
            return
        except NeedAction as error:
            if error.status!='needs_network':raise
    raise NeedAction('needs_network','课程视频各可用线路暂时无法连接；音频转写已保留，网络恢复后继续即可')

def extract_course(url,directory,progress=lambda message:None):
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    client=BilibiliClient(cookie=config.read_cookie('bilibili'),timeout=25)
    info=resolve_video(url,client)
    root=config.HOME/'course-cache'/f"{info['bvid']}-{info['cid']}";root.mkdir(parents=True,exist_ok=True)
    saved=root/'material.json'
    if saved.exists():
        result=json.loads(saved.read_text('utf-8'))
        if material_complete(result):
            atomic_json(directory/'课程素材.json',result);return result
    if not shutil.which('ffmpeg'):
        raise NeedAction('needs_dependencies','没有找到ffmpeg，请安装并加入系统路径后继续')
    progress('正在读取字幕和分集信息')
    transcript_path=root/'transcript.txt'
    transcript=transcript_path.read_text('utf-8') if transcript_path.exists() else ''
    if len(transcript.strip())<100:transcript=''
    else:progress('复用已完成的音频转写，继续提取课件画面')
    tracks=client.subtitles(info['bvid'],info['cid']) if not transcript else []
    if not transcript and tracks:
        track=next((x for x in tracks if str(x.get('lan','')).startswith('zh')),tracks[0])
        transcript=client.fetch_subtitle_text(track['url'])
    data=client.get('/x/player/playurl',{'bvid':info['bvid'],'cid':info['cid'],'fnval':16,'qn':32},wbi=False)
    if data.get('code',0)!=0:
        raise NeedAction('needs_bili_login','B站没有返回可播放视频，请检查视频权限或在控制台登录B站后继续')
    dash=(data.get('data') or {}).get('dash') or {}
    audio=dash.get('audio') or [];videos=dash.get('video') or []
    if not videos:
        raise NeedAction('needs_bili_login','没有取得可用的视频画面，未保存完整素材；请检查视频权限后继续')
    if not transcript:
        if not audio:raise NeedAction('needs_bili_login','视频没有可用字幕或音频，请在控制台登录B站后继续')
        progress('正在下载音频')
        download_track(client,min(audio,key=lambda x:x.get('bandwidth',0)),root/'audio.m4a')
        try:
            import numpy as np
            from faster_whisper import WhisperModel
        except ImportError:raise NeedAction('needs_dependencies','缺少转写组件，请安装 awe[course]') from None
        progress('正在本地转写音频，首次运行可能需要下载模型')
        cache=Path.home()/'.cache/huggingface/hub/models--Systran--faster-whisper-base/snapshots'
        existing=next((str(p) for p in cache.glob('*') if (p/'model.bin').is_file()),'base')
        model=WhisperModel(existing,device='cpu',compute_type='int8',cpu_threads=4,download_root=str(config.HOME/'models'))
        decoded=subprocess.run(['ffmpeg','-v','error','-i',str(root/'audio.m4a'),'-ar','16000','-ac','1','-f','f32le','pipe:1'],capture_output=True,check=True).stdout
        segments,_=model.transcribe(np.frombuffer(decoded,dtype=np.float32),language='zh',beam_size=3,vad_filter=True,condition_on_previous_text=False)
        rows=[];last=0
        for segment in segments:
            rows.append(f'[{int(segment.start)//60:02}:{int(segment.start)%60:02}] {segment.text.strip()}')
            if segment.start-last>120:
                progress(f"音频转写到{int(segment.start)//60}分钟，共{int(info['duration'])//60}分钟");last=segment.start
        transcript='\n'.join(rows)
    if len(transcript.strip())<100:raise RuntimeError('未取得足够课程文字，不能按标题猜测课程范围')
    (root/'transcript.txt').write_text(transcript,'utf-8')
    frames=[]
    if videos:
        progress('正在提取课件画面')
        download_video(client,videos,root/'video.mp4',progress)
        frame_dir=root/'frames';frame_dir.mkdir(exist_ok=True)
        interval=max(30,int(info['duration']/100))
        subprocess.run(['ffmpeg','-v','error','-y','-i',str(root/'video.mp4'),'-vf',f'fps=1/{interval}','-q:v','2',str(frame_dir/'%04d.jpg')],check=True,timeout=180)
        try:
            from rapidocr_onnxruntime import RapidOCR
            engine=RapidOCR(intra_op_num_threads=2,inter_op_num_threads=2)
            for i,path in enumerate(sorted(frame_dir.glob('*.jpg'))):
                if i%10==0:progress(f'正在识别课件画面，第{i+1}张')
                result,_=engine(str(path));text=' '.join(t for _,t,c in (result or []) if c>=0.5)
                frames.append({'second':int(interval*(i+0.5)),'text':text})
        except ImportError:raise NeedAction('needs_dependencies','缺少课件识别组件，请安装 awe[course]') from None
    # 长课程按均匀分段取材料，避免只分析开头。
    if not frames:raise RuntimeError('没有识别到课程画面，未保存完整素材缓存')
    if len(transcript)>50000:
        transcript='\n'.join(transcript[int(i*(len(transcript)-6000)/7):int(i*(len(transcript)-6000)/7)+6000] for i in range(8))
    value={'video':info,'transcript':transcript,'frames':frames,
           'warning':'自动转写与画面识别可能有误，公式和题目以原始来源为准'}
    atomic_json(saved,value);atomic_json(directory/'课程素材.json',value)
    return value
