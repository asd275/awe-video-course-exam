"""补充要求从输入、持久化到模型筛题的离线检查，不运行真实组卷。"""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from awe.course_core import CourseRequest,JobStore,atomic_json
from awe.course_ai import ModelClient
from awe.course_jobs import CourseJobs
from test_course_jobs import Model,Bank,MATERIAL,QUESTION,REQUEST,offline_exporter


REQUIREMENTS='侧重人船模型的位移关系；不要多选题。\n优先日常情境，题目由浅入深。'


class RequirementsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.managers=[]
    def tearDown(self):
        for manager in self.managers:manager.close()
        self.temp.cleanup()
    def manager(self,model=None,exporter=None):
        manager=CourseJobs(precision=False,root=self.root/'jobs',output=self.root/'out',model_factory=lambda:model,
            extractor=lambda *args:dict(MATERIAL),browser_factory=contextlib.nullcontext,bank_factory=Bank,
            official_exporter=exporter or offline_exporter)
        self.managers.append(manager);return manager
    def model(self,satisfied=True):
        model=Mock(spec=Model)
        model.probe.return_value={'ok':True}
        model.analyze.return_value={'title':'离线要求测试','prefix':'gzwl','topics':['测试范围']}
        model.select.return_value={'selected_ids':['12'],'estimated_minutes':5,
            'requirements_satisfied':satisfied,'requirements_feedback':'已避开多选题，优先选择对应位移关系题。' if satisfied else '当前候选中没有符合指定题型的题目。'}
        return model
    def test_requirements_normalize_and_survive_saved_job(self):
        request=CourseRequest.from_dict({**REQUEST,'requirements':'  '+REQUIREMENTS+'  '})
        self.assertEqual(request.requirements,REQUIREMENTS)
        store=JobStore(self.root/'saved');job=store.create(request)
        self.assertEqual(store.get(job['id'])['request']['requirements'],REQUIREMENTS)
    def test_old_requests_default_to_no_requirements(self):
        self.assertEqual(CourseRequest.from_dict(REQUEST).requirements,'')
    def test_nontext_and_oversize_requirements_are_rejected(self):
        for value in (None,False,123,[],{},'题'*2001):
            with self.subTest(value=type(value).__name__):
                with self.assertRaises(ValueError):CourseRequest.from_dict({**REQUEST,'requirements':value})
    def test_analyze_receives_requirements_separate_from_material(self):
        client=ModelClient(settings={})
        result={'title':'测试','subject':'物理','stage':'高中','topics':['人船模型'],'keywords':['人船模型']}
        with patch.object(client,'complete',return_value=result) as complete:
            client.analyze(MATERIAL,requirements=REQUIREMENTS)
        prompt=complete.call_args.args[0]
        self.assertIn(REQUIREMENTS.splitlines()[0],prompt)
        self.assertIn('用户补充要求',prompt)
        self.assertIn('视频材料',prompt)
    def test_selection_includes_requirements_and_satisfaction_check(self):
        client=ModelClient(settings={})
        request=CourseRequest.from_dict({**REQUEST,'requirements':REQUIREMENTS})
        with patch.object(client,'complete',return_value={}) as complete:
            client.select({'title':'测试'},[QUESTION],request)
        prompt=complete.call_args.args[0]
        self.assertIn(REQUIREMENTS.splitlines()[0],prompt)
        self.assertIn('requirements_satisfied',prompt)
        self.assertIn('requirements_feedback',prompt)
    def test_requirements_reach_analysis_selection_and_job_result(self):
        model=self.model();manager=self.manager(model)
        job=manager.create({**REQUEST,'requirements':REQUIREMENTS},background=False)
        self.assertEqual(job['status'],'completed',job)
        self.assertEqual(model.analyze.call_args.kwargs['requirements'],REQUIREMENTS)
        self.assertEqual(model.select.call_args.args[2].requirements,REQUIREMENTS)
        self.assertEqual(job['request']['requirements'],REQUIREMENTS)
        self.assertIn('避开多选题',job['requirements_feedback'])
    def test_unmet_requirements_block_export_and_show_explanation(self):
        exporter=Mock();manager=self.manager(self.model(False),exporter)
        job=manager.create({**REQUEST,'requirements':REQUIREMENTS},background=False)
        self.assertEqual(job['status'],'requirements_unmet',job)
        self.assertIn('指定题型',job['message'])
        self.assertFalse(job['files']);exporter.assert_not_called()
    def test_missing_satisfaction_check_is_not_silent_success(self):
        model=self.model();model.select.return_value={'selected_ids':['12'],'estimated_minutes':5}
        exporter=Mock();job=self.manager(model,exporter).create({**REQUEST,'requirements':REQUIREMENTS},background=False)
        self.assertEqual(job['status'],'selection_invalid',job)
        self.assertEqual(model.select.call_count,3);exporter.assert_not_called()
    def test_stale_analysis_does_not_reuse_old_selected_questions(self):
        model=self.model();manager=self.manager(model)
        job=manager.store.create(CourseRequest.from_dict({**REQUEST,'requirements':REQUIREMENTS}))
        folder=manager.store.directory(job['id'])
        atomic_json(folder/'课程素材.json',dict(MATERIAL))
        atomic_json(folder/'课程分析.json',{'title':'旧要求的分析','user_requirements':'旧要求'})
        atomic_json(folder/'已核验原题.json',[dict(QUESTION)])
        result=manager.resume(job['id'],background=False)
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(model.analyze.call_count,1);self.assertEqual(model.select.call_count,1)
        self.assertEqual(result['analysis']['user_requirements'],REQUIREMENTS)
    def test_cli_forwards_free_text_without_running_real_jobs(self):
        from awe.cli import main
        jobs=Mock();jobs.create.return_value={'status':'completed'}
        with patch('awe.course_jobs.manager',return_value=jobs),contextlib.redirect_stdout(io.StringIO()):
            main(['course',REQUEST['url'],'--requirements',REQUIREMENTS])
        self.assertEqual(jobs.create.call_args.args[0]['requirements'],REQUIREMENTS)
    def test_cli_resume_retains_saved_requirements_without_recreating_job(self):
        from awe.cli import main
        jobs=Mock();jobs.resume.return_value={'status':'completed','request':{'requirements':REQUIREMENTS}}
        output=io.StringIO()
        with patch('awe.course_jobs.manager',return_value=jobs),contextlib.redirect_stdout(output):
            main(['course','--resume','a'*12])
        jobs.create.assert_not_called();jobs.resume.assert_called_once_with('a'*12,background=False)
        import json
        self.assertEqual(json.loads(output.getvalue())['request']['requirements'],REQUIREMENTS)


if __name__=='__main__':unittest.main()
