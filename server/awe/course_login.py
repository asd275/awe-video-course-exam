"""本机B站扫码会话：平台二维码、有限轮询及登录结果解析。"""
from __future__ import annotations

import base64
import io
import re
import threading
import time
from urllib.parse import parse_qsl,urlsplit
import requests

_sessions={}
_guard=threading.RLock()
_ttl=180
_endpoint='https://passport.bilibili.com/x/passport-login/web/qrcode/'


def _request(operation,params=None):
    try:
        response=requests.get(_endpoint+operation,params=params or {},timeout=(10,20),
            headers={'Referer':'https://www.bilibili.com/','User-Agent':'Mozilla/5.0'})
        response.raise_for_status();result=response.json()
    except (requests.RequestException,ValueError):return None
    return result.get('data') if isinstance(result,dict) and result.get('code')==0 and isinstance(result.get('data'),dict) else None


def start(site='bilibili'):
    if site!='bilibili':return {'ok':False,'error':'此入口仅用于课程平台登录'}
    value=_request('generate')
    if not value:return {'ok':False,'error':'暂时无法生成二维码'}
    key=value.get('qrcode_key');address=value.get('url')
    if not isinstance(key,str) or not re.fullmatch(r'[A-Za-z0-9]{16,64}',key) or not isinstance(address,str):
        return {'ok':False,'error':'二维码响应不完整'}
    parsed=urlsplit(address)
    if parsed.scheme!='https' or parsed.username or not (parsed.hostname=='bilibili.com' or (parsed.hostname or '').endswith('.bilibili.com')):
        return {'ok':False,'error':'二维码地址无效'}
    import segno
    image=io.BytesIO();segno.make(address,error='m').save(image,kind='png',scale=6,border=3)
    now=time.monotonic()
    with _guard:
        for expired in [item for item,until in _sessions.items() if until<=now]:_sessions.pop(expired,None)
        _sessions[key]=now+_ttl
    return {'ok':True,'key':key,'qr':'data:image/png;base64,'+base64.b64encode(image.getvalue()).decode('ascii'),'expires_in':_ttl}


def poll(key,site='bilibili'):
    if site!='bilibili' or not isinstance(key,str) or not re.fullmatch(r'[A-Za-z0-9]{16,64}',key):
        return {'ok':False,'error':'二维码会话无效'}
    with _guard:
        if _sessions.get(key,0)<=time.monotonic():
            _sessions.pop(key,None);return {'ok':True,'state':'expired'}
    value=_request('poll',{'qrcode_key':key})
    if value is None:return {'ok':False,'error':'暂时无法确认扫码状态'}
    states={86101:'waiting',86090:'scanned',86038:'expired',0:'ok'}
    state=states.get(value.get('code'))
    if state is None:return {'ok':False,'error':'扫码状态无效'}
    result={'ok':True,'state':state}
    if state in ('expired','ok'):
        with _guard:_sessions.pop(key,None)
    if state=='ok':
        address=urlsplit(str(value.get('url') or ''))
        if address.scheme!='https' or address.username or not (address.hostname=='bilibili.com' or (address.hostname or '').endswith('.bilibili.com')):
            return {'ok':False,'error':'登录结果地址无效'}
        accepted={'SESSDATA','bili_jct','DedeUserID','DedeUserID__ckMd5','sid'}
        values={name:content for name,content in parse_qsl(address.query) if name in accepted and content and not any(c in content for c in '\r\n;')}
        result.update(cookie='; '.join(name+'='+content for name,content in values.items()),has_sessdata=bool(values.get('SESSDATA')))
    return result
