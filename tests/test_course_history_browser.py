"""任务列表的查找、只读切换、草稿及键盘焦点；使用隔离任务快照。"""
import copy
import unittest
from playwright.sync_api import expect
from awe.course_web import public_job
from test_course_jobs import REQUEST
import test_course_workflow_browser as workflow


class HistoryBrowserTests(unittest.TestCase):
    def setUp(self):
        workflow.GuidedBrowserTests.setUp(self)
        base=public_job(self.manager.create(REQUEST,False))
        self.snapshots=[]
        states=['task_paused','completed','selection_invalid','running','search_paused','completed','completed','completed']
        for index,status in enumerate(states,1):
            job=copy.deepcopy(base);job.update(id=f'{index:012x}',status=status,
                updated_at=f'2026-12-05T11:{50-index:02d}:00+00:00',processing_seconds=120,
                processing_time_complete=True,generated_count=2 if status=='completed' else None,
                stage='离线列表测试',message='已保留离线测试进度')
            job['request'].update(count=15,difficulty='适中')
            job['analysis']['title']='抛物线的常用二级结论' if index<=6 else '人船模型及其应用'
            self.snapshots.append(job)
        self.page.route('**/api/course/jobs',lambda route:route.fulfill(json=self.snapshots))
        self.posts=[];self.page.on('request',lambda request:self.posts.append(request.url) if request.method=='POST' else None)
        self.page.goto(self.url+'/');self.page.locator('#back-to-history').click()

    def tearDown(self):workflow.GuidedBrowserTests.tearDown(self)

    def test_search_filter_and_scrolling_keep_same_named_jobs_distinguishable(self):
        page=self.page
        expect(page.locator('#history-count')).to_have_text('8个')
        expect(page.locator('#history .history-row')).to_have_count(8)
        expect(page.locator('#history .history-row').nth(1)).to_contain_text('2题（原定15题）')
        expect(page.locator('#history .history-row').nth(0)).to_contain_text('处理耗时 2分')
        expect(page.locator('#history .history-row').nth(0)).to_contain_text('2026/12/05')
        expect(page.locator('#history-more')).to_have_count(0)
        page.locator('#history-query').fill('人船')
        expect(page.locator('#history .history-row')).to_have_count(2)
        page.evaluate('jobs()');expect(page.locator('#history-query')).to_be_focused()
        expect(page.locator('#history-query')).to_have_value('人船')
        page.locator('#history-filter').select_option('paused')
        expect(page.locator('#history-empty')).to_be_visible()
        page.locator('#history-reset').click();expect(page.locator('#history-query')).to_be_focused()
        expect(page.locator('#history .history-row')).to_have_count(8)
        page.locator('#history-query').fill('000000000005')
        expect(page.locator('#history .history-row')).to_have_count(1)
        expect(page.locator('#history .history-row')).to_have_attribute('data-job','000000000005')
        page.locator('#history-query').fill('');page.locator('#history-filter').select_option('completed')
        expect(page.locator('#history .history-row')).to_have_count(4)
        expect(page.locator('#history .history-action').first).to_have_text('查看试卷')
        page.locator('#history-filter').select_option('attention')
        expect(page.locator('#history .history-row')).to_have_count(1)
        expect(page.locator('#history .history-action')).to_have_text('查看并处理')
        self.assertEqual(self.posts,[]);self.assertEqual(self.errors,[])

    def test_switching_opens_progress_without_resuming_and_returns_to_same_row(self):
        page=self.page
        page.locator('#close-history').click()
        expect(page.locator('#back-to-history')).to_have_text('查看任务列表')
        page.locator('#back-to-history').click()
        expect(page.locator('#history-panel')).to_have_js_property('open',True)
        expect(page.locator('#history-query')).to_be_focused()
        page.locator('#close-history').click()
        page.locator('#new-course').click();page.locator('#url').fill('这是一份尚未提交的课程草稿')
        expect(page.locator('#history [data-current=true]')).to_have_count(0)
        page.locator('#back-to-history').click()
        target=page.locator('#history [data-job="000000000005"] .history-action')
        expect(target).to_have_text('查看进度');target.focus();page.evaluate('jobs()')
        expect(target).to_be_focused();page.keyboard.press('Enter')
        expect(page.locator('#jobs-section')).to_be_focused()
        expect(page.locator('#jobs > article')).to_have_attribute('data-job','000000000005')
        expect(page.locator('#history [data-job="000000000005"]')).to_have_attribute('data-current','true')
        expect(page.locator('#back-to-history')).to_be_visible()
        page.locator('#back-to-history').click();expect(target).to_be_focused()
        expect(page.locator('#history-panel')).to_have_js_property('open',True)
        page.keyboard.press('Escape')
        page.locator('#new-course').click()
        expect(page.locator('#url')).to_have_value('这是一份尚未提交的课程草稿')
        self.assertEqual(self.posts,[]);self.assertEqual(self.errors,[])

    def test_status_poll_keeps_search_and_button_focus_and_uses_real_completion_count(self):
        page=self.page;page.locator('#history-query').fill('000000000003')
        target=page.locator('#history .history-action');target.focus()
        self.snapshots[2].update(status='completed',generated_count=3,updated_at='2026-12-05T12:00:00+00:00')
        page.evaluate('jobs()')
        expect(target).to_be_focused();expect(target).to_have_text('查看试卷')
        expect(page.locator('#history .history-row')).to_contain_text('3题（原定15题）')
        target.click();expect(page.locator('#jobs > article')).to_have_attribute('data-job','000000000003')
        expect(page.get_by_role('link',name='学生卷 Word',exact=True)).to_be_visible()
        self.assertEqual(self.posts,[]);self.assertEqual(self.errors,[])

    def test_responsive_layout_and_native_filter_keep_keyboard_access(self):
        page=self.page
        page.locator('#history-filter').focus();page.keyboard.press('ArrowDown');page.keyboard.press('Enter')
        expect(page.locator('#history-filter')).to_have_value('active')
        expect(page.locator('#history .history-row')).to_have_count(1)
        page.locator('#history-filter').select_option('all')
        for width in (1360,1000,929,768,390,360):
            with self.subTest(width=width):
                page.set_viewport_size({'width':width,'height':950})
                self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'),width)
                self.assertLessEqual(page.locator('#history-panel').bounding_box()['height'],930)
                self.assertEqual(page.locator('#history-filter').evaluate('n=>getComputedStyle(n).appearance'),'auto')
                for action in page.locator('#history .history-action').all():
                    box=action.bounding_box();self.assertGreaterEqual(box['width'],60)
        self.assertEqual(self.errors,[])

    def test_dialog_scrolls_inside_and_all_close_paths_restore_focus(self):
        page=self.page;dialog=page.get_by_role('dialog',name='组卷任务',exact=True)
        expect(dialog).to_be_visible();expect(page.locator('#history-query')).to_be_focused()
        header=page.locator('.history-dialog-controls').bounding_box();original=page.evaluate('window.scrollY')
        area=page.locator('#history-scroll')
        self.assertTrue(area.evaluate('n=>n.scrollHeight>n.clientHeight'))
        area.hover();page.mouse.wheel(0,700)
        page.wait_for_function("document.getElementById('history-scroll').scrollTop>0")
        self.assertEqual(page.evaluate('window.scrollY'),original)
        self.assertEqual(page.locator('.history-dialog-controls').bounding_box()['y'],header['y'])
        page.locator('#history-query').fill('人船')
        self.assertEqual(area.evaluate('n=>n.scrollTop'),0)
        page.locator('#close-history').click();expect(dialog).not_to_be_visible()
        expect(page.locator('#back-to-history')).to_be_focused()
        page.locator('#back-to-history').click();expect(page.locator('#history-query')).to_have_value('人船')
        page.mouse.click(5,5);expect(dialog).not_to_be_visible()
        expect(page.locator('#back-to-history')).to_be_focused()
        page.locator('#back-to-history').click();page.locator('#close-history').focus();page.keyboard.press('Tab')
        expect(page.locator('#history-query')).to_be_focused()
        page.evaluate("document.getElementById('new-course').focus()")
        expect(page.locator('#new-course')).not_to_be_focused()
        page.locator('#close-history').focus();page.keyboard.press('Escape');expect(dialog).not_to_be_visible()
        expect(page.locator('#back-to-history')).to_be_focused()
        self.assertEqual(self.posts,[]);self.assertEqual(self.errors,[])

    def test_unsaved_exam_settings_survive_switching_between_tasks(self):
        page=self.page
        job=self.manager.create({'workflow':'guided','url':REQUEST['url'],'submission_id':'f'*32},False)
        self.snapshots.insert(0,public_job(job,self.manager.store.directory(job['id'])))
        page.evaluate('jobs()');page.locator('#history-query').fill(job['id'])
        expect(page.locator('#history .history-action')).to_have_text('继续设置')
        page.locator('#history .history-action').click()
        page.get_by_label('题数',exact=True).fill('17')
        page.get_by_label('其他选题要求（可选）',exact=True).fill('未提交的分层练习要求')
        page.locator('#back-to-history').click();page.locator('#history-query').fill('000000000005')
        page.locator('#history .history-action').click()
        page.locator('#back-to-history').click();page.locator('#history-query').fill(job['id'])
        page.locator('#history .history-action').click();page.evaluate('jobs()')
        expect(page.get_by_label('题数',exact=True)).to_have_value('17')
        expect(page.get_by_label('其他选题要求（可选）',exact=True)).to_have_value('未提交的分层练习要求')
        self.assertEqual(self.posts,[]);self.assertEqual(self.errors,[])


if __name__=='__main__':unittest.main()
