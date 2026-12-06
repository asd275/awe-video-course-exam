"""自动组卷页面和本机接口；密钥不回显，写操作限定同源请求。"""
from __future__ import annotations
import json
import hashlib
import re
from urllib.parse import urlsplit, quote
from pathlib import Path
from . import config
from .course_core import NeedAction

_WEB = Path(__file__).with_name('web')
PAGE = (_WEB/'course.html').read_text('utf-8').replace('__AWE_STYLE__',(_WEB/'course.css').read_text('utf-8')).replace(
    '__AWE_SCRIPT__',(_WEB/'course.js').read_text('utf-8')).replace(
    '__AWE_PREVIEW_SCRIPT__',(_WEB/'course-preview.js').read_text('utf-8')).replace(
    '__AWE_EVIDENCE_SCRIPT__',(_WEB/'course-evidence.js').read_text('utf-8')).replace(
    '__AWE_ICON_SCRIPT__',(_WEB/'course-icons.js').read_text('utf-8')).replace(
    '__AWE_ICONS__',(_WEB/'icons.svg').read_text('utf-8'))
UI_VERSION=hashlib.sha256(PAGE.encode('utf-8')).hexdigest()[:16]
PAGE=PAGE.replace('__AWE_UI_VERSION__',UI_VERSION)


def public_job(job, root=None):
    value = dict(job)
    value.pop('files', None)
    value.pop('settings_return',None)
    value['can_cancel_settings']=bool(job.get('settings_return')) and job['status']=='needs_settings'
    downloads = {}
    output_root = Path(config.load().get('out_dir') or config.OUT_DIR).resolve()
    for key, raw in job.get('files', {}).items():
        path = Path(raw).resolve()
        if output_root in path.parents and path.is_file():
            downloads[key] = '/files/'+quote(path.relative_to(output_root).as_posix())
    value['downloads'] = downloads
    from .course_delivery import delivery_progress
    value['delivery_progress']=delivery_progress(job,root,downloads)
    if job['status']=='needs_settings' and root:
        from .course_scope import scope_evidence
        value['scope_evidence']=scope_evidence(job,root)
    if job.get('workflow_version') and (job['status'] in ('needs_search_decision','search_paused','insufficient_questions') or (job['status']=='task_paused' and job.get('blueprint'))):
        from .course_workflow import search_state,search_summary
        value['search_choice']=search_state(job)
        from .course_existing import existing_plan,public_offer
        value['existing_offer']=public_offer(existing_plan(job,Path(root) if root else config.HOME/'course-jobs'/job['id']))
        if job['status'] not in ('search_paused','task_paused'):
            value.update(status='needs_search_decision',stage='等待选择是否继续找题',message=search_summary(job))
    return value


def handle_get(handler, path):
    if path in ('/','/index.html','/course'):
        handler._text(PAGE)
        return True
    if not path.startswith('/api/course/'):
        return False
    from .course_ai import public_settings
    from .course_jobs import manager
    def publish(job):return public_job(job,manager().store.directory(job['id']))
    try:
        if path == '/api/course/settings':
            handler._json(public_settings())
        elif path == '/api/course/browser':
            from .course_chrome import preference,status
            handler._json({**status(),'mode':preference()})
        elif path=='/api/course/assistant':
            from .course_assistant import status
            handler._json(status())
        elif path.startswith('/api/course/assistant/verification/'):
            identity=path.rsplit('/',1)[-1];job=manager().store.get(identity)
            if job['status'] in ('running','queued'):raise ValueError('任务正在运行')
            from .course_assistant import verification_state
            try:handler._json(verification_state(identity))
            except NeedAction as error:handler._json({'ok':False,'message':str(error),'status':error.status},409)
        elif path.startswith('/api/course/assistant/export-state/'):
            identity=path.rsplit('/',1)[-1];job=manager().store.get(identity)
            if job['status'] in ('running','queued'):raise ValueError('任务正在运行')
            from .course_assistant import export_state
            try:handler._json(export_state(identity))
            except NeedAction as error:handler._json({'ok':False,'message':str(error),'status':error.status},409)
        elif path.startswith('/api/course/references/'):
            from .course_references import reference_store
            handler._json(reference_store().get(path.rsplit('/',1)[-1]))
        elif path == '/api/course/login':
            from .course_bank import login_status
            handler._json(login_status())
        elif path == '/api/course/bilibili':
            handler._json({'has_cookie':bool(config.read_cookie('bilibili'))})
        elif path == '/api/course/jobs':
            handler._json([publish(j) for j in manager().store.recent()])
        elif path.startswith('/api/course/paper-preview/'):
            from .course_preview import paper_preview
            parts=path.split('/')
            if len(parts)!=6 or parts[-1] not in ('student','teacher'):raise ValueError('预览类型无效')
            job=manager().store.get(parts[-2]);public=publish(job)
            if parts[-1] not in public['downloads']:raise FileNotFoundError('试卷尚未导出')
            try:handler._json(paper_preview(job['files'][parts[-1]]))
            except ValueError as error:handler._json({'error':str(error)},400)
        elif path.startswith('/api/course/jobs/'):
            handler._json(publish(manager().store.get(path.rsplit('/', 1)[-1])))
        else:
            handler._json({'ok': False, 'error': '接口不存在'}, 404)
    except (ValueError, FileNotFoundError):
        handler._json({'ok': False, 'error': '作业不存在或编号无效'}, 404)
    return True


def handle_post(handler, path, body):
    if not path.startswith('/api/course/'):
        return False
    from .course_ai import save_settings, ModelClient
    from .course_bank import open_login
    from .course_jobs import manager
    def publish(job):return public_job(job,manager().store.directory(job['id']))
    try:
        if path == '/api/course/settings':
            result = save_settings(body)
        elif path=='/api/course/assistant/pair':
            if manager().store.active:raise NeedAction('browser_busy','请先停止正在运行的任务，再连接新的组卷助手')
            from .course_assistant import broker
            from .course_chrome import disconnect_extension
            disconnect_extension()
            result={'ok':True,**broker().pair()}
        elif path=='/api/course/assistant/folder':
            import os
            from .course_assistant import EXTENSION_ROOT
            if os.name=='nt':os.startfile(str(EXTENSION_ROOT.resolve()))
            result={'ok':True,'path':str(EXTENSION_ROOT.resolve())}
        elif path=='/api/course/assistant/probe':
            if manager().store.active:raise NeedAction('browser_busy','请先停止正在运行的任务，再检查助手连接')
            from .course_assistant import probe
            result=probe()
        elif path=='/api/course/assistant/watch-verification':
            result=publish(manager().watch_verification(str(body.get('id',''))))
        elif path == '/api/course/browser':
            from .course_chrome import set_preference
            if manager().store.active:raise NeedAction('browser_busy','请先停止正在运行的任务，再切换浏览器连接方式')
            result=set_preference(body.get('mode'))
        elif path == '/api/course/probe':
            result = ModelClient().probe()
        elif path == '/api/course/login':
            if manager().store.active:
                raise NeedAction('browser_busy', '作业正在运行，请等到需要登录或处理结束后打开登录窗口')
            result = open_login()
        elif path == '/api/course/login/close':
            from .course_bank import close_login
            from .course_chrome import preference
            if preference()=='extension' and manager().store.active:
                raise NeedAction('browser_busy','请先停止正在运行的任务，再断开Chrome连接')
            result = close_login()
        elif path == '/api/course/bilibili/qr/start':
            from . import course_login
            value=course_login.start('bilibili')
            if not value.get('ok'):raise NeedAction('needs_network','暂时无法获取B站二维码，请稍后重新获取')
            result={'ok':True,**{key:value[key] for key in ('key','qr','expires_in') if key in value}}
        elif path == '/api/course/bilibili/qr/poll':
            from . import course_login
            key=body.get('key')
            if not isinstance(key,str) or not re.fullmatch('[0-9a-zA-Z]{16,64}',key):raise ValueError('B站二维码编号无效，请重新获取')
            value=course_login.poll(key,'bilibili')
            if not value.get('ok'):raise NeedAction('needs_network','暂时无法确认B站扫码状态，请稍后重新获取二维码')
            state=value.get('state')
            if state=='ok':
                cookie=value.get('cookie')
                if not cookie or value.get('has_sessdata') is not True:raise NeedAction('needs_bili_login','尚未取得完整的B站登录信息，请重新扫码并在手机上确认')
                config.write_cookie('bilibili',cookie)
            messages={'ok':'B站登录信息已保存，可重试当前步骤。','waiting':'请用B站 App 扫码。',
                'scanned':'已扫码，请在手机上确认登录。','expired':'二维码已失效，请重新获取。'}
            if state not in messages:raise NeedAction('needs_bili_login','B站登录状态异常，请重新扫码')
            result={'ok':True,'state':state,'message':messages[state]}
        elif path == '/api/course/jobs':
            result = publish(manager().create(body))
        elif path == '/api/course/inspect-pagination':
            from .course_pagination import inspect_task_pagination
            result=inspect_task_pagination(manager(),str(body.get('id','')))
        elif path == '/api/course/resume':
            result = publish(manager().resume(str(body.get('id', ''))))
        elif path == '/api/course/stop':
            result=publish(manager().request_stop(str(body.get('id',''))))
        elif path == '/api/course/blueprint':
            result = publish(manager().approve_blueprint(str(body.get('id','')),body.get('changes'),str(body.get('revision',''))))
        elif path == '/api/course/configure':
            from .course_workflow import configure
            result=publish(configure(manager(),str(body.get('id','')),body.get('settings'),body.get('revision'),review_plan=body.get('review_plan',True),execution=body.get('execution')))
        elif path == '/api/course/edit-settings':
            from .course_workflow import reopen_settings
            result=publish(reopen_settings(manager(),str(body.get('id',''))))
        elif path == '/api/course/cancel-settings':
            from .course_workflow import cancel_settings
            result=publish(cancel_settings(manager(),str(body.get('id','')),body.get('revision')))
        elif path == '/api/course/clone':
            from .course_workflow import clone_course
            result=publish(clone_course(manager(),str(body.get('id',''))))
        elif path == '/api/course/search-decision':
            from .course_workflow import choose_search
            result=publish(choose_search(manager(),str(body.get('id','')),body.get('action'),body.get('revision'),
                generation_revision=body.get('generation_revision')))
        else:
            handler._json({'ok': False, 'error': '接口不存在'}, 404)
            return True
        handler._json(result)
    except NeedAction as error:
        handler._json({'ok': False, 'status': error.status, 'error': str(error)}, 409)
    except FileNotFoundError:
        handler._json({'ok': False, 'error': '课程或作业不存在，请刷新后重试'}, 400)
    except ValueError as error:
        handler._json({'ok': False, 'error': str(error)[:400] or '输入无效，请核对表单'}, 400)
    except Exception:
        handler._json({'ok': False, 'error': '操作失败，请检查本地组件与服务连接'}, 500)
    return True
