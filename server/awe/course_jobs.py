"""网页、命令行与工具接口共用的可恢复组卷流水线。"""
from __future__ import annotations
import json
import math
import threading
import traceback
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from . import config
from .course_core import CourseRequest, JobStore, NeedAction, atomic_json, validate_selection, acquire_lease, request_dict


class CourseJobs:
    def __init__(self, root=None, output=None, model_factory=None, extractor=None, browser_factory=None, bank_factory=None, official_exporter=None, reference_store=None, precision=True):
        self.store = JobStore(root or config.HOME/'course-jobs')
        self.output = Path(output or config.out_dir('course'))
        self.model_factory = model_factory
        self.extractor = extractor
        self.browser_factory = browser_factory
        self.bank_factory = bank_factory
        self.official_exporter = official_exporter
        self.reference_store = reference_store
        self.precision = precision
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='course')
        self.lock = threading.RLock()
        self.execution = threading.Lock()
        self.leases = {}

    def create(self, value, background=True):
        request = CourseRequest.from_dict(value)
        review=value.get('review_blueprint',False)
        if not isinstance(review,bool):raise ValueError('查看组卷目标选项须为布尔值')
        references=[]
        if request.reference_ids:
            from .course_references import reference_store,descriptions
            references=(self.reference_store or reference_store()).snapshot(request.reference_ids)
        job = self.store.create(request)
        if self.precision:self.store.update(job['id'],precision_version=1,review_blueprint=review)
        if references:
            atomic_json(self.store.directory(job['id'])/'参考资料.json',references)
            self.store.update(job['id'],references=descriptions(references))
        return self.resume(job['id'], background)

    def approve_blueprint(self,identity,value,revision,background=True):
        from .course_precision import edit_blueprint,evidence_sources
        from .course_resume import StageMemo,fingerprint
        with self.lock:
            job=self.store.get(identity)
            if job['status']!='needs_blueprint' or job.get('precision_version')!=1:
                raise NeedAction('selection_invalid','当前作业不在目标调整阶段，请刷新后查看进度')
            if revision!=job.get('blueprint_key'):raise NeedAction('needs_blueprint','目标已发生变化，请刷新页面后重新调整')
            lease=acquire_lease(self.store.directory(identity)/'run.lock')
            if lease is None:raise NeedAction('browser_busy','作业正在处理，请等待后重试')
            try:
                root=self.store.directory(identity);memo=StageMemo(root/'precision',job['precision_base_key'])
                saved=memo.read('目标清单.json',{})
                if not saved or saved.get('approved'):raise NeedAction('needs_blueprint','目标已确认，请刷新查看进度')
                material=json.loads((root/'课程素材.json').read_text('utf-8'))
                plan=edit_blueprint(saved['plan'],value,evidence_sources(material),CourseRequest.from_dict(job['request']))
                memo.save('目标清单.json',{'plan':plan,'approved':True})
                self.store.update(identity,blueprint=plan,blueprint_key=fingerprint(plan))
            finally:lease.close()
            return self.resume(identity,background)

    def resume(self, identity, background=True):
        with self.lock:
            job = self.store.get(identity)
            if job['status'] in ('running','queued') or (job['status']=='completed' and job.get('export_source')=='xkw_official') or identity in self.store.active:
                return job
            lease=acquire_lease(self.store.directory(identity)/'run.lock')
            if lease is None:
                return self.store.get(identity)
            self.leases[identity]=lease
            try:
                if job['status']=='completed' and (self.store.directory(identity)/'已核验原题.json').exists():
                    questions=json.loads((self.store.directory(identity)/'已核验原题.json').read_text('utf-8'))
                    atomic_json(self.store.directory(identity)/'选题估时.json',{'题号':[q['id'] for q in questions],'预计分钟':job.get('estimated_minutes')})
                self.store.update(identity, status='queued', message='正在检查已完成步骤', estimated_minutes=None,files={},export_source=None,reused_steps=[])
                if background:
                    self.worker.submit(self.run, identity)
                    return self.store.get(identity)
            except Exception:
                self.leases.pop(identity).close()
                raise
        self.run(identity)
        return self.store.get(identity)

    def close(self):
        self.worker.shutdown(wait=True)
        with self.lock:
            for lease in self.leases.values():lease.close()
            self.leases.clear()

    def run(self, identity):
        with self.execution:
            stage = '检查模型配置'
            execution_lease=None
            pipeline_lease=None
            resources=ExitStack()
            try:
                pipeline_lease=acquire_lease(self.store.root.parent/'private'/'course-pipeline.lock')
                if pipeline_lease is None:
                    raise NeedAction('browser_busy','另一个组卷作业正在处理，请结束后继续此作业')
                from .course_ai import ModelClient
                from .course_media import extract_course, material_complete
                from .course_bank import bank_browser, QuestionBank
                from .course_official import export_official_paper,restore_official_paper
                from .course_resume import StageMemo,fingerprint,seal_question,usable_question
                request = CourseRequest.from_dict(self.store.get(identity)['request'])
                root = self.store.directory(identity)
                from .course_references import model_context,descriptions
                references=[];reference_key=''
                if request.reference_ids:
                    stage='读取作业参考资料'
                    try:references=json.loads((root/'参考资料.json').read_text('utf-8'))
                    except (OSError,ValueError):raise NeedAction('needs_references','作业参考资料快照缺失，请重新上传资料并新建作业') from None
                    if [x.get('id') for x in references]!=request.reference_ids:
                        raise NeedAction('needs_references','作业参考资料不一致，请新建作业')
                    reference_key=fingerprint(references)
                reference_context=model_context(references)
                output = self.output/identity
                def progress(message):
                    self.store.update(identity, status='running', stage=stage, message=message)
                reused=[]
                def reuse(name):
                    if name not in reused:reused.append(name)
                    self.store.update(identity,reused_steps=list(reused))
                model=None;context=None;opened=False;bank=None
                def get_model():
                    nonlocal model
                    if model is None:
                        progress('正在检查模型服务')
                        model=(self.model_factory or ModelClient)();model.probe()
                    return model
                def get_context():
                    nonlocal context,opened,execution_lease
                    if not opened:
                        execution_lease=acquire_lease(self.store.root.parent/'private'/'course-execution.lock')
                        if execution_lease is None:
                            raise NeedAction('browser_busy','题库登录窗口仍开着。完成登录后，请点击“完成登录并关闭窗口”，再继续此作业')
                        context=resources.enter_context((self.browser_factory or bank_browser)());opened=True
                    return context
                def get_bank(online=False):
                    nonlocal bank
                    if online and not opened:
                        bank=(self.bank_factory or QuestionBank)(get_context(),progress)
                    elif bank is None:bank=(self.bank_factory or QuestionBank)(None,progress)
                    return bank
                stage = '提取课程材料'
                progress('准备读取链接指定的分集')
                saved = root/'课程素材.json'
                material = json.loads(saved.read_text('utf-8')) if saved.exists() else None
                if not material_complete(material):
                    get_model()
                    for stale in ('课程分析.json','已核验原题.json'):(root/stale).unlink(missing_ok=True)
                    self.store.update(identity,analysis=None,files={})
                    material=(self.extractor or extract_course)(request.url, root, progress)
                else:reuse('课程素材')
                if not material_complete(material):
                    raise RuntimeError('课程材料不完整，不能继续分析或组卷')
                atomic_json(saved, material)
                stage = '分析课程范围'
                progress('正在分析本分集的知识点与题型')
                saved = root/'课程分析.json'
                analysis = json.loads(saved.read_text('utf-8')) if saved.exists() else None
                if analysis is not None and (analysis.get('user_requirements','')!=request.requirements or analysis.get('references_key','')!=reference_key):
                    analysis=None
                    for stale in ('已核验原题.json','选题估时.json'):(root/stale).unlink(missing_ok=True)
                    self.store.update(identity,requirements_feedback='')
                if analysis is None:
                    if references:analysis=get_model().analyze(material,requirements=request.requirements,references=reference_context)
                    else:analysis=get_model().analyze(material,requirements=request.requirements) if request.requirements else get_model().analyze(material)
                else:reuse('课程分析')
                analysis['user_requirements']=request.requirements
                if references:
                    analysis['references_key']=reference_key
                    reference_context=model_context(references,analysis.get('keywords',[])+analysis.get('topics',[]))
                    partial={x['id']:x['partial'] for x in reference_context}
                    analysis['references']=[{**x,'partial':partial[x['id']]} for x in descriptions(references)]
                atomic_json(saved, analysis)
                self.store.update(identity, analysis=analysis)
                if self.store.get(identity).get('precision_version')==1:
                    from .course_precision_jobs import run_precision
                    def set_stage(name,message):
                        nonlocal stage
                        stage=name;progress(message)
                    run_precision(self,identity,request,material,analysis,reference_context,root,output,get_model,get_bank,get_context,set_stage,reuse)
                    return
                memo=StageMemo(root,fingerprint({'request':request_dict(request),'analysis':analysis,'material':fingerprint(material)}))
                checkpoint = root/'已核验原题.json'
                selected=None
                if checkpoint.exists():
                    try:
                        selected = json.loads(checkpoint.read_text('utf-8'))
                        validate_selection([q['id'] for q in selected], selected, request.count, request.difficulty)
                        if any('media_sha256' in q and not usable_question(q) for q in selected):
                            raise ValueError('已核验原图发生变化，不能直接复用')
                        reuse('已核验原题和选题结果')
                    except ValueError:
                        checkpoint.replace(root/'未通过内容核验的旧题目.json')
                        selected=None
                if selected is not None and (root/'选题估时.json').exists():
                    timing=json.loads((root/'选题估时.json').read_text('utf-8'))
                    estimate=timing.get('预计分钟')
                    if timing.get('题号')==[q['id'] for q in selected] and not isinstance(estimate,bool) and isinstance(estimate,(int,float)) and math.isfinite(estimate) and 0<estimate<=request.minutes:
                        self.store.update(identity,estimated_minutes=estimate)
                if selected is None:
                    def forget_candidate(key):
                        previous=memo.read('候选原题.json',{})
                        memo.save('候选原题.json',{'complete':False,'questions':[q for q in previous.get('questions',[]) if q['id']!=key]})
                        for name in ('候选识别进度.json','已核验原题进度.json'):
                            values=memo.read(name,{})
                            values.pop(key,None);memo.save(name,values)
                        memo.save('选题结果.json',{})
                    stage = '检索题库原题'
                    candidate_state=memo.read('候选原题.json',{})
                    saved_candidates=candidate_state.get('questions',[])
                    cached={q['id']:q for q in saved_candidates if usable_question(q)}
                    if candidate_state.get('complete') and len(cached)==len(saved_candidates):
                        candidates=list(cached.values());reuse('候选原题和原图')
                        progress(f'复用已保存的{len(candidates)}道候选原题，无需重新检索')
                    else:
                        get_model()
                        progress('正在补齐尚未完成的题库检索与原图保存')
                        bank=get_bank(online=True)
                        incoming=bank.search(analysis, request.difficulty, request.count)
                        candidates=[]
                        for index,q in enumerate(incoming,1):
                            if q['id'] in cached:
                                value=cached[q['id']];reuse('已保存的候选原图')
                            else:
                                stage='保存候选原题与原图'
                                progress(f'正在保存候选原图：{index}/{len(incoming)}')
                                try:value=seal_question(bank.snapshot(q,root) if hasattr(bank,'snapshot') else q)
                                except ValueError:continue
                                cached[q['id']]=value
                                memo.save('候选原题.json',{'complete':False,'questions':list(cached.values())})
                            candidates.append(value)
                        memo.save('候选原题.json',{'complete':True,'questions':candidates})
                    if len(candidates) < request.count:
                        raise NeedAction('insufficient_questions', f'当前取得{len(candidates)}道符合难度的原题，少于{request.count}题。请检查题库权限或调整参数后新建作业')
                    stage = '识别原题公式与配图'
                    described=memo.read('候选识别进度.json',{})
                    values=[]
                    for index,q in enumerate(candidates,1):
                        previous=described.get(q['id'],{})
                        if previous.get('input')==fingerprint(q) and previous.get('invalid'):
                            reuse('已排除的无效候选');continue
                        if previous.get('input')==fingerprint(q) and usable_question(previous.get('question',{})):
                            value=previous['question'];reuse('已识别公式和配图')
                        else:
                            progress(f'正在识别尚未完成的候选公式与配图：{index}/{len(candidates)}')
                            reader=get_bank()
                            try:result=reader.describe([q],root) if hasattr(reader,'describe') else [q]
                            except NeedAction as error:
                                if error.status=='needs_login':forget_candidate(q['id'])
                                raise
                            if not result:
                                described[q['id']]={'input':fingerprint(q),'invalid':True}
                                memo.save('候选识别进度.json',described);continue
                            value=seal_question(result[0])
                            described[q['id']]={'input':fingerprint(q),'question':value}
                            memo.save('候选识别进度.json',described)
                        values.append(value)
                    candidates=values
                    if len(candidates)<request.count:
                        raise NeedAction('insufficient_questions',f'图片完整且识别通过的候选仅{len(candidates)}道，不足{request.count}道；已有原图与识别结果已保存')
                    selected = None
                    selection_feedback=''
                    saved_choice=memo.read('选题结果.json',{})
                    verified=memo.read('已核验原题进度.json',{})
                    for attempt in range(3):
                        stage = '筛选课程配套原题'
                        progress(f'正在从{len(candidates)}道候选中选题')
                        selection_analysis={**analysis,'selection_feedback':selection_feedback} if selection_feedback else analysis
                        pool_key=fingerprint(candidates)
                        if attempt==0 and saved_choice.get('pool_key')==pool_key:
                            choice=saved_choice['choice'];reuse('模型筛题结果')
                            progress('复用已完成的选题，只补核验尚未完成的原题')
                        else:
                            choice = get_model().select(selection_analysis, candidates, request,references=reference_context) if references else get_model().select(selection_analysis, candidates, request)
                        if request.requirements or references:
                            check_label='补充要求及参考资料' if references else '补充要求'
                            satisfied=choice.get('requirements_satisfied')
                            feedback=choice.get('requirements_feedback')
                            if not isinstance(satisfied,bool) or not isinstance(feedback,str) or not feedback.strip():
                                selection_feedback=f'上一轮没有核对用户{check_label}。请返回布尔值requirements_satisfied和非空requirements_feedback，逐项说明是否满足，不能忽略要求。'
                                if attempt<2:continue
                                raise NeedAction('selection_invalid',f'模型未完成{check_label}的核对，已重试3次；未导出试卷，可以继续原作业重试')
                            if not satisfied:
                                raise NeedAction('requirements_unmet','补充要求或参考资料要求暂未满足：'+feedback.strip()[:600])
                        ids = choice.get('selected_ids')
                        pool = {q['id']: q for q in candidates}
                        if not isinstance(ids, list) or len(ids) != request.count:
                            raise NeedAction('insufficient_questions', '符合本课程范围和用时的原题不足，未生成试卷；可调整参数后新建作业')
                        if not all(isinstance(x, str) and x in pool for x in ids) or len(set(ids)) != len(ids):
                            raise RuntimeError('模型返回了重复或候选之外的题号，已阻止生成')
                        estimate = choice.get('estimated_minutes')
                        if isinstance(estimate, bool) or not isinstance(estimate, (int, float)) or not math.isfinite(estimate) or estimate<=0:
                            selection_feedback='上一轮estimated_minutes无效。请返回基于所选题目的正数用时估计，不能以考试时限代替实际估计。'
                            if attempt<2:continue
                            raise NeedAction('selection_invalid','模型未返回有效的作答用时估计，已重试；请继续此作业重试，无需重新提取视频')
                        if estimate>request.minutes:
                            selection_feedback=f'上一轮预计需要{estimate}分钟，超过考试时限{request.minutes}分钟。请保持{request.count}题和难度，改选更适合在时限内完成的原题。允许提前完成，不需要凑满时间。'
                            if attempt<2:continue
                            raise NeedAction('time_exceeded',f'已重新筛选3次，本轮仍预计需要{estimate:g}分钟，超过{request.minutes}分钟时限；当前没有导出试卷。可以继续此作业重新筛选，或调整参数后新建作业')
                        memo.save('选题结果.json',{'pool_key':pool_key,'choice':choice})
                        stage = '取得官方答案与原图'
                        values, rejected = [], set()
                        reasons = choice.get('reasons') or {}
                        for index, key in enumerate(ids, 1):
                            progress(f'正在核验第{index}/{request.count}题')
                            try:
                                previous=verified.get(key,{})
                                if previous.get('input')==fingerprint(pool[key]) and usable_question(previous.get('question',{})):
                                    q=previous['question'];reuse('已完成的原题核验')
                                else:q = get_bank().materialize(pool[key], root)
                                validate_selection([key], [q], 1, request.difficulty)
                                q['selection_reason'] = str(reasons.get(key, ''))[:600]
                                q=seal_question(q)
                                verified[key]={'input':fingerprint(pool[key]),'question':q}
                                memo.save('已核验原题进度.json',verified)
                                values.append(q)
                            except NeedAction as error:
                                if error.status=='needs_login':forget_candidate(key)
                                raise
                            except ValueError:
                                rejected.add(key)
                        if not rejected:
                            selected = values
                            self.store.update(identity, estimated_minutes=estimate)
                            if request.requirements or references:self.store.update(identity,requirements_feedback=feedback.strip()[:2000])
                            break
                        candidates = [q for q in candidates if q['id'] not in rejected]
                        memo.save('选题结果.json',{})
                        if len(candidates) < request.count:
                            break
                    if selected is None:
                        raise NeedAction('insufficient_questions', '完整题干、公式和官方解析不足要求题量，未生成试卷')
                    # 仅保存已移除签名地址、已替换为本地图片的题目。
                    atomic_json(checkpoint, selected)
                    atomic_json(root/'选题估时.json',{'题号':[q['id'] for q in selected],'预计分钟':self.store.get(identity).get('estimated_minutes')})
                stage = '官网组卷与下载'
                files=restore_official_paper(selected,analysis,request,output,progress) if self.official_exporter is None else None
                if files is not None:reuse('已下载的官网文档')
                else:
                    progress('仅补齐尚未完成的官网下载步骤')
                    files = (self.official_exporter or export_official_paper)(get_context(),selected,analysis,request,output,progress)
                self.store.update(identity, status='completed', stage='官网导出完成', message='已从学科网官网组卷并下载学生卷与含官方解析的教师版，未在本地重新排版；用时为模型估计', files=files,export_source='xkw_official')
            except NeedAction as error:
                self.store.update(identity, status=error.status, stage=stage, message=str(error), files={})
            except ImportError:
                self.store.update(identity, status='needs_dependencies', stage=stage, message='课程组件未安装完整，请安装 awe[course]', files={})
            except Exception as error:
                # 第三方异常可能包含身份签名链接，不能直接展示或写入公开日志。
                diagnostic={'阶段':stage,'异常类型':type(error).__name__,
                    '调用位置':[{'模块':Path(frame.filename).name,'行号':frame.lineno,'函数':frame.name}
                                for frame in traceback.extract_tb(error.__traceback__)]}
                try:atomic_json(self.store.directory(identity)/'错误摘要.json',diagnostic)
                except OSError:pass
                self.store.update(identity, status='failed', stage=stage, message=f'{stage}失败，未生成正式试卷。请检查网络、模型或题库服务后继续', files={})
            finally:
                try:resources.close()
                except Exception:pass
                if execution_lease is not None:execution_lease.close()
                if pipeline_lease is not None:pipeline_lease.close()
                with self.lock:
                    lease=self.leases.pop(identity,None)
                    if lease is not None:lease.close()


_manager = None
_lock = threading.Lock()


def manager():
    global _manager
    with _lock:
        if _manager is None:
            _manager = CourseJobs()
        return _manager
