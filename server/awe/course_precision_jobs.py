"""目标驱动的可恢复组卷；与旧版流水线隔离保存中间结果。"""
from __future__ import annotations
import math
from pathlib import Path
from collections import Counter
from .course_core import NeedAction,atomic_json,request_dict
from .course_resume import StageMemo,fingerprint,seal_question,usable_question
from .course_precision import FIT_POLICY_VERSION,evidence_sources,validate_blueprint,validate_fit,check_assembly,blueprint_conflict,generated_blueprint
from .course_search import CATALOG_VERSION,SEARCH_VERSION,course_scopes,next_route_page,candidate_relevance
from .course_paper_audit import checked_paper_audit
from .course_retrieval import catalog_options,validate_mapping,mapping_routes,schedule_routes,route_yields,RETRIEVAL_VERSION,planning_feedback,official_mapping
from .course_guidance import OFFICIAL_GUIDANCE,GUIDANCE_VERSION


def question_key(question):
    return fingerprint({'representation':2,'question':{k:v for k,v in question.items() if k not in ('retrieval_origins','selection_reason','teaching_fit')}})


def fit_key(question):
    return fingerprint({'policy':FIT_POLICY_VERSION,'question':question_key(question)})


def retrieval_diagnostics(candidates,verified,fits,scopes):
    """读取失败和教学不适配分开计数；延后候选不视为已排除。"""
    ranks=Counter(candidate_relevance(q,scopes) for q in candidates.values())
    failed=sum(key not in fits and record.get('invalid') is True and
        record.get('input')==question_key(candidates[key]) for key,record in verified.items() if key in candidates)
    rejected=Counter(fit.get('rejection_kind','other') for fit in fits.values() if not fit['eligible'])
    return {'same_topic':ranks[2],'uncertain_topic':ranks[1],'deferred_topic':ranks[0],
        'source_read_failed':failed,'reading_insufficient':failed+rejected['unreadable'],
        'pending':max(0,len(candidates)-len(fits)-failed),'rejection_counts':dict(rejected)}


def run_precision(manager,identity,request,material,analysis,references,root,output,get_model,get_bank,get_context,set_stage,reuse):
    base_key=fingerprint({'version':1,'request':request_dict(request),'material':material,'analysis':analysis,'references':references})
    base=StageMemo(root/'precision',base_key)
    sources=evidence_sources(material,enhanced=manager.store.get(identity).get('material_context_version')==1)
    set_stage('制定组卷目标','正在整理已教知识、方法及对应视频证据')
    saved=base.read('目标清单.json',{})
    if saved:
        blueprint=validate_blueprint(saved['plan'],sources,request);reuse('组卷目标和教学证据')
    else:
        allocation=None
        draft=base.read('目标草稿.json',{})
        validation_errors=draft.get('validation_errors',[])
        if not isinstance(validation_errors,list):validation_errors=[]
        previous=draft.get('value');feedback=''
        if isinstance(previous,dict):
            try:
                conflict=blueprint_conflict(previous)
                if conflict:feedback='上一版报告了冲突，请核实原因并明确返回has_conflict布尔值：'+conflict
                else:
                    blueprint,allocation=generated_blueprint(previous,sources,request)
                    reuse('已保存的组卷方案草稿')
            except ValueError as error:feedback=str(error)
        else:previous=None
        for attempt in range(3):
            if previous is not None and not feedback:break
            set_stage('制定组卷目标','正在修正组卷方案的校验问题（第'+str(attempt+1)+'次）' if previous is not None else '正在根据课程分析制定组卷方案')
            context={**analysis,'blueprint_feedback':feedback}
            if previous is not None:context['blueprint_draft']=previous
            try:raw=get_model().blueprint(context,sources,request,references)
            except NeedAction as error:
                if error.status!='selection_invalid':raise
                feedback=str(error)
                if attempt==2:raise
                continue
            base.save('目标草稿.json',{'value':raw,'validation_error':'等待校验','validation_errors':validation_errors[-12:]})
            try:
                conflict=blueprint_conflict(raw)
                if conflict:raise NeedAction('requirements_unmet','教学目标与要求存在冲突：'+conflict[:500])
                blueprint,allocation=generated_blueprint(raw,sources,request)
                base.save('目标草稿.json',{'value':raw,'validation_error':'','validation_errors':validation_errors[-12:],'quota_allocation':allocation})
                break
            except ValueError as error:
                feedback=str(error);previous=raw
                validation_errors.append(feedback)
                base.save('目标草稿.json',{'value':raw,'validation_error':feedback,'validation_errors':validation_errors[-12:]})
                if attempt==2:raise NeedAction('selection_invalid','组卷方案校验未通过：'+feedback+'。课程分析和方案草稿已保存，重试时只修正方案，无需重新分析视频') from None
        saved={'plan':blueprint,'approved':not manager.store.get(identity).get('review_blueprint',False),'quota_allocation':allocation}
        base.save('目标清单.json',saved)
    if manager.store.get(identity).get('plan_review_pending'):
        saved['approved']=not manager.store.get(identity).get('review_blueprint',True);base.save('目标清单.json',saved)
        manager.store.update(identity,plan_review_pending=False)
    manager.store.update(identity,blueprint=blueprint,blueprint_key=fingerprint(blueprint),precision_base_key=base_key,
        blueprint_allocation=saved.get('quota_allocation'))
    if not saved.get('approved'):
        raise NeedAction('needs_blueprint','组卷方案已准备好，请核对各考点题量、题型和视频依据，再点击“确认方案，开始找题”')
    memo=StageMemo(root/'precision'/'stages',fingerprint({'base':base_key,'blueprint':blueprint}))
    accepted_allocation=manager.store.get(identity).get('accepted_primary_allocation')
    if accepted_allocation and set(accepted_allocation)=={g['id'] for g in blueprint['objectives']} and sum(accepted_allocation.values())==request.count:
        blueprint={**blueprint,'objectives':[{**g,'target_count':accepted_allocation[g['id']]} for g in blueprint['objectives']],
            'accepted_adjustments':{'requested_count':request.count,'actual_count':request.count,
                'notice':'用户已接受考点配比调整；复核剔除后保留原总题数补题，已教范围不变'}}
    candidates=memo.read('候选原题.json',{})
    snapshot_failures=memo.read('候选保存问题.json',{})
    verified=memo.read('原题核验.json',{})
    reviews=memo.read('逐题适配.json',{})
    review_drafts=memo.read('逐题核验草稿.json',{})
    pages=memo.read('检索页进度.json',{})
    from .course_search import recover_catalog_pagination,CATALOG_PAGINATION_VERSION
    pages_before_pagination=memo.read('检索页进度.json',{})
    pagination_recovered=recover_catalog_pagination(pages)
    if pagination_recovered:
        if not memo.read('旧分页恢复前记录.json',{}):memo.save('旧分页恢复前记录.json',pages_before_pagination)
        memo.save('检索页进度.json',pages)
    visited_pages=memo.read('访问页缓存.json',{})
    report=memo.read('检索说明.json',{})
    retrieval_scopes=course_scopes(analysis,base.read('官网目录.json',{}).get('entries',[]))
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
            if key not in available or record.get('input')!=fit_key(available[key]) or not record.get('fit'):continue
            try:result[key]=validate_fit(record['fit'],available[key],blueprint)
            except ValueError:continue
        return result

    def valid_questions():
        return {key:x['question'] for key,x in verified.items() if not x.get('invalid') and key in candidates
            and x.get('input')==question_key(candidates[key]) and local_usable(x['question'])}

    def invalidate(identity):
        candidates.pop(identity,None);verified.pop(identity,None);reviews.pop(identity,None);review_drafts.pop(identity,None)
        for page in pages.values():
            if identity in page.get('ids',[]):page['complete']=False
        for name,value in [('候选原题.json',candidates),('原题核验.json',verified),('逐题适配.json',reviews),('逐题核验草稿.json',review_drafts),('检索页进度.json',pages)]:memo.save(name,value)

    def invalidate_blocked_source(key,error):
        digest=getattr(error,'source_sha256',None)
        affected=[]
        for qid,question in list(candidates.items()):
            if qid==key or digest and digest in question.get('media_sha256',{}).values():
                affected.append(qid)
        for qid in affected:
            candidates.pop(qid,None);verified.pop(qid,None);reviews.pop(qid,None);review_drafts.pop(qid,None)
            snapshot_failures[qid]={'stage':'官网原图读取','reason':'官网返回访问频繁提示图片，待官网恢复后重新取得原题','retryable':True}
        for page in pages.values():
            if set(page.get('ids',[]))&set(affected):page.update(complete=False,unread=True,route_exhausted=False)
        # A shared physical-page cache must not keep a stale "all read" checkpoint.
        for page in visited_pages.values():
            if set(page.get('ids',[]))&set(affected):page['unread']=True
        for name,value in [('候选原题.json',candidates),('原题核验.json',verified),('逐题适配.json',reviews),
            ('逐题核验草稿.json',review_drafts),('检索页进度.json',pages),('访问页缓存.json',visited_pages),('候选保存问题.json',snapshot_failures)]:memo.save(name,value)
        manager.store.update(identity,source_read_issue={'kind':'site_rate_limit','affected_candidates':len(affected),
            'message':'官网返回访问频繁提示图片，尚未取得有效原题；已保留重新取图断点'})

    generation=manager.store.get(identity).get('existing_generation')
    if generation:
        from .course_existing import existing_plan
        from .course_core import CourseRequest
        plan=existing_plan(manager.store.get(identity),root)
        if plan['revision']!=generation.get('revision') or plan['ids']!=generation.get('ids') or not plan['count']:
            raise NeedAction('selection_invalid','已确认的现有题目发生变化，已停止生成。请返回调整要求或重新确认现有题目')
        memo=StageMemo(root/'precision'/'existing',fingerprint({'source':memo.key,'generation':plan['revision']}))
        excluded=memo.read('整卷排除.json',{})
        plan=existing_plan(manager.store.get(identity),root,excluded)
        if not plan['count']:raise NeedAction('requirements_unmet','整卷复核后没有可用题目，已停止找题。请调整要求或继续找题')
        request=CourseRequest.from_dict(plan['request']);blueprint=plan['blueprint']
        retain_full_count=plan['count']==plan['requested_count']
        if retain_full_count:
            manager.store.update(identity,accepted_primary_allocation={g['id']:g['target_count'] for g in blueprint['objectives']})
        reuse('已核验的现有题目和用户确认的考点调整')
    finished=memo.read('成品.json',{})
    if finished:
        try:
            if generation and finished['ids']!=plan['ids']:raise ValueError('现有题目已变化')
            available=valid_questions();fits=current_fits()
            selected,estimate=check_assembly(finished['ids'],list(available.values()),fits,blueprint,request)
            audit=finished['audit']
            if audit.get('approved') is not True or audit.get('duplicate_ids')!=[] or audit.get('out_of_scope_ids')!=[] or audit.get('incomplete_ids',[])!=[]:raise ValueError('未通过整卷检查')
            reuse('逐题教学适配和整卷检查')
        except (ValueError,KeyError,TypeError):finished={}

    if not finished and generation:
        for attempt in range(3):
            available=valid_questions();fits=current_fits()
            selected,estimate=check_assembly(plan['ids'],list(available.values()),fits,blueprint,request)
            set_stage('检查现有题目组成的试卷','已停止检索，正在复核范围、重复题目及考点调整；不合适的题会剔除后使用剩余题目')
            audit=checked_paper_audit(get_model,blueprint,selected,request,references,memo,set_stage)
            bad=set(audit['duplicate_ids']+audit['out_of_scope_ids']+audit.get('incomplete_ids',[]))
            if bad:
                for key in sorted(bad):excluded[key]=audit['feedback'][:800]
                memo.save('整卷排除.json',excluded)
                plan=existing_plan(manager.store.get(identity),root,excluded)
                if retain_full_count and plan['count']<generation['requested_count']:
                    for key in bad:
                        if key not in verified:continue
                        q=verified[key]['question']
                        reviews[key]={'input':fit_key(q),'fit':{'id':key,'eligible':False,
                            'reason':'整卷复核排除：'+audit['feedback'][:500],
                            'rejection_kind':'requirements' if key in audit['duplicate_ids'] else 'outside_scope'}}
                    source_memo=StageMemo(root/'precision'/'stages',generation['source_key'])
                    source_memo.save('逐题适配.json',reviews)
                    source_memo.save('整卷排除.json',excluded)
                    counts=Counter(row['fit']['objective_id'] for row in reviews.values() if row.get('fit',{}).get('eligible'))
                    targets=manager.store.get(identity)['accepted_primary_allocation']
                    previous=manager.store.get(identity).get('precision_progress') or {}
                    manager.store.update(identity,existing_generation=None,generated_count=None,
                        generation_notice='整卷复核剔除'+str(len(bad))+'道题，保留'+str(generation['requested_count'])+'题要求继续补齐。',
                        precision_progress={**previous,'eligible':sum(counts.values()),
                            'deficits':{key:max(0,count-counts[key]) for key,count in targets.items() if count>0}},
                        search_rounds_completed=(previous.get('round') or 1))
                    raise NeedAction('needs_search_decision','整卷复核排除'+str(len(bad))+'道重复或证据不足题，剩'+str(plan['count'])+'道；已保留原'+str(generation['requested_count'])+'题要求和用户接受的考点配比，可继续补题，未减题量导出。')
                if not plan['count']:raise NeedAction('requirements_unmet','整卷复核后没有可用题目，已停止找题。请调整要求或继续找题')
                request=CourseRequest.from_dict(plan['request']);blueprint=plan['blueprint']
                manager.store.update(identity,generated_count=plan['count'],generation_notice=plan['notice']+'整卷复核已剔除'+str(len(excluded))+'道不合适题目。')
                continue
            if not audit['approved']:
                raise NeedAction('requirements_unmet','现有题目整卷检查尚未通过：'+audit['feedback'][:800]+'。已停止找题，可重试检查或调整要求')
            finished={'ids':plan['ids'],'estimate':estimate,'audit':audit,'feedback':plan['notice']}
            memo.save('成品.json',finished);break
        if not finished:raise NeedAction('selection_invalid','已剔除整卷复核中不合适的题目，进度已保存，可重试检查剩余题目；不会重新找题')

    feedback='';last_failure='selection_invalid'

    def record_progress(round_number,fits=None):
        fits=current_fits() if fits is None else fits
        counts=Counter(x['objective_id'] for x in fits.values() if x['eligible'])
        progress={'round':round_number,'policy_version':FIT_POLICY_VERSION,'candidates':len(candidates),'reviewed':len(fits),
            'eligible':sum(counts.values()),'deficits':{key:max(0,goal['target_count']-counts[key]) for key,goal in goals.items()},
            'diagnostics':retrieval_diagnostics(candidates,verified,fits,retrieval_scopes)}
        manager.store.update(identity,precision_progress=progress)
        return progress

    def assess_candidates(round_number,limit=None,allow_deferred=False):
        set_stage('逐题核验题干和官方解析','只补识别及核验尚未完成的原题')
        pending=[]
        def assess_pending():
            if not pending:return
            group=list(pending);pending.clear()
            for q in group:
                # A malformed existing verdict must be reassessed, not hidden
                # by restoring a different draft over it.
                if q['id'] in reviews and reviews[q['id']].get('input')==fit_key(q):continue
                previous=review_drafts.get(q['id'],{})
                if previous.get('input')!=fit_key(q) or not isinstance(previous.get('value'),dict):continue
                try:fit=validate_fit(previous['value'],q,blueprint)
                except ValueError:continue
                reviews[q['id']]={'input':fit_key(q),'fit':fit}
                memo.save('逐题适配.json',reviews);reuse('已保存的逐题核验草稿')
            missing=[q for q in group if current_fits().get(q['id']) is None]
            if not missing:return
            correction={q['id']:review_drafts[q['id']] for q in missing
                if q['id'] in review_drafts and review_drafts[q['id']].get('input')==fit_key(q)}
            set_stage('逐题核对已教知识与方法',f"正在调度{len(missing)}道原题核验；已保存{len(current_fits())}道核验结论")
            workers.submit(blueprint,missing,request,references,correction)

        def commit_review(group,result):
            # Only this coordinator thread owns task files and accepted fits.
            for q in group:
                key=q['id']
                if key not in candidates or key not in valid_questions():continue
                if question_key(valid_questions()[key])!=question_key(q):continue
                if key in result.drafts:review_drafts[key]={'input':fit_key(q),**result.drafts[key]}
                if key in result.fits:
                    fit=validate_fit(result.fits[key],q,blueprint)
                    reviews[key]={'input':fit_key(q),'fit':fit}
            memo.save('逐题核验草稿.json',review_drafts);memo.save('逐题适配.json',reviews)
            record_progress(round_number)

        def observe_workers(value):
            previous=manager.store.get(identity).get('review_execution') or {}
            cumulative={name:prior_totals.get(name,0)+amount for name,amount in value.items()
                if name in ('model_calls','worker_seconds','elapsed_seconds','queue_wait_seconds','http_requests',
                    'http_retries','rate_limits','timeouts','request_wait_seconds','api_seconds','prompt_tokens',
                    'completion_tokens','total_tokens','prompt_cache_hit_tokens','prompt_cache_miss_tokens','usage_responses')}
            manager.store.update(identity,review_execution={**value,'total_model_calls':previous.get('previous_model_calls',0)+value['model_calls'],
                'previous_model_calls':previous.get('previous_model_calls',0),'cumulative':cumulative})

        model=get_model()
        previous=manager.store.get(identity).get('review_execution') or {}
        prior_totals=previous.get('cumulative') or {'model_calls':previous.get('total_model_calls',0)}
        manager.store.update(identity,review_execution={**previous,'previous_model_calls':previous.get('total_model_calls',0)})
        from .course_review_workers import ReviewWorkers
        concurrency=model.review_concurrency() if callable(getattr(type(model),'review_concurrency',None)) else getattr(type(model),'review_workers',1)
        with ReviewWorkers(model,commit_review,lambda:manager.check_stop(identity),workers=concurrency,observe=observe_workers) as workers:

            counts=Counter(fit['objective_id'] for fit in current_fits().values() if fit['eligible'])
            deficits={key:max(0,goal['target_count']-counts[key]) for key,goal in goals.items()}
            def review_priority(item):
                q=item[1]
                need=max((deficits.get(origin.get('objective_id'),0) for origin in q.get('retrieval_origins',[])),default=0)
                return -candidate_relevance(q,retrieval_scopes),-need
            ordered=sorted(candidates.items(),key=review_priority)
            processed=0
            for index,(key,question) in enumerate(ordered,1):
                if limit is not None and processed>=limit:break
                if not allow_deferred and candidate_relevance(question,retrieval_scopes)==0:continue
                workers.collect(False)
                if key in current_fits():continue
                if not local_usable(question):invalidate(key);continue
                record=verified.get(key,{})
                from .course_bank import ANSWER_READER_VERSION
                if record.get('input')==question_key(question) and record.get('invalid') and record.get('reading_version')==ANSWER_READER_VERSION:continue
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
                        if getattr(error,'source_blocked',False):
                            invalidate_blocked_source(key,error);record_progress(round_number)
                        elif error.status in ('needs_login','needs_manual_verification'):invalidate(key)
                        raise
                    except ValueError as error:
                        verified[key]={'input':question_key(question),'invalid':True,'reading_version':ANSWER_READER_VERSION,
                            'reason':str(error)[:200]};memo.save('原题核验.json',verified);processed+=1;continue
                    verified[key]={'input':question_key(question),'question':q};memo.save('原题核验.json',verified)
                review=reviews.get(key,{})
                if key in current_fits():reuse('逐题教学适配结论')
                else:pending.append(q)
                processed+=1
                batch_size=2 if len(pending)>=2 and getattr(type(get_model()),'review_batch_size',4)==2 else 4
                if len(pending)>=batch_size:
                    assess_pending()
                    counts=Counter(x['objective_id'] for x in current_fits().values() if x['eligible'])
                    if all(counts[key]>=goal['target_count']*2 for key,goal in goals.items()):break
            assess_pending()
            workers.finish()
            return processed

    def assemble_available(round_number):
        nonlocal selected,estimate,audit,finished,feedback,last_failure
        available=valid_questions();fits=current_fits()
        counts=Counter(x['objective_id'] for x in fits.values() if x['eligible'])
        deficits={key:max(0,goal['target_count']-counts[key]) for key,goal in goals.items()}
        record_progress(round_number,fits)
        if any(deficits.values()):
            from .course_execution import full_coverage_offer
            plan=full_coverage_offer(manager.store.get(identity),root)
            if plan:
                manager.store.update(identity,existing_generation=plan,generation_notice=plan['notice'])
                raise NeedAction('generation_authorized','已覆盖全部启用考点，按允许的配比调整自动组卷；总题量不变')
            return False
        eligible=[available[key] for key,fit in fits.items() if fit['eligible'] and key in available]
        for attempt in range(3):
            fits=current_fits()
            eligible=[available[key] for key,fit in fits.items() if fit['eligible'] and key in available]
            counts=Counter(fit['objective_id'] for fit in fits.values() if fit['eligible'])
            if any(counts[key]<goal['target_count'] for key,goal in goals.items()):return False
            set_stage('按目标组卷并检查整卷','核对考点配额、题型、重复程度、教学梯度及逐题用时合计')
            choice=get_model().assemble(blueprint,eligible,fits,request,feedback,references)
            satisfied=choice.get('requirements_satisfied');explanation=choice.get('requirements_feedback')
            if not isinstance(satisfied,bool) or not isinstance(explanation,str) or not explanation.strip():
                feedback='必须返回requirements_satisfied布尔值及非空requirements_feedback，核对目标、补充要求和参考资料';continue
            if not satisfied:feedback=explanation[:1000];last_failure='requirements_unmet';continue
            try:selected,estimate=check_assembly(choice.get('selected_ids'),eligible,fits,blueprint,request)
            except ValueError as error:
                feedback=str(error);last_failure='time_exceeded' if request.time_limit and '超过' in feedback else 'selection_invalid';continue
            audit=checked_paper_audit(get_model,blueprint,selected,request,references,memo,set_stage)
            bad=audit['duplicate_ids']+audit['out_of_scope_ids']+audit['incomplete_ids']
            if not audit['approved'] or bad:
                feedback=audit['feedback'][:1200]
                for key in set(bad):
                    reviews[key]['fit']={'id':key,'eligible':False,'reason':'整卷复核排除：'+feedback[:500]}
                memo.save('逐题适配.json',reviews)
                if bad:
                    # Try existing spare questions before another online round.
                    record_progress(round_number)
                    continue
                continue
            finished={'ids':[q['id'] for q in selected],'estimate':estimate,'audit':audit,'feedback':explanation}
            memo.save('成品.json',finished);return True
        return False

    if not finished and not generation and candidates:
        set_stage('优先核验本地候选','先核验已保存的原题和官方解析；此步骤不访问题库，不等待官网验证')
        local_round=max(1,manager.store.get(identity).get('search_rounds_completed',0)+1)
        while assess_candidates(local_round,limit=8):
            if assemble_available(local_round):break

    if not finished:
        set_stage('映射官方分类节点','读取官方帮助和真实知识点、解题方法目录；不生成搜索关键词')
        bank=get_bank(True)
        reader=getattr(bank,'guidance',None)
        guidance=reader() if callable(reader) else {'version':GUIDANCE_VERSION,'documents':[],'source':'bundled_verified_summary'}
        base.save('官方帮助正文.json',guidance)
        catalog=base.read('官网目录.json',{})
        if not catalog or catalog.get('version')!=CATALOG_VERSION:
            catalog={**bank.catalog(analysis),'version':CATALOG_VERSION};base.save('官网目录.json',catalog)
        else:reuse('官网知识点与解题方法目录快照')
        catalog_entries=catalog.get('entries',[])
        from .course_guidance import build_knowledge_pack,knowledge_pack_markdown
        knowledge_pack=build_knowledge_pack(guidance,catalog,analysis)
        base.save('官方选题资料包.json',knowledge_pack)
        (base.root/'官方选题资料包.md').write_text(knowledge_pack_markdown(knowledge_pack),'utf-8')
        retrieval_scopes=course_scopes(analysis,catalog_entries)
        active_plan={**blueprint,'objectives':[g for g in blueprint['objectives'] if g['target_count']>0]}
        mapping_analysis={**analysis,'official_knowledge':knowledge_pack['model_context']}
        mapping,options,nodes=official_mapping(get_model(),active_plan,mapping_analysis,catalog_entries,
            planning_feedback(candidates,current_fits()),base)
        gaps=[{'objective_id':key,'title':goals[key]['title'],'reason':row['reason']} for key,row in mapping.items() if not row['matched']]
        semantic_routes=mapping_routes(mapping,options,active_plan)
        for route in semantic_routes:
            from .course_search import catalog_identity
            route_identity=catalog_identity(route.get('url',''))
            if route['kind'] not in ('知识点','解题方法') or not route_identity or route_identity[0]!=analysis['prefix']:
                raise NeedAction('selection_invalid','官方分类入口校验未通过，未改用关键词')
        report.update(strategy_version=SEARCH_VERSION,mapping_version=RETRIEVAL_VERSION,scopes=retrieval_scopes,
            directory_count=len(nodes),mapping_options_count=len(options),catalog_warnings=catalog.get('warnings',[]),
            routes=[{k:route[k] for k in ('objective_id','kind','name','url','path','official_id','official_url','mapping_reason','node_id','query_basis') if k in route} for route in semantic_routes],
            mapping_mode='official_nodes_only',mapping_gaps=gaps,official_guidance=OFFICIAL_GUIDANCE,guidance_version=GUIDANCE_VERSION,
            guidance_documents=[{k:doc.get(k) for k in ('title','url','sha256')} for doc in guidance.get('documents',[])],
            retrieval_policy='保持教学内容，语义映射真实官方分类编号和入口；无匹配明确报告，不生成关键词补搜')
        memo.save('检索说明.json',report);manager.store.update(identity,retrieval_report=report)
        if gaps:raise NeedAction('needs_catalog_mapping','以下教学目标尚未匹配合适的官方分类：'+'；'.join(row['title']+'：'+row['reason'] for row in gaps)+'。课程范围保持不变，未改用关键词搜索。')
        assembled=False
        job=manager.store.get(identity)
        guided=bool(job.get('workflow_version'))
        previous_round=(job.get('precision_progress') or {}).get('round') or 1
        allowed_rounds=job.get('search_round_limit',previous_round) if guided else 3
        start_round=job.get('search_rounds_completed',0) if guided else 0
        if guided and start_round>=max(1,allowed_rounds):
            from .course_workflow import search_summary
            set_stage('等待选择是否继续找题','本轮找题已结束，进度已保存')
            raise NeedAction('needs_search_decision',search_summary(job))
        for round_index in range(start_round,max(1,allowed_rounds)):
            baseline=manager.store.get(identity).get('search_round_baseline')
            if not baseline or baseline.get('round')!=round_index+1:
                baseline={'round':round_index+1,'candidates':len(candidates),'eligible':sum(1 for fit in current_fits().values() if fit['eligible'])}
                manager.store.update(identity,search_round_baseline=baseline)
            def record_round():
                result={'round':round_index+1,'new_candidates':max(0,len(candidates)-baseline['candidates']),
                        'strategy_version':SEARCH_VERSION,
                        'new_eligible':max(0,sum(1 for fit in current_fits().values() if fit['eligible'])-baseline['eligible'])}
                history=[item for item in manager.store.get(identity).get('round_history',[]) if item['round']!=round_index+1]
                manager.store.update(identity,last_round_result=result,round_history=history+[result])
            fits=current_fits();counts=Counter(x['objective_id'] for x in fits.values() if x['eligible'])
            targets=[key for key,goal in goals.items() if counts[key]<goal['target_count']]
            if not targets:targets=list(goals)
            routes=[route for route in semantic_routes if route['objective_id'] in targets]
            routes=schedule_routes(routes,candidates,fits,goals)
            report['route_yields']=route_yields(routes,candidates,fits)
            memo.save('检索说明.json',report);manager.store.update(identity,retrieval_report=report)
            route_counts=Counter(x['objective_id'] for x in routes)
            # Leave room for later deficit-specific rounds; a full first pool
            # must not silently turn all subsequent rounds into no-ops.
            max_candidates=min(240,max(60,request.count*8)*(round_index+1))
            pending_routes=list(routes)
            for unused in range(len(routes)):
                # Every completed batch can change both the deficits and the useful entrance.
                route=schedule_routes(pending_routes,candidates,current_fits(),goals)[0]
                pending_routes.remove(route)
                current_counts=Counter(fit['objective_id'] for fit in current_fits().values() if fit['eligible'])
                if current_counts[route['objective_id']]>=goals[route['objective_id']]['target_count']*2:
                    continue
                page_id=f"{route['id']}:{round_index+1}";state=pages.get(page_id,{})
                goal=goals[route['objective_id']]
                initial_quota=max(4,min(20,math.ceil(goal['target_count']*5/route_counts[route['objective_id']])))
                quota=min(20,initial_quota*(round_index+1))
                enough=state.get('exhausted') or state.get('quota',len(state.get('ids',[])))>=quota
                if state.get('strategy_version')==SEARCH_VERSION and state.get('complete') and enough and all(key in candidates and local_usable(candidates[key]) for key in state.get('ids',[])):
                    reuse('已完成的逐页检索和候选原图');continue
                if len(candidates)>=max_candidates:break
                page_number,next_url,exhausted=next_route_page(pages,route,round_index)
                if exhausted:
                    pages[page_id]={'complete':True,'ids':[],'next_url':None,'page_number':page_number,'exhausted':True,'route_exhausted':True};memo.save('检索页进度.json',pages);continue
                round_label=f'第{round_index+1}轮' if guided else f'第{round_index+1}/3轮'
                set_stage('按教学目标检索原题',f"{round_label}：{goals[route['objective_id']]['title']}，{route['kind']}入口：{route['name']}")
                request_url=next_url or route['url']
                visit_key=fingerprint({'prefix':analysis['prefix'],'url':request_url.rstrip('/'),'difficulty':request.difficulty,
                    'page':page_number,'types':sorted(goal['question_types']),'strategy_version':SEARCH_VERSION,
                    'include_unscoped':round_index>=2})
                cached=visited_pages.get(visit_key,{})
                valid_cache=bool(cached and (cached.get('round')==round_index+1 or not cached.get('unread')) and
                    cached.get('pagination_version')==CATALOG_PAGINATION_VERSION and
                    cached.get('selection_limit',0)>=quota and
                    all(key in candidates and local_usable(candidates[key]) for key in cached.get('ids',[])))
                online=None;bounded=False
                if valid_cache:
                    reuse('同一题库页面与已保存候选，不重复访问官网')
                    incoming={**cached,'questions':[candidates[key] for key in cached['ids']]};bounded=True
                else:
                    online=get_bank(True)
                    bounded=getattr(online,'supports_bounded_search',False) is True
                    if bounded:
                        online.include_unscoped=round_index>=2
                        online.known_questions={key:q for key,q in candidates.items() if q.get('source_format_version')==2 and local_usable(q)}
                        online.skip_question_ids=set(cached.get('seen_ids',cached.get('ids',[]))) & online.known_questions.keys() if cached and cached.get('round',0)<round_index+1 and cached.get('unread') else set()
                        online.new_question_limit=max_candidates-len(candidates);online.question_limit=quota
                    if hasattr(online,'question_types'):online.question_types=list(goal['question_types'])
                    if hasattr(online,'open_subject') and getattr(online,'precision_prefix',None)!=analysis['prefix']:online.open_subject(analysis)
                    incoming=online.search_page(route,request.difficulty,page_number,next_url)
                    # A repaired page may contain only already-reviewed IDs.
                    # Follow the observed next link once in this same round.
                    if (route['id'] in pagination_recovered and page_number==1 and not incoming.get('unread') and incoming.get('next_url')
                        and all(q['id'] in candidates for q in incoming['questions'])):
                        next_url=incoming['next_url'];page_number+=1;request_url=next_url
                        visit_key=fingerprint({'prefix':analysis['prefix'],'url':request_url.rstrip('/'),'difficulty':request.difficulty,
                            'page':page_number,'types':sorted(goal['question_types']),'strategy_version':SEARCH_VERSION,
                            'include_unscoped':round_index>=2})
                        incoming=online.search_page(route,request.difficulty,page_number,next_url)
                page_ids=[]
                matching=[q for q in incoming['questions'] if not goal['question_types'] or q.get('type') in goal['question_types']]
                for question in matching:
                    if len(page_ids)>=quota or len(candidates)>=max_candidates:break
                    key=question['id']
                    if key in candidates and candidates[key].get('source_format_version')==2 and local_usable(candidates[key]):value=candidates[key]
                    else:
                        try:value=seal_question({**get_bank(True).snapshot(question,root),'source_format_version':2})
                        except ValueError as error:
                            # 这些异常由本地原图和内容校验产生，不保存请求地址或原始响应。
                            snapshot_failures[key]={'stage':'保存候选','reason':str(error)[:200]}
                            memo.save('候选保存问题.json',snapshot_failures)
                            continue
                    origins=value.get('retrieval_origins',[])
                    origin={k:route[k] for k in ('objective_id','kind','name','scopes') if k in route}
                    if origin not in origins:origins=origins+[origin]
                    candidates[key]={**value,'retrieval_origins':origins};page_ids.append(key)
                    memo.save('候选原题.json',candidates)
                pages[page_id]={'complete':True,'strategy_version':SEARCH_VERSION,'ids':page_ids,'next_url':incoming.get('next_url'),
                    'page_number':page_number,'quota':len(page_ids),'exhausted':not incoming.get('unread') and len(page_ids)>=len(matching),
                    'unread':bool(incoming.get('unread')),'page_url':incoming.get('page_url') or request_url,
                    'route_exhausted':bool(incoming.get('route_exhausted')),
                    'pagination_version':incoming.get('pagination_version',CATALOG_PAGINATION_VERSION),
                    'pagination_known':incoming.get('pagination_known'),
                    'request_url':request_url}
                memo.save('检索页进度.json',pages)
                if bounded:
                    visited_pages[visit_key]={'ids':page_ids,'next_url':incoming.get('next_url'),'unread':bool(incoming.get('unread')),
                        'page_url':incoming.get('page_url') or request_url,'round':round_index+1,'selection_limit':quota}
                    visited_pages[visit_key]['route_exhausted']=bool(incoming.get('route_exhausted'))
                    visited_pages[visit_key]['pagination_version']=incoming.get('pagination_version',CATALOG_PAGINATION_VERSION)
                    visited_pages[visit_key]['seen_ids']=list(dict.fromkeys(cached.get('seen_ids',cached.get('ids',[]))+page_ids))
                    memo.save('访问页缓存.json',visited_pages)
                deferred=(incoming.get('selection') or {}).get('topic_deferred_ids',[])
                if deferred:
                    report.setdefault('topic_deferred',{})[route['id']]={'count':len(deferred),'ids':deferred,'name':route['name']}
                    memo.save('检索说明.json',report);manager.store.update(identity,retrieval_report=report)
                cleanup=getattr(online,'release_search_details',None)
                if callable(cleanup):cleanup()
                known_fits=current_fits()
                unreviewed=sum(key not in known_fits and not verified.get(key,{}).get('invalid') and candidate_relevance(q,retrieval_scopes)>0 for key,q in candidates.items())
                known_counts=Counter(fit['objective_id'] for fit in known_fits.values() if fit['eligible'])
                missing_total=sum(max(0,goal['target_count']-known_counts[key]) for key,goal in goals.items())
                if unreviewed>=min(8,max(1,missing_total)):
                    assess_candidates(round_index+1,limit=8,allow_deferred=round_index>=2)
                    if assemble_available(round_index+1):assembled=True;break

            if not assembled:assess_candidates(round_index+1,allow_deferred=round_index>=2)
            record_round()
            if not assembled:assembled=assemble_available(round_index+1)
            if assembled:break
        if not assembled:
            fits=current_fits();counts=Counter(x['objective_id'] for x in fits.values() if x['eligible'])
            deficits={key:max(0,goal['target_count']-counts[key]) for key,goal in goals.items()}
            record_progress(round_index+1,fits)
            remaining=[route for route in semantic_routes if deficits.get(route['objective_id'],0)>0
                and not next_route_page(pages,route,round_index+1)[2]]
            manager.store.update(identity,search_availability={'has_more':bool(remaining),'remaining_routes':len(remaining),
                'reason':'' if remaining else '当前已映射分类入口没有可继续读取的分页，继续空转不会增加题目。请查看缺口并调整范围或要求。',
                'pagination_version':CATALOG_PAGINATION_VERSION})
            memo.save('未满足说明.json',{'feedback':feedback,'deficits':deficits})
            if any(deficits.values()):
                if guided:
                    from .course_workflow import search_summary
                    set_stage('等待选择是否继续找题','本轮找题已结束，正在保存进度')
                    manager.store.update(identity,search_rounds_completed=round_index+1)
                    message=search_summary(manager.store.get(identity))
                    raise NeedAction('needs_search_decision',message)
                missing='；'.join(goals[key]['title']+'还缺'+str(number)+'题' for key,number in deficits.items() if number)
                raise NeedAction('insufficient_questions','已检索3轮，适配原题仍不足：'+missing+'。可返回调整范围、题量或题型；已有课程分析会保留。'+feedback[:300])
            raise NeedAction(last_failure,'已有适配候选，但暂未组合出满足要求的试卷。可重试当前步骤，或返回调整要求；未导出试卷。'+feedback[:400])

    precision_report={'policy':blueprint['policy'],'selected_ids':[q['id'] for q in selected],'estimated_minutes':estimate,
        'question_checks':[{'id':q['id'],'type':q['type'],**q['teaching_fit']} for q in selected],
        'paper_audit':audit,'retrieval':report,'diagnostics':retrieval_diagnostics(candidates,verified,current_fits(),retrieval_scopes),
        'notice':'教学适配和用时为模型判断，需教师结合原题与视频证据审阅'}
    if generation:
        if excluded:plan['notice']+='整卷复核剔除'+str(len(excluded))+'道不合适题目，具体题号和原因见教学匹配说明。'
        precision_report['existing_generation']={key:plan[key] for key in ('requested_count','count','coverage_changes','notice')}
        precision_report['existing_generation']['excluded_questions']=excluded
    final_analysis={**analysis,'blueprint':blueprint,'precision_key':memo.key,'precision_report':precision_report}
    atomic_json(root/'已核验原题.json',selected)
    manager.store.update(identity,precision_report=precision_report,estimated_minutes=estimate,analysis=final_analysis,
        generated_count=len(selected),generation_notice=plan['notice'] if generation else None,requirements_feedback=finished.get('feedback',''))
    from .course_official import restore_official_paper,export_official_paper
    set_stage('官网组卷与下载','教学核验已完成，只补齐尚未完成的官网文档')
    files=restore_official_paper(selected,final_analysis,request,output) if manager.official_exporter is None else None
    if files is not None:reuse('已下载的官网文档')
    else:files=(manager.official_exporter or export_official_paper)(get_context(),selected,final_analysis,request,output,lambda message:set_stage('官网组卷与下载',message))
    message='已按教学目标核验原题及官方解析，并通过学科网官网导出；适配结论及用时请结合学生情况审阅'
    if generation:message='已使用现有合适题目通过学科网官网组卷并导出。'+plan['notice']
    manager.store.update(identity,status='completed',stage='官网导出完成',message=message,files=files,export_source='xkw_official',stop_requested=False)
