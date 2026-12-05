"""减少官网请求并在访问验证后退让；固定限速，不伪装浏览器或绕过验证。"""
from __future__ import annotations
import json
import threading
import time
from . import config
from .course_core import atomic_json

_lock=threading.RLock()


class SiteAccess:
    def __init__(self,path=None,clock=time.time,sleep=time.sleep,interval=6):
        self.path=path or config.HOME/'private'/'dom-assistant'/'site-access.json'
        self.clock=clock;self.sleep=sleep;self.interval=interval
    def read(self):
        try:value=json.loads(self.path.read_text('utf-8'))
        except (OSError,ValueError):return {}
        return value if isinstance(value,dict) else {}
    def remaining(self):
        with _lock:return max(0,self.read().get('not_before',0)-self.clock())
    def challenge(self,task,tab):
        with _lock:
            value=self.read();now=self.clock()
            # One challenged tab can unwind through multiple handlers.
            if value.get('last_challenge')==[task,tab] and now-value.get('challenge_at',0)<60:return value
            events=[stamp for stamp in value.get('challenge_events',[]) if 0<=now-stamp<600]+[now]
            delay=(30,120,300,600)[min(len(events)-1,3)]
            value.update(challenge_events=events[-10:],challenge_at=now,last_challenge=[task,tab],
                not_before=max(value.get('not_before',0),now+delay))
            atomic_json(self.path,value);return value
    def verified(self,task,revision):
        """人工验证已通过且内容稳定恢复，撤销本程序推测的长等待。"""
        with _lock:
            value=self.read()
            if value.get('verified_revision')==[task,revision] and value.get('not_before',0)<=self.clock():return
            # not_before is this application's heuristic, never a website
            # Retry-After instruction. Normal navigation spacing still applies.
            value['not_before']=min(value.get('not_before',0),self.clock())
            value['verified_revision']=[task,revision]
            atomic_json(self.path,value)
    def before_navigation(self,notify=lambda seconds:None):
        while True:
            with _lock:
                value=self.read();now=self.clock()
                remaining=max(value.get('not_before',0),value.get('last_navigation',0)+self.interval)-now
                if remaining<=0:
                    value['last_navigation']=now;value['navigation_count']=value.get('navigation_count',0)+1
                    atomic_json(self.path,value);return
            notify(remaining)
            self.sleep(min(.5,remaining))
