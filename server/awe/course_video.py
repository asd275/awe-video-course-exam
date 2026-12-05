"""课程视频元数据及字幕接口；仅提供组卷流程实际需要的只读操作。"""
from __future__ import annotations

import math
from urllib.parse import urlsplit
import requests
from .course_core import NeedAction


class BilibiliClient:
    def __init__(self,cookie='',timeout=25,session=None):
        self.s=session if session is not None else requests.Session()
        self.timeout=timeout
        self.s.headers.update({'Referer':'https://www.bilibili.com/','User-Agent':'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36'})
        for entry in str(cookie).split(';'):
            name,separator,value=entry.strip().partition('=')
            if separator and name:self.s.cookies.set(name,value,domain='.bilibili.com',path='/')

    def _json(self,url,**options):
        try:
            response=self.s.get(url,timeout=self.timeout,**options)
            response.raise_for_status();value=response.json()
        except (requests.RequestException,ValueError):
            raise NeedAction('needs_network','课程平台暂时无法读取，请检查网络后继续；已保存的素材会保留') from None
        if not isinstance(value,dict):raise NeedAction('needs_network','课程平台返回的内容格式无效，请稍后继续')
        return value

    def get(self,path,params=None,wbi=False):
        if not isinstance(path,str) or not path.startswith('/x/') or '?' in path:
            raise ValueError('课程接口路径无效')
        if wbi:raise ValueError('课程读取不使用搜索签名接口')
        return self._json('https://api.bilibili.com'+path,params=params or {})

    def video_info(self,bvid):
        result=self.get('/x/web-interface/view',{'bvid':bvid})
        if result.get('code',0)!=0:
            raise NeedAction('needs_bili_login','课程无法访问，请确认视频存在、账号已登录且有访问权限')
        data=result.get('data') or {}
        pages=[{'cid':part['cid'],'part':str(part.get('part') or '课程分集'),
            'duration':part.get('duration',0)} for part in data.get('pages',[]) if isinstance(part,dict) and part.get('cid')]
        if not pages:raise ValueError('视频没有可读取的分集信息')
        return {'title':str(data.get('title') or '课程视频'),'pages':pages,
            'owner':str((data.get('owner') or {}).get('name') or '')}

    def subtitles(self,bvid,cid):
        result=self.get('/x/player/v2',{'bvid':bvid,'cid':cid})
        if result.get('code',0)!=0:return []
        values=(((result.get('data') or {}).get('subtitle') or {}).get('subtitles') or [])
        tracks=[]
        for item in values:
            if not isinstance(item,dict):continue
            address=str(item.get('subtitle_url') or '')
            if address.startswith('//'):address='https:'+address
            if address:tracks.append({'lan':str(item.get('lan') or ''),'url':address})
        return tracks

    def fetch_subtitle_text(self,address):
        target=urlsplit(address)
        host=target.hostname or ''
        if target.scheme!='https' or target.username or not any(host==domain or host.endswith('.'+domain) for domain in ('hdslb.com','bilibili.com')):
            raise ValueError('字幕地址不是课程平台的HTTPS资源')
        payload=self._json(address)
        if not isinstance(payload.get('body'),list):return ''
        lines=[]
        for segment in payload['body']:
            if not isinstance(segment,dict) or not isinstance(segment.get('content'),str):continue
            try:second=float(segment.get('from',0))
            except (ValueError,TypeError):continue
            if not math.isfinite(second) or second<0:continue
            text=segment['content'].strip()
            if text:
                minute,remainder=divmod(int(second),60)
                lines.append('[{:02d}:{:02d}] {}'.format(minute,remainder,text))
        return '\n'.join(lines)
