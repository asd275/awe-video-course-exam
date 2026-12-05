"""视频组卷的本地路径、设置和凭据存储。"""
from __future__ import annotations
import json
import os
import tempfile
from pathlib import Path


def data_home():
    location=os.environ.get('AWE_HOME')
    return Path(location).expanduser() if location else Path.home()/'.awe'


HOME=data_home()
_INITIAL_HOME=HOME
OUT_DIR=HOME/'out'
COOKIE_DIR=HOME/'cookies'
LOG_DIR=HOME/'logs'


def _cookie_directory():
    return COOKIE_DIR if COOKIE_DIR!=_INITIAL_HOME/'cookies' else HOME/'cookies'


def ensure_dirs():
    for directory in (HOME,HOME/'private',HOME/'out',_cookie_directory(),HOME/'logs'):
        directory.mkdir(parents=True,exist_ok=True)


def _write(path,text):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temporary=None
    try:
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,delete=False) as target:
            temporary=Path(target.name);target.write(text);target.flush();os.fsync(target.fileno())
        os.chmod(temporary,0o600);os.replace(temporary,path)
    finally:
        if temporary is not None:temporary.unlink(missing_ok=True)


def load():
    result={'out_dir':str(HOME/'out'),'webui_port':8770}
    try:value=json.loads((HOME/'config.json').read_text('utf-8'))
    except (OSError,ValueError):return result
    if isinstance(value,dict):result.update({key:value[key] for key in result if key in value})
    return result


def save(value):
    if not isinstance(value,dict):raise ValueError('配置必须是对象')
    selected={**load(),**{key:value[key] for key in ('out_dir','webui_port') if key in value}}
    port=selected['webui_port']
    if isinstance(port,bool) or not isinstance(port,int) or not 1<=port<=65535:raise ValueError('服务端口无效')
    if not isinstance(selected['out_dir'],str) or not selected['out_dir'].strip():raise ValueError('输出目录无效')
    _write(HOME/'config.json',json.dumps(selected,ensure_ascii=False,indent=2))


def cookie_path(site):
    if site!='bilibili':raise ValueError('仅支持课程平台登录资料')
    return _cookie_directory()/'bilibili.txt'


def read_cookie(site):
    try:return cookie_path(site).read_text('utf-8').strip()
    except FileNotFoundError:return ''


def write_cookie(site,value):
    if not isinstance(value,str) or any(character in value for character in '\r\n'):
        raise ValueError('登录资料格式无效')
    destination=cookie_path(site);_write(destination,value.strip()+'\n');return destination


def out_dir(sub=''):
    base=Path(load()['out_dir']).expanduser().resolve();target=(base/sub).resolve()
    if not target.is_relative_to(base):raise ValueError('输出目录超出配置范围')
    target.mkdir(parents=True,exist_ok=True);return target
