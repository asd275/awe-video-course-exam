"""真实浏览器检验教师决策流程；外部模型、取题与导出使用临时离线替身。"""
import copy
import threading
import unittest
from pathlib import Path
from playwright.sync_api import expect
import test_course_workflow_browser as browser
from test_course_jobs import REQUEST
from test_course_precision import MATERIAL
from awe.course_workflow import configure


class TeacherBrowserTests(unittest.TestCase):
    def setUp(self):browser.GuidedBrowserTests.setUp(self)
    def tearDown(self):browser.GuidedBrowserTests.tearDown(self)
    def create(self):return self.manager.create({'workflow':'guided','url':REQUEST['url'],'submission_id':'a'*32},False)

    def test_one_confirmation_scope_evidence_auto_paper_and_both_native_word_previews(self):
        job=self.create();page=self.page;page.goto(self.url+'/')
        expect(page.get_by_label('题数',exact=True)).to_be_visible()
        expect(page.get_by_label('拓展内容',exact=True)).to_be_visible()
        expect(page.get_by_label('先查看并调整详细方案',exact=True)).not_to_be_checked()
        expect(page.get_by_role('button',name='下一步：设置试卷要求',exact=True)).to_have_count(0)
        page.locator('.scope-topic details > summary').first.click()
        expect(page.locator('.scope-topic details').first).to_contain_text('原文')
        page.get_by_label('拓展内容',exact=True).uncheck();page.get_by_label('题数',exact=True).fill('1')
        page.get_by_role('button',name='确认要求，开始组卷',exact=True).click()
        expect(page.locator('#workspace-stage')).to_have_text('第4步 · 预览与下载',timeout=15000)
        expect(page.locator('[data-blueprint-form]')).to_have_count(0)
        page.get_by_role('button',name='预览学生卷',exact=True).click()
        expect(page.locator('#file-preview-title')).to_have_text('学生卷预览')
        student=page.frame_locator('#file-preview-content iframe').locator('body')
        expect(student).to_contain_text('离线测试题文')
        expect(student).not_to_contain_text('离线测试官方答案片段')
        page.get_by_role('button',name='查看教师版',exact=True).click()
        teacher=page.frame_locator('#file-preview-content iframe').locator('body')
        expect(teacher).to_contain_text('离线测试官方答案片段')
        expect(page.locator('#file-preview-content iframe')).to_have_attribute('sandbox','')
        self.assertIn('/files/',page.locator('#file-preview-download').get_attribute('href'))
        self.assertTrue(page.locator('#file-preview-download').get_attribute('href').endswith('.docx'))
        page.keyboard.press('Escape');expect(page.locator('#file-preview')).not_to_be_visible()
        expect(page.get_by_role('button',name='预览学生卷',exact=True)).to_be_focused()
        for width in (1360,768,390,360):
            page.set_viewport_size({'width':width,'height':844})
            self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'),width)
        self.assertEqual(self.model.analyze.call_count,1)
        self.assertEqual(self.errors,[])

    def test_optional_plan_return_modify_and_cancel_restores_original_plan(self):
        job=self.create();plan=configure(self.manager,job['id'],{'scope_topics':['动量定理'],'count':1,'time_limit':False},job['settings_revision'],False)
        page=self.page;page.goto(self.url+'/');key=plan['blueprint_key']
        page.get_by_role('button',name='返回修改范围和试卷要求',exact=True).click()
        expect(page.get_by_role('button',name='取消修改，返回原任务',exact=True)).to_be_visible()
        page.get_by_label('题数',exact=True).fill('12')
        page.get_by_role('button',name='取消修改，返回原任务',exact=True).click()
        expect(page.get_by_role('button',name='确认方案，开始找题',exact=True)).to_be_visible()
        self.assertEqual(self.manager.store.get(job['id'])['blueprint_key'],key)
        self.assertEqual(self.manager.store.get(job['id'])['request']['count'],1)
        self.assertEqual(self.model.calls['plan'],1)
        self.assertFalse(self.bank.pages)
        self.assertEqual(self.errors,[])

    def test_stop_background_task_and_resume_without_reextracting_the_course(self):
        entered=threading.Event();release=threading.Event()
        def extract(*args):entered.set();release.wait(12);return copy.deepcopy(MATERIAL)
        self.extractor.side_effect=extract;page=self.page
        try:
            page.goto(self.url+'/');page.locator('#url').fill(REQUEST['url']);page.locator('#start').click()
            expect(page.locator('#stop-job')).to_be_visible(timeout=5000);self.assertTrue(entered.is_set())
            page.locator('#new-course').click()
            expect(page.locator('#background-task')).to_contain_text('1个任务')
            page.locator('#stop-job').click()
            expect(page.locator('#stop-job')).to_be_disabled()
        finally:release.set()
        page.locator('#return-job').click()
        expect(page.get_by_role('button',name='继续任务',exact=True)).to_be_visible(timeout=15000)
        page.get_by_role('button',name='继续任务',exact=True).click()
        expect(page.locator('[data-setup-form]')).to_be_visible(timeout=15000)
        self.assertEqual(self.extractor.call_count,1)
        self.assertEqual(self.model.analyze.call_count,1)
        self.assertEqual(self.errors,[])


if __name__=='__main__':unittest.main()
