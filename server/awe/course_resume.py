"""阶段恢复记录：绑定输入，保存本地原图，拒绝身份签名地址。"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
from .course_core import atomic_json


def fingerprint(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')).hexdigest()


def seal_question(question):
    from bs4 import BeautifulSoup
    keys=('id','url','difficulty','coefficient','type','source','body_html','answer_html','text','image_text',
          'knowledge','media','answer_verified','selection_reason','answer_text','retrieval_origins','teaching_fit','answer_image_checks',
          'body_reading','body_image_readings','source_format_version')
    value={key:question[key] for key in keys if key in question}
    if not str(value.get('id','')).isdigit() or not value.get('body_html') or not value.get('answer_html'):
        raise ValueError('候选记录不完整，不能保存恢复记录')
    media=value.get('media',{});hashes={}
    for key in ('body_html','answer_html'):
        fragment=value[key]
        if 'getAnswerAndParse' in fragment or 'enVqdWFu=' in fragment:
            raise ValueError('候选仍含身份图片地址，不能保存恢复记录')
        for image in BeautifulSoup(fragment,'html.parser').find_all('img'):
            source=image.get('src','');path=media.get(source)
            if not source.startswith('media/') or not path or not Path(path).is_file():
                raise ValueError('候选图片尚未保存到本地，不能保存恢复记录')
    for key,raw in media.items():
        path=Path(raw)
        if not path.is_file():raise ValueError('候选图片缓存缺失')
        hashes[key]=hashlib.sha256(path.read_bytes()).hexdigest()
    checks=value.get('answer_image_checks',{})
    if not isinstance(checks,dict) or any(not isinstance(check,dict) or check.get('SHA256')!=hashes.get(key) for key,check in checks.items()):
        raise ValueError('答案原图核验记录与当前文件不符，必须重新读取后核验')
    value['media_sha256']=hashes
    return value


def usable_question(question):
    try:return question.get('media_sha256',{})==seal_question(question)['media_sha256']
    except (OSError,ValueError,TypeError,KeyError,AttributeError):return False


class StageMemo:
    def __init__(self,root,key):self.root=Path(root);self.key=key
    def read(self,name,default=None):
        try:
            record=json.loads((self.root/name).read_text('utf-8'))
            if record.get('version')==1 and record.get('key')==self.key:
                data=record['data']
                if default is None or isinstance(data,type(default)):return data
        except (OSError,ValueError,KeyError,AttributeError):pass
        return default
    def save(self,name,value):
        atomic_json(self.root/name,{'version':1,'key':self.key,'data':value})
