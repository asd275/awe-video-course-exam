"""并发行为用同步事件验证；不依赖真实API或时间竞速。"""
import contextlib,copy,io,json,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import Mock,patch
from awe.course_core import CourseRequest,NeedAction
from awe.course_review_workers import ReviewWorkers,review_batch
from test_course_jobs import REQUEST,QUESTION,offline_exporter
from test_course_precision import BLUEPRINT,FIT,MATERIAL
from test_course_precision_jobs import PrecisionModel,PrecisionBank


def question(identity):
    return {**QUESTION,'id':str(identity),'url':f'https://zujuan.xkw.com/13q{identity}.html',
        'body_html':f'<p>独立情境{identity}</p>','answer_text':'官方解析：动量定理列式'}


class WorkerTests(unittest.TestCase):
    def test_three_and_four_workers_overlap_and_keep_a_bounded_queue(self):
        for count in (3,4):
            with self.subTest(workers=count):
                barrier=threading.Barrier(count);committed=[]
                class Model:
                    def assess_questions(self,plan,qs,*args):
                        barrier.wait(timeout=3)
                        return [{**FIT,'id':q['id']} for q in qs]
                with ReviewWorkers(Model(),lambda qs,result:committed.extend(result.fits),lambda:None,workers=count) as workers:
                    for key in range(12,12+count*2):workers.submit(BLUEPRINT,[question(key)],CourseRequest.from_dict(REQUEST),[],{})
                    workers.finish()
                self.assertEqual(workers.metrics['peak_inflight'],count)
                self.assertEqual(len(committed),count*2);self.assertEqual(len(set(committed)),count*2)

    def test_real_api_clients_share_settings_but_are_distinct_worker_instances(self):
        from awe.course_ai import ModelClient
        settings={'base_url':'https://example.invalid','model':'offline','api_key':'test-only'}
        client=ModelClient(settings=settings);first=client.review_client();second=client.review_client()
        self.assertIsNot(first,second);self.assertIsNot(first.settings,second.settings)
        first.settings['model']='changed';self.assertEqual(second.settings['model'],'offline')
        self.assertEqual(client.review_workers,2)

    def test_two_calls_overlap_and_only_coordinator_commits(self):
        gate=threading.Barrier(2);lock=threading.Lock();active=0;peak=0;threads=[];committed=[]
        class Model:
            def assess_questions(self,plan,qs,*args):
                nonlocal active,peak
                with lock:active+=1;peak=max(peak,active);threads.append(threading.get_ident())
                try:gate.wait(timeout=3);return [{**FIT,'id':q['id']} for q in qs]
                finally:
                    with lock:active-=1
        caller=threading.get_ident()
        with ReviewWorkers(Model(),lambda group,result:committed.append((threading.get_ident(),group,result)),lambda:None) as workers:
            for key in ('12','13'):workers.submit(BLUEPRINT,[question(key)],CourseRequest.from_dict(REQUEST),[],{})
            workers.finish()
        self.assertEqual(peak,2);self.assertTrue(all(identity!=caller for identity in threads))
        self.assertEqual({identity for identity,_,_ in committed},{caller})
        self.assertEqual({key for _,_,result in committed for key in result.fits},{'12','13'})
        self.assertEqual(workers.metrics['model_calls'],2)

    def test_partial_valid_verdict_is_not_recalled_during_format_correction(self):
        calls=[]
        class Model:
            def assess_questions(self,plan,qs,*args):
                calls.append([q['id'] for q in qs])
                return [{**FIT,'id':q['id'],**({'method_ids':['not-taught']} if q['id']=='13' and len(calls)==1 else {})} for q in qs]
        result=review_batch(Model(),BLUEPRINT,[question(12),question(13)],CourseRequest.from_dict(REQUEST),[],{},threading.Event())
        self.assertIsNone(result.error);self.assertEqual(calls,[['12','13'],['13']]);self.assertEqual(set(result.fits),{'12','13'})

    def test_failure_does_not_lose_completed_peer_results(self):
        gate=threading.Barrier(2);saved={}
        class Model:
            def assess_questions(self,plan,qs,*args):
                gate.wait(timeout=3)
                if qs[0]['id']=='12':raise NeedAction('needs_model','API不可用')
                return [{**FIT,'id':'13'}]
        def commit(group,result):saved.update(result.fits)
        with self.assertRaises(NeedAction),ReviewWorkers(Model(),commit,lambda:None) as workers:
            for key in ('12','13'):workers.submit(BLUEPRINT,[question(key)],CourseRequest.from_dict(REQUEST),[],{})
            workers.finish()
        self.assertIn('13',saved);self.assertTrue(workers.closed)

    def test_stop_prevents_new_corrections_and_late_state_writes(self):
        started=threading.Event();release=threading.Event();saved=[];calls=[];stopping=False
        class Model:
            def assess_questions(self,*args):
                calls.append('called');started.set();release.wait(3)
                raise NeedAction('selection_invalid','格式不完整')
        def check():
            if stopping:
                release.set();raise NeedAction('task_paused','用户停止')
        with self.assertRaises(NeedAction),ReviewWorkers(Model(),lambda *args:saved.append(threading.get_ident()),check) as workers:
            workers.submit(BLUEPRINT,[question(12)],CourseRequest.from_dict(REQUEST),[],{})
            self.assertTrue(started.wait(3));stopping=True;workers.finish()
        self.assertEqual(calls,['called']);self.assertTrue(workers.closed)
        self.assertTrue(all(identity==threading.get_ident() for identity in saved))

    def test_worker_inputs_cannot_mutate_course_contract(self):
        plan=copy.deepcopy(BLUEPRINT);qs=[question(12)]
        class Model:
            def assess_questions(self,blueprint,questions,*args):
                blueprint['objectives'][0]['title']='worker changes';questions[0]['body_html']='changed'
                return [{**FIT,'id':'12'}]
        with ReviewWorkers(Model(),lambda *args:None,lambda:None) as workers:
            workers.submit(plan,qs,CourseRequest.from_dict(REQUEST),[],{});workers.finish()
        self.assertEqual(plan,BLUEPRINT);self.assertIn('独立情境',qs[0]['body_html'])


class PipelineTests(unittest.TestCase):
    def test_configured_four_workers_reach_final_audit_after_all_results(self):
        barrier=threading.Barrier(4);audited=[]
        class Model(PrecisionModel):
            review_batch_size=2
            def review_concurrency(self):return 4
            def blueprint(self,*args):
                plan=copy.deepcopy(BLUEPRINT);plan['objectives'][0]['target_count']=8;return plan
            def assess_questions(self,plan,qs,*args):
                barrier.wait(timeout=3)
                return [{**FIT,'id':q['id'],'duplicate_key':'独立题'+q['id']} for q in qs]
            def audit_paper(self,*args):audited.append(True);return super().audit_paper(*args)
        class Bank(PrecisionBank):
            def search_page(self,*args):return {'questions':[question(n) for n in range(12,20)],'next_url':None}
        from awe.course_jobs import CourseJobs
        with tempfile.TemporaryDirectory() as raw:
            manager=CourseJobs(root=Path(raw)/'jobs',output=Path(raw)/'out',model_factory=Model,
                extractor=lambda *a:copy.deepcopy(MATERIAL),bank_factory=Bank,
                browser_factory=lambda:contextlib.nullcontext(object()),official_exporter=offline_exporter)
            try:
                job=manager.create({**REQUEST,'count':8,'time_limit':False},False)
                self.assertEqual(job['status'],'completed',job)
                self.assertEqual(job['review_execution']['workers'],4)
                self.assertEqual(job['review_execution']['peak_inflight'],4)
                self.assertEqual(job['precision_progress']['reviewed'],8);self.assertEqual(audited,[True])
                self.assertEqual(job['review_execution']['cumulative']['model_calls'],4)
            finally:manager.close()

    def test_source_reading_overlaps_first_review_and_final_audit_waits_for_both(self):
        first=threading.Event();read_later=threading.Event();both=threading.Barrier(2)
        owner=threading.get_ident();read_threads=[];audit_count=[]
        class Model(PrecisionModel):
            review_workers=2;review_batch_size=2
            def blueprint(self,*args):
                plan=copy.deepcopy(BLUEPRINT);plan['objectives'][0]['target_count']=4;return plan
            def assess_questions(self,plan,qs,*args):
                self.calls['assess'] += [q['id'] for q in qs]
                if qs[0]['id']=='12':first.set();assert read_later.wait(3)
                both.wait(timeout=3)
                return [{**FIT,'id':q['id'],'duplicate_key':'情境'+q['id']} for q in qs]
            def audit_paper(self,*args):
                audit_count.append(len(self.calls['assess']));return super().audit_paper(*args)
        class Bank(PrecisionBank):
            def search_page(self,*args):return {'questions':[question(n) for n in range(12,16)],'next_url':None}
            def materialize(self,q,*args):
                read_threads.append(threading.get_ident())
                if q['id']=='14':assert first.wait(3);read_later.set()
                return super().materialize(q,*args)
        from awe.course_jobs import CourseJobs
        with tempfile.TemporaryDirectory() as raw:
            root=Path(raw);model=Model()
            manager=CourseJobs(root=root/'jobs',output=root/'out',model_factory=lambda:model,extractor=lambda *a:copy.deepcopy(MATERIAL),
                bank_factory=Bank,browser_factory=lambda:contextlib.nullcontext(object()),official_exporter=offline_exporter)
            try:
                result=manager.create({**REQUEST,'count':4,'minutes':20},False)
                self.assertEqual(result['status'],'completed',result)
                self.assertEqual(audit_count,[4]);self.assertEqual(set(read_threads),{owner})
                self.assertEqual(set(model.calls['assess']),{'12','13','14','15'})
                self.assertEqual(result['review_execution']['peak_inflight'],2)
                path=manager.store.directory(result['id'])/'precision/stages/逐题适配.json'
                self.assertEqual(set(json.loads(path.read_text('utf-8'))['data']),{'12','13','14','15'})
            finally:manager.close()


class DetailSlotsTests(unittest.TestCase):
    def test_slot_checkpoint_restores_exact_tabs_and_roles(self):
        from awe import config
        from awe.course_dom import DOMContext
        from awe.course_core import atomic_json
        with tempfile.TemporaryDirectory() as raw,patch.object(config,'HOME',Path(raw)):
            transport=Mock()
            transport.command.side_effect=lambda operation,args,timeout=30: [
                {'id':1,'url':'about:blank'},{'id':2,'url':'about:blank'},{'id':3,'url':'about:blank'}] if operation=='owned' else True
            context=DOMContext(Mock(),task_id='slots',transport=transport)
            atomic_json(context.checkpoint,{'tab':3,'transport_version':2,'scope':'原题详情页','roles':{
                'question-list':1,'question-detail-slot-0':2,'question-detail-slot-1':3}})
            context.restore_pending()
            self.assertEqual(context.new_page(role='question-detail-slot-0').identity,2)
            self.assertEqual(context.new_page(role='question-detail-slot-1').identity,3)
            self.assertNotIn('new_page',[call.args[0] for call in transport.command.call_args_list])

    def test_two_detail_slots_are_reused_and_original_images_survive_navigation(self):
        from PIL import Image
        from awe.course_bank import QuestionBank
        with tempfile.TemporaryDirectory() as raw:
            context=Mock();bank=QuestionBank(None);bank.context=context;bank.source_directory=Path(raw)
            for index in range(5):bank.detail_page(str(12+index),index)
            self.assertEqual([call.kwargs['role'] for call in context.new_page.call_args_list],
                ['question-detail-slot-0','question-detail-slot-1','question-detail-slot-0','question-detail-slot-1','question-detail-slot-0'])
            buffer=io.BytesIO();Image.new('RGB',(40,40),'white').save(buffer,'PNG');data=buffer.getvalue()
            url='https://imzujuan.xkw.com/getAnswerAndParse/13/12/original'
            q={**question(12),'answer_html':'<img src="'+url+'">'}
            with patch.object(bank,'picture_data',return_value=data):bank.cache_detail_images(q)
            context.image_bytes.side_effect=AssertionError('图片应从原图断点读取，不再依赖旧详情页')
            self.assertEqual(bank.picture_data(url),data)
            Path(bank.detail_image_paths[url]['path']).write_bytes(b'tampered')
            with self.assertRaises(ValueError):bank.picture_data(url)

    def test_rejects_unobserved_external_answer_image_before_read(self):
        from awe.course_bank import QuestionBank
        with tempfile.TemporaryDirectory() as raw:
            bank=QuestionBank(None);bank.source_directory=Path(raw);bank.picture_data=Mock()
            with self.assertRaises(NeedAction):bank.cache_detail_images({'url':QUESTION['url'],'answer_html':'<img src="https://unrelated.invalid/a.png">'})
            bank.picture_data.assert_not_called()
