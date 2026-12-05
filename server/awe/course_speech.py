"""本地语音模型的查找、下载与可恢复错误；不记录下载地址或账号信息。"""
from __future__ import annotations

import os
import site
from pathlib import Path
from . import config
from .course_core import NeedAction

_DLL_DIRECTORIES=[]
_CUDA_PATHS=set()


def prepare_cuda_runtime():
    """Only extend this process's DLL search path with installed virtualenv runtimes."""
    if os.name!='nt':return
    paths=[]
    for root in site.getsitepackages():
        for package in ('cublas','cudnn','cuda_runtime','cuda_nvrtc'):
            path=Path(root)/'nvidia'/package/'bin'
            if path.is_dir():paths.append(str(path))
    for path in paths:
        if path not in _CUDA_PATHS:
            _DLL_DIRECTORIES.append(os.add_dll_directory(path));_CUDA_PATHS.add(path)
    if paths:
        existing=os.environ.get('PATH','').split(os.pathsep)
        os.environ['PATH']=os.pathsep.join(paths+[path for path in existing if path not in paths])


def speech_device():
    requested=os.environ.get('AWE_SPEECH_DEVICE','auto').lower().strip()
    if requested not in ('auto','cuda','cpu'):
        raise NeedAction('needs_speech_gpu','转写设备配置无效，AWE_SPEECH_DEVICE请选择cuda、auto或cpu；音频缓存会保留')
    if requested=='cpu':return 'cpu','int8'
    try:
        prepare_cuda_runtime()
        import ctranslate2
        count=ctranslate2.get_cuda_device_count()
        if count:
            types=ctranslate2.get_supported_compute_types('cuda',0)
            for compute in ('float16','int8_float16','float32'):
                if compute in types:return 'cuda',compute
            raise RuntimeError('unsupported CUDA compute type')
        if requested=='cuda':raise RuntimeError('CUDA device unavailable')
    except Exception:
        raise NeedAction('needs_speech_gpu','GPU转写未能初始化。请检查NVIDIA驱动及CUDA/cuDNN运行库；音频已保留，修复后继续原任务即可') from None
    return 'cpu','int8'


def complete_model(path):
    path=Path(path)
    return all((path/name).is_file() and (path/name).stat().st_size>0 for name in ('config.json','model.bin','tokenizer.json')) and any(item.is_file() and item.stat().st_size>0 for item in path.glob('vocabulary.*'))


def local_model():
    root=config.HOME/'models'
    candidates=[root/'faster-whisper-base']
    for cache in (root,Path.home()/'.cache/huggingface/hub'):
        candidates.extend(sorted((cache/'models--Systran--faster-whisper-base'/'snapshots').glob('*'),reverse=True))
    return next((path for path in candidates if complete_model(path)),None)


def load_speech_model(progress=lambda message:None):
    try:
        if os.environ.get('AWE_SPEECH_DEVICE','auto').lower().strip()!='cpu':prepare_cuda_runtime()
        from faster_whisper import WhisperModel
        from faster_whisper.utils import download_model
    except ImportError:
        raise NeedAction('needs_dependencies','缺少本地语音转写组件，请安装 awe[course]；已下载的音频会保留') from None
    device,compute=speech_device()
    path=local_model()
    if path is None:
        progress('音频已下载；正在首次下载本地语音转写模型（约150MB），需要连接模型下载源')
        try:path=Path(download_model('base',cache_dir=str(config.HOME/'models'),use_auth_token=False))
        except Exception:
            raise NeedAction('needs_speech_model','音频已下载，但本机语音转写模型尚未安装，在线下载未成功。请检查模型下载源的网络连接，或先安装本地语音模型后重试；无需重新下载音频，也无需重新建任务') from None
        if not complete_model(path):
            raise NeedAction('needs_speech_model','语音转写模型未下载完整，已保留音频。请补齐本地模型后重试，无需重新建任务')
    label='GPU（CUDA / '+compute+'）' if device=='cuda' else 'CPU（int8）'
    progress('正在加载'+label+'语音转写模型')
    try:
        model=WhisperModel(str(path),device=device,compute_type=compute,cpu_threads=4,local_files_only=True)
        model.awe_device_label=label
        progress(label+'语音转写模型已就绪')
        return model
    except NeedAction:raise
    except Exception:
        if device=='cuda':
            raise NeedAction('needs_speech_gpu','GPU语音模型未能载入。请检查CUDA/cuDNN运行库、显存及模型文件；音频已保留，修复后重试，不会静默改用CPU') from None
        raise NeedAction('needs_speech_model','本地语音转写模型未能载入，请检查模型文件是否完整以及本机转写组件；已下载的音频会保留') from None


def transcribe_audio(model,audio,duration,progress=lambda message:None):
    label=getattr(model,'awe_device_label','本地')
    progress('正在使用'+label+'转写已下载的课程音频')
    rows=[];last=0
    try:
        segments,_=model.transcribe(audio,language='zh',beam_size=3,vad_filter=True,condition_on_previous_text=False)
        for segment in segments:
            rows.append(f'[{int(segment.start)//60:02}:{int(segment.start)%60:02}] {segment.text.strip()}')
            if segment.start-last>120:
                progress(f"{label}音频转写到{int(segment.start)//60}分钟，共{int(duration)//60}分钟");last=segment.start
    except NeedAction:raise
    except RuntimeError:
        if str(label).startswith('GPU'):
            raise NeedAction('needs_speech_gpu','GPU转写执行未完成，请检查CUDA/cuDNN运行库和可用显存；已下载音频会保留，修复后继续原任务即可') from None
        raise
    return '\n'.join(rows)
