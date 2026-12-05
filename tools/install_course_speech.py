"""显式安装课程转写模型，校验大小与仓库哈希；不读取或发送账号凭据。"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path

import requests
from awe import config

REPOSITORY='Systran/faster-whisper-base'
FILES=('config.json','model.bin','tokenizer.json','vocabulary.txt')


def valid(path,entry):
    if not path.is_file() or path.stat().st_size!=entry['size']:return False
    if entry.get('lfs',{}).get('sha256'):
        return hashlib.sha256(path.read_bytes()).hexdigest()==entry['lfs']['sha256']
    if entry.get('blobId'):
        return hashlib.sha1(b'blob '+str(path.stat().st_size).encode()+b'\0'+path.read_bytes()).hexdigest()==entry['blobId']
    return False


def install(endpoint,home):
    session=requests.Session()
    response=session.get(endpoint+'/api/models/'+REPOSITORY,params={'blobs':'true'},timeout=(8,30))
    response.raise_for_status();metadata=response.json();revision=metadata.get('sha','')
    if not re.fullmatch('[0-9a-f]{40}',revision):raise ValueError('模型仓库版本无效')
    entries={entry['rfilename']:entry for entry in metadata.get('siblings',[]) if entry['rfilename'] in FILES}
    if set(entries)!=set(FILES) or not all(isinstance(entry.get('size'),int) and entry['size']>0 for entry in entries.values()):
        raise ValueError('模型源缺少文件及校验信息')
    model_hash=entries['model.bin'].get('lfs',{}).get('sha256','')
    if not re.fullmatch('[0-9a-f]{64}',model_hash):raise ValueError('模型源没有提供权重校验值')
    root=home/'models'/'faster-whisper-base';root.mkdir(parents=True,exist_ok=True)
    print('Model:',REPOSITORY,'Revision:',revision,flush=True)
    for name in FILES:
        entry=entries[name];target=root/name;temporary=root/(name+'.part')
        if valid(target,entry):print('Verified existing:',name,flush=True);continue
        for attempt in range(3):
            try:
                offset=temporary.stat().st_size if temporary.exists() else 0
                if offset>=entry['size']:
                    if valid(temporary,entry):temporary.replace(target);break
                    offset=0
                headers={'Range':f'bytes={offset}-'} if offset else {}
                with session.get(endpoint+'/'+REPOSITORY+'/resolve/'+revision+'/'+name,headers=headers,stream=True,timeout=(8,45)) as download:
                    download.raise_for_status()
                    if offset and download.status_code==206:
                        if not download.headers.get('Content-Range','').startswith(f'bytes {offset}-'):raise ValueError('模型断点范围不一致')
                    else:offset=0
                    size=offset;reported=size
                    print('Downloading:',name,'attempt',attempt+1,'bytes',size,'/',entry['size'],flush=True)
                    with temporary.open('ab' if offset else 'wb') as stream:
                        for block in download.iter_content(1024*1024):
                            if not block:continue
                            size+=len(block)
                            if size>entry['size']:raise ValueError('下载文件大于仓库记录')
                            stream.write(block)
                            if size-reported>=16*1024*1024:
                                print(name,round(size/1024/1024,1),'MB /',round(entry['size']/1024/1024,1),'MB',flush=True);reported=size
                if not valid(temporary,entry):raise ValueError('模型文件校验未通过')
                temporary.replace(target);print('Verified:',name,flush=True);break
            except (requests.RequestException,ValueError) as error:
                print('Download retry:',name,type(error).__name__,flush=True)
                if attempt==2:raise
                time.sleep(1)
    record={'repository':REPOSITORY,'revision':revision,'source':endpoint,
        'files':{name:{'bytes':(root/name).stat().st_size,'SHA256':hashlib.sha256((root/name).read_bytes()).hexdigest()} for name in FILES}}
    (root/'install.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),'utf-8')
    print('Model installation verified:',root,flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--endpoint',choices=('https://huggingface.co','https://hf-mirror.com'),default='https://huggingface.co')
    parser.add_argument('--home',type=Path,default=config.HOME)
    args=parser.parse_args()
    try:install(args.endpoint,args.home)
    except Exception as error:
        print('Model installation failed:',type(error).__name__,file=sys.stderr);sys.exit(2)
