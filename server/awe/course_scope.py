"""范围确认前提供可回查的原文片段；只做文字匹配，不生成教学事实。"""
import json
import re
from functools import lru_cache
from pathlib import Path
from .course_precision import evidence_sources


@lru_cache(maxsize=16)
def _sources(path,stamp,enhanced):
    return evidence_sources(json.loads(Path(path).read_text('utf-8')),enhanced=enhanced)


def scope_evidence(job,root):
    path=Path(root)/'课程素材.json'
    if not path.is_file():return []
    sources=_sources(str(path),path.stat().st_mtime_ns,job.get('material_context_version')==1)
    result=[]
    for topic in (job.get('course_analysis') or job.get('analysis') or {}).get('topics',[]):
        phrase=re.sub(r'\s+','',topic)
        terms=[phrase]+[phrase[i:i+4] for i in range(max(0,len(phrase)-3))]
        matches=[]
        for source in sources:
            text=source['text'];compact=re.sub(r'\s+','',text)
            score=sum(len(term) for term in set(terms) if term and term in compact)
            if not score:continue
            hit=next((text.find(term) for term in terms if term in text),0)
            start=max(0,hit-70);end=min(len(text),max(hit+160,start+240))
            matches.append((score,{'location':source['location'],'channel':source.get('channel','transcript' if source['id'].startswith('v') else 'frame_ocr'),
                                  'quote':('…' if start else '')+text[start:end]+('…' if end<len(text) else ''),
                                  'second':source.get('second_start',(source.get('occurrence_seconds') or [None])[0])}))
        matches.sort(key=lambda item:item[0],reverse=True)
        result.append({'topic':topic,'matches':[item[1] for item in matches[:2]],
                       'notice':'相关原文按文字匹配列出，请对照判断是否属于本次教学范围。' if matches else '未找到直接对应的文字片段，请回看课程核对；这不代表视频一定没有讲授。'})
    return result
