"""目标驱动的可恢复组卷；与旧版流水线隔离保存中间结果。"""
from __future__ import annotations
import math
from pathlib import Path
from collections import Counter
from .course_core import NeedAction,atomic_json,request_dict
from .course_resume import StageMemo,fingerprint,seal_question,usable_question
from .course_precision import evidence_sources,validate_blueprint,validate_fit,check_assembly
from .course_search import plan_routes


def question_key(question):
    return fingerprint({k:v for k,v in question.items() if k not in ('retrieval_origins','selection_reason','teaching_fit')})


def run_precision(manager,identity,request,material,analysis,references,root,output,get_model,get_bank,get_context,set_stage,reuse):
    base_key=fingerprint({'version':1,'request':request_dict(request),'material':material,'analysis':analysis,'references':references})
    base=StageMemo(root/'precision',base_key);sources=evidence_sources(material)
    set_stage('制定组卷目标','正在整理已教知识、方法及对应视频证据')
    saved=base.read('目标清单.json',{})
    if saved:
        blueprint=validate_blueprint(saved['plan'],sources,request);reuse('组卷目标和教学证据')
    else:
        feedback=''
        for attempt in range(3):
            raw=get_model().blueprint({**analysis,'blueprint_feedback':feedback},sources,request,references)
            if raw.get('conflict'):raise NeedAction('requirements_unmet','教学目标与要求存在冲突：'+str(raw['conflict'])[:500])
            try:blueprint=validate_blueprint(raw,sources,request);break
            except ValueError as error:
                feedback=str(error)
                if attempt==2:raise NeedAction('selection_invalid','模型未能形成有视频依据的目标清单：'+feedback) from None
        saved={'plan':blueprint,'approved':not manager.store.get(identity).get('review_blueprint',False)}
        base.save('目标清单.json',saved)
    manager.store.update(identity,blueprint=blueprint,blueprint_key=fingerprint(blueprint),precision_base_key=base_key)
    if not saved.get('approved'):
        raise NeedAction('needs_blueprint','组卷目标已准备好，可调整各考点题量、题型和侧重，然后点击“按此目标开始找题”')
    memo=StageMemo(root/'precision'/'stages',fingerprint({'base':base_key,'blueprint':blueprint}))
    candidates=memo.read('候选原题.json',{})
    verified=memo.read('原题核验.json',{})
    reviews=memo.read('逐题适配.json',{})
    pages=memo.read('检索页进度.json',{})
    report=memo.read('检索说明.json',{})
    goals={x['id']:x for x in blueprint['objectives'] if x['target_count']}
    image_checks={}
    def local_usable(question):
        try:
            stamps=tuple((raw,Path(raw).stat().st_size,Path(raw).stat().st_mtime_ns) for raw in question.get('media',{}).values())
            key=(question_key(question),stamps)
            if key not in image_checks:image_checks[key]=usable_question(question)
            return image_checks[key]
        except (OSError,TypeError,AttributeError):return False

    def current_fits():
        available=valid_questions()
        result={}
        for key,record in reviews.items():
            if key not in available or record.get('input')!=question_key(available[key]) or not record.get('fit'):continue
            try:result[key]=validate_fit(record['fit'],available[key],blueprint)
            except ValueError:continue
        return result

    def valid_questions():
        return {key:x['question'] for key,x in verified.items() if not x.get('invalid') and key in candidates
            and x.get('input')==question_key(candidates[key]) and local_usable(x['question'])}

    def invalidate(identity):
        candidates.pop(identity,None);verified.pop(identity,None);reviews.pop(identity,None)
        for page in pages.values():
            if identity in page.get('ids',[]):page['complete']=False
        for name,value in [('候选原题.json',candidates),('原题核验.json',verified),('逐题适配.json',reviews),('检索页进度.json',pages)]:memo.save(name,value)

    finished=memo.read('成品.json',{})
    if finished:
        try:
            available=valid_questions();fits=current_fits()
            selected,estimate=check_assembly(finished['ids'],list(available.values()),fits,blueprint,request)
            audit=finished['audit']
            if audit.get('approved') is not True or audit.get('duplicate_ids')!=[] or audit.get('out_of_scope_ids')!=[]:raise ValueError('未通过整卷检查')
            reuse('逐题教学适配和整卷检查')
        except (ValueError,KeyError,TypeError):finished={}

    if not finished:
        catalog=base.read('官网目录.json',{})
        if not catalog:
            set_stage('读取官网知识点与章节目录','优先读取同学段学科的实际目录入口')
            catalog=get_bank(True).catalog(analysis);base.save('官网目录.json',catalog)
        else:reuse('官网知识点与章节目录')
        catalog_entries=catalog.get('entries',[])
        all_routes=plan_routes(blueprint,catalog_entries)
        matched={x['objective_id'] for x in all_routes if x['kind']!='关键词'}
        warnings=list(catalog.get('warnings',[]))
        for key,goal in goals.items():
            if key not in matched:warnings.append(f"{goal['title']}：官网目录未匹配，使用目标检索词及同义说法")
        report.update(directory_count=len(catalog_entries),warnings=list(dict.fromkeys(warnings)),
            routes=[{k:x[k] for k in ('objective_id','kind','name')} for x in all_routes])
        memo.save('检索说明.json',report);manager.store.update(identity,retrieval_report=report)
        feedback='';assembled=False
        for round_index in range(3):
            fits=current_fits();counts=Counter(x['objective_id'] for x in fits.values() if x['eligible'])
            targets=[key for key,goal in goals.items() if counts[key]<goal['target_count']]
            if not targets:targets=list(goals)
            routes=plan_routes(blueprint,catalog_entries,targets)
            route_counts=Counter(x['objective_id'] for x in routes)
            max_candidates=min(240,max(60,request.count*8))
            for route in routes:
                page_id=f"{route['id']}:{round_index+1}";state=pages.get(page_id,{})
                if state.get('complete') and all(key in candidates and local_usable(candidates[key]) for key in state.get('ids',[])):
                    reuse('已完成的逐页检索和候选原图');continue
                if len(candidates)>=max_candidates:break
                next_url=None
                if route['kind']!='关键词' and round_index:
                    previous=pages.get(f"{route['id']}:{round_index}",{})
                    next_url=previous.get('next_url')
                    if not next_url:
                        pages[page_id]={'complete':True,'ids':[],'next_url':None};memo.save('检索页进度.json',pages);continue
                set_stage('按教学目标检索原题',f"第{round_index+1}/3轮：{goals[route['objective_id']]['title']}，{route['kind']}入口：{route['name']}")
                online=get_bank(True)
                if hasattr(online,'open_subject') and getattr(online,'precision_prefix',None)!=analysis['prefix']:online.open_subject(analysis)
                incoming=online.search_page(route,request.difficulty,round_index+1,next_url)
                page_ids=[];quota=max(4,min(20,math.ceil(goals[route['objective_id']]['target_count']*5/route_counts[route['objective_id']])))
                for question in incoming['questions']:
                    if len(page_ids)>=quota or len(candidates)>=max_candidates:break
                    goal=goals[route['objective_id']]
                    if goal['question_types'] and question.get('type') not in goal['question_types']:continue
                    key=question['id']
                    if key in candidates and local_usable(candidates[key]):value=candidates[key]
                    else:
                        try:value=seal_question(get_bank(True).snapshot(question,root))
                        except ValueError:continue
                    origins=value.get('retrieval_origins',[])
                    origin={k:route[k] for k in ('objective_id','kind','name')}
                    if origin not in origins:origins=origins+[origin]
                    candidates[key]={**value,'retrieval_origins':origins};page_ids.append(key)
                    memo.save('候选原题.json',candidates)
                pages[page_id]={'complete':True,'ids':page_ids,'next_url':incoming.get('next_url')}
                memo.save('检索页进度.json',pages)

            set_stage('逐题核验题干和官方解析','只补识别及核验尚未完成的原题')
            pending=[]
            def assess_pending():
                if not pending:return
                group=list(pending);pending.clear()
                for attempt in range(2):
                    missing=[q for q in group if current_fits().get(q['id']) is None]
                    if not missing:return
                    set_stage('逐题核对已教知识与方法',f"正在核对{len(missing)}道原题的实际解法；已保存{len(current_fits())}道核验结论")
                    values=get_model().assess_questions(blueprint,missing,request,references)
                    expected={q['id']:q for q in missing}
                    if not isinstance(values,list) or len(values)!=len(expected) or any(not isinstance(x,dict) or not isinstance(x.get('id'),str) for x in values) or {x['id'] for x in values}!=set(expected) or len({x['id'] for x in values})!=len(values):
                        raise NeedAction('selection_invalid','模型逐题核验题号不完整或重复，未导出试卷；已有核验结果已保留')
                    errors=[]
                    for value in values:
                        q=expected[value['id']]
                        try:fit=validate_fit(value,q,blueprint)
                        except ValueError as error:errors.append(str(error));continue
                        reviews[q['id']]={'input':question_key(q),'fit':fit};memo.save('逐题适配.json',reviews)
                    if not errors:return
                    if attempt==1:raise NeedAction('selection_invalid','逐题核验未通过证据与方法校验：'+errors[0])

            for index,(key,question) in enumerate(list(candidates.items()),1):
                if not local_usable(question):invalidate(key);continue
                record=verified.get(key,{})
                if record.get('input')==question_key(question) and record.get('invalid'):continue
                if record.get('input')==question_key(question) and local_usable(record.get('question',{})):
                    q=record['question'];reuse('已核验的原题和官方解析')
                else:
                    set_stage('读取原题及官方解析',f'核验候选{index}/{len(candidates)}，读取实际解题方法')
                    try:
                        reader=get_bank()
                        described=reader.describe([question],root)
                        if not described:raise ValueError('题干识别未通过')
                        q=reader.describe_answer(reader.materialize(described[0],root))
                        q=seal_question(q)
                    except NeedAction as error:
                        if error.status=='needs_login':invalidate(key)
                        raise
                    except ValueError:
                        verified[key]={'input':question_key(question),'invalid':True};memo.save('原题核验.json',verified);continue
                    verified[key]={'input':question_key(question),'question':q};memo.save('原题核验.json',verified)
                review=reviews.get(key,{})
                if key in current_fits():reuse('逐题教学适配结论')
                else:pending.append(q)
                if len(pending)>=4:
                    assess_pending()
                    counts=Counter(x['objective_id'] for x in current_fits().values() if x['eligible'])
                    if all(counts[key]>=goal['target_count']*2 for key,goal in goals.items()):break
            assess_pending()
            available=valid_questions();fits=current_fits()
            counts=Counter(x['objective_id'] for x in fits.values() if x['eligible'])
            deficits={key:max(0,goal['target_count']-counts[key]) for key,goal in goals.items()}
            manager.store.update(identity,precision_progress={'round':round_index+1,'candidates':len(candidates),'reviewed':len(fits),
                'eligible':sum(counts.values()),'deficits':deficits})
            if any(deficits.values()):continue
            eligible=[available[key] for key,fit in fits.items() if fit['eligible'] and key in available]
            for attempt in range(3):
                set_stage('按目标组卷并检查整卷','核对考点配额、题型、重复程度、教学梯度及逐题用时合计')
                choice=get_model().assemble(blueprint,eligible,fits,request,feedback,references)
                satisfied=choice.get('requirements_satisfied');explanation=choice.get('requirements_feedback')
                if not isinstance(satisfied,bool) or not isinstance(explanation,str) or not explanation.strip():
                    feedback='必须返回requirements_satisfied布尔值及非空requirements_feedback，核对目标、补充要求和参考资料';continue
                if not satisfied:feedback=explanation[:1000];continue
                try:selected,estimate=check_assembly(choice.get('selected_ids'),eligible,fits,blueprint,request)
                except ValueError as error:feedback=str(error);continue
                audit=get_model().audit_paper(blueprint,selected,request,references)
                ids={q['id'] for q in selected}
                if not isinstance(audit,dict) or not isinstance(audit.get('approved'),bool) or not isinstance(audit.get('feedback'),str) or not audit['feedback'].strip():
                    feedback='整卷检查必须明确返回approved布尔值、feedback、duplicate_ids及out_of_scope_ids';continue
                bad=[]
                for field in ('duplicate_ids','out_of_scope_ids'):
                    value=audit.get(field)
                    if not isinstance(value,list) or any(not isinstance(key,str) or key not in ids for key in value):raise NeedAction('selection_invalid','整卷复核返回了无效题号，已阻止导出')
                    bad.extend(value)
                if not audit['approved'] or bad:
                    feedback=audit['feedback'][:1200]
                    for key in set(bad):
                        reviews[key]['fit']={'id':key,'eligible':False,'reason':'整卷复核排除：'+feedback[:500]}
                    memo.save('逐题适配.json',reviews)
                    if bad:break
                    continue
                finished={'ids':[q['id'] for q in selected],'estimate':estimate,'audit':audit,'feedback':explanation}
                memo.save('成品.json',finished);assembled=True;break
            if assembled:break
        if not assembled:
            memo.save('未满足说明.json',{'feedback':feedback,'deficits':deficits})
            raise NeedAction('insufficient_questions','已按教学目标检索3轮，仍无法同时满足已教方法、题量、题型、重复和时限要求；未导出试卷。'+feedback[:400])

    precision_report={'policy':blueprint['policy'],'selected_ids':[q['id'] for q in selected],'estimated_minutes':estimate,
        'question_checks':[{'id':q['id'],'type':q['type'],**q['teaching_fit']} for q in selected],
        'paper_audit':audit,'retrieval':report,'notice':'教学适配和用时为模型判断，需教师结合原题与视频证据审阅'}
    final_analysis={**analysis,'blueprint':blueprint,'precision_key':memo.key,'precision_report':precision_report}
    atomic_json(root/'已核验原题.json',selected)
    manager.store.update(identity,precision_report=precision_report,estimated_minutes=estimate,analysis=final_analysis,requirements_feedback=finished.get('feedback',''))
    from .course_official import restore_official_paper,export_official_paper
    set_stage('官网组卷与下载','教学核验已完成，只补齐尚未完成的官网文档')
    files=restore_official_paper(selected,final_analysis,request,output) if manager.official_exporter is None else None
    if files is not None:reuse('已下载的官网文档')
    else:files=(manager.official_exporter or export_official_paper)(get_context(),selected,final_analysis,request,output,lambda message:set_stage('官网组卷与下载',message))
    manager.store.update(identity,status='completed',stage='官网导出完成',message='已按教学目标核验原题及官方解析，并通过学科网官网导出；适配结论及用时请结合学生情况审阅',files=files,export_source='xkw_official')
