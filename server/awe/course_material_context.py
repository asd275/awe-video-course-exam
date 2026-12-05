"""本地整理讲解与画面OCR；不读取图片、不发请求、不推断图形语义。"""
from __future__ import annotations

import math
import re

VERSION=1
LIMITATIONS=[
    '画面仅经过本地OCR，没有调用视觉模型；箭头方向、运动关系及图形含义未被直接识别。',
    '时间邻近只用于对照讲解与画面文字，不能单独证明两者含义一致；识别错字和公式不自动补写。']
STAMP=re.compile(r'^\s*\[(?:(\d{1,3}):)?(\d{1,3}):(\d{2})\]')


def clock(second):
    second=int(second);return f'{second//60:02}:{second%60:02}'


def sample(items,maximum):
    if len(items)<=maximum:return items
    return [items[round(i*(len(items)-1)/(maximum-1))] for i in range(maximum)]


def valid_second(value):
    return type(value) in (int,float) and math.isfinite(value) and value>=0


def transcript_chunks(text):
    chunks=[];parts=[];size=0;times=[];last_time=None;monotonic=True
    def flush():
        nonlocal parts,size,times
        if parts:
            chunks.append({'text':'\n'.join(parts),'times':times});parts=[];size=0;times=[]
    for line in text.splitlines():
        match=STAMP.match(line);second=None
        if match:
            hours,minutes,seconds=match.groups();second=int(hours or 0)*3600+int(minutes)*60+int(seconds)
            if int(seconds)>=60 or (hours is not None and int(minutes)>=60):
                monotonic=False;second=None
            if second is not None:
                if last_time is not None and second<last_time:monotonic=False
                last_time=second
        # Chunk within original lines rather than gluing unrelated sampled text.
        for offset in range(0,max(1,len(line)),1800):
            part=line[offset:offset+1800]
            if parts and size+len(part)+1>1800:flush()
            parts.append(part);size+=len(part)+1
            if second is not None:times.append(second)
    flush()
    return chunks,monotonic


def material_context(material):
    transcript=material.get('transcript','');frames=material.get('frames',[])
    chunks,ordered=transcript_chunks(transcript)
    sources=[]
    for index,chunk in sample(list(enumerate(chunks)),28):
        source={'id':f'v{index+1}','text':chunk['text'],'kind':'video','channel':'transcript'}
        if chunk['times'] and ordered:
            source.update(second_start=min(chunk['times']),second_end=max(chunk['times']))
            source['location']='讲解文字 '+clock(source['second_start'])+'–'+clock(source['second_end'])
        else:source['location']=f'讲解文字片段{index+1}（无可靠时间对齐）'
        sources.append(source)
    voices=list(sources);groups={};empty=0
    for index,frame in enumerate(frames):
        text=frame.get('text','')
        canonical=re.sub(r'\s+','',text)
        if not canonical:empty+=1;continue
        # Only whitespace-identical text is merged. Digits, signs and words
        # remain distinct so a changed formula is never deduplicated away.
        if canonical not in groups:
            groups[canonical]={'id':f'f{index+1}','text':text,'kind':'video','channel':'frame_ocr',
                'occurrence_seconds':[],'occurrence_count':0}
        group=groups[canonical];group['occurrence_count']+=1
        if valid_second(frame.get('second')):group['occurrence_seconds'].append(frame['second'])
    selected=sample(list(groups.values()),100)
    allowance=max(1,(80000-sum(len(x['text']) for x in voices))//max(1,len(selected)))
    truncated=0
    for group in selected:
        source={**group,'text':group['text'][:min(1800,allowance)]}
        if len(source['text'])<len(group['text']):truncated+=1
        times=source['occurrence_seconds'];source['nearby_source_ids']=[]
        source['location']='画面OCR'+('约'+clock(times[0]) if times else '（无时间标记）')
        if source['occurrence_count']>1:source['location']+='，相同文字出现'+str(source['occurrence_count'])+'次'
        for voice in voices:
            if 'second_start' in voice and any(voice['second_start']-45<=t<=voice['second_end']+45 for t in times):
                source['nearby_source_ids'].append(voice['id'])
        sources.append(source)
    frames_with_text=len(frames)-empty
    warnings=list(LIMITATIONS)
    if not any('second_start' in x for x in voices):warnings.append('讲解文字没有可靠时间标记，本次未建立画面与讲解的时间关联。')
    if empty:warnings.append(f'{empty}张画面未识别出文字，不代表这些画面没有教学内容。')
    if len(chunks)>28 or len(groups)>100:warnings.append('课程材料超出上下文容量，按全程均匀选取片段，未选部分不能视为已完整核对。')
    if truncated:warnings.append(f'{truncated}组画面文字仅使用原文摘录，未提供部分不能作为已核对依据。')
    report={'version':VERSION,'mode':'transcript_and_frame_ocr','visual_model_used':False,
        'frame_count':len(frames),'frames_with_text':frames_with_text,'empty_frame_count':empty,
        'unique_frame_texts':len(groups),'merged_frame_count':frames_with_text-len(groups),
        'selected_frame_texts':len(selected),'truncated_frame_texts':truncated,'aligned_frame_texts':sum(bool(x['nearby_source_ids']) for x in sources if x['channel']=='frame_ocr'),
        'transcript_chunks':len(chunks),'selected_transcript_chunks':len(voices),
        'raw_text_chars':len(transcript)+sum(len(x.get('text','')) for x in frames),
        'context_text_chars':sum(len(x['text']) for x in sources),'warnings':warnings}
    return {'version':VERSION,'video':material.get('video',{}),'sources':sources,'material_review':report}


def analysis_context(context):
    """紧凑传输格式；每份原文仅出现一次，避免大量重复字段挤占上下文。"""
    return {'video':context['video'],
        'transcript_segments':[[x['id'],x.get('second_start'),x.get('second_end'),x['text']]
            for x in context['sources'] if x['channel']=='transcript'],
        'frame_texts':[[x['id'],x['occurrence_seconds'],x['nearby_source_ids'],x['text']]
            for x in context['sources'] if x['channel']=='frame_ocr'],
        'limitations':context['material_review']['warnings']}
