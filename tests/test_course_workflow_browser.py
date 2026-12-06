"""用真实 Chrome 操作本地分步页面；模型、题库和官网导出均为离线替身。"""
import contextlib
import copy
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock,patch

from playwright.sync_api import sync_playwright,expect
from awe import config
from awe.course_jobs import CourseJobs
from awe.course_core import NeedAction
from awe.course_workflow import configure
from awe.course_references import ReferenceStore
from awe.app import Handler
from test_course_jobs import REQUEST,offline_exporter
from test_course_precision import MATERIAL,BLUEPRINT
from test_course_precision_jobs import PrecisionModel,PrecisionBank


class GuidedBrowserTests(unittest.TestCase):
    def test_review_concurrency_settings_save_reload_and_discard(self):
        settings={'base_url':'https://example.invalid','model':'offline','has_key':True,'review_workers':2}
        bodies=[]
        def route_settings(route):
            if route.request.method=='POST':
                body=route.request.post_data_json;bodies.append(body);settings['review_workers']=body['review_workers']
            route.fulfill(json=settings)
        page=self.page;page.route('**/api/course/settings',route_settings)
        page.route('**/api/course/probe',lambda route:route.fulfill(json={'ok':True,'models':['offline'],'model':'offline'}))
        page.goto(self.url+'/');page.locator('#prepare-model').click()
        expect(page.get_by_label('核验并发',exact=True)).to_have_value('2')
        page.get_by_label('核验并发',exact=True).select_option('3');page.locator('#close-model').click()
        page.locator('#prepare-model').click();expect(page.get_by_label('核验并发',exact=True)).to_have_value('2')
        page.get_by_label('核验并发',exact=True).select_option('4')
        page.get_by_role('button',name='保存并测试',exact=True).click()
        expect(page.locator('#model-panel')).not_to_be_visible()
        self.assertEqual(bodies[0]['review_workers'],4)
        page.reload();page.locator('#prepare-model').click()
        expect(page.get_by_label('核验并发',exact=True)).to_have_value('4');self.assertEqual(self.errors,[])

    def test_continue_is_disabled_when_real_pages_are_exhausted(self):
        self.bank.search_page=Mock(return_value={'questions':[],'next_url':None,'route_exhausted':True})
        job=self.manager.create({'workflow':'guided','url':REQUEST['url'],'submission_id':'f'*32},False)
        job=configure(self.manager,job['id'],{'scope_topics':['动量定理'],'count':1,'time_limit':False},
            job['settings_revision'],False,review_plan=False)
        self.assertEqual(job['status'],'needs_search_decision',job)
        before=self.bank.search_page.call_count
        self.page.goto(self.url+'/')
        expect(self.page.get_by_role('button',name='继续找题',exact=True)).to_be_disabled()
        expect(self.page.locator('.search-choice')).to_contain_text('没有可继续读取的分页')
        expect(self.page.locator('.search-choice')).not_to_contain_text('已达到本次240道候选上限')
        self.assertEqual(self.bank.search_page.call_count,before)
        self.assertEqual(self.errors,[])

    def test_node_mapping_evidence_shows_official_id_path_and_gap(self):
        from awe.course_web import public_job
        job=self.manager.create(REQUEST,False)
        snapshot=public_job(job)
        snapshot.update(status='needs_catalog_mapping',stage='映射官方分类节点',message='当前官方目录中有目标未匹配',
            retrieval_report={'mapping_mode':'official_nodes_only','routes':[{'objective_id':'o1','kind':'知识点',
                'name':'动量定理','official_id':'42421','path':['力学'],'url':'https://zujuan.xkw.com/gzwl/zsd42421/',
                'mapping_reason':'课堂目标对应官网动量定理节点'}],
                'mapping_gaps':[{'title':'另一目标','reason':'当前读取的目录没有合适节点'}]})
        page=self.page;page.route('**/api/course/jobs',lambda route:route.fulfill(json=[snapshot]))
        page.goto(self.url+'/')
        page.get_by_text('课程分析与处理记录',exact=True).click()
        page.get_by_text('检索入口与补搜说明',exact=True).click()
        expect(page.locator('#jobs .status-badge')).to_contain_text('官方分类尚未匹配')
        expect(page.locator('#job-details-section')).to_contain_text('官网编号 42421')
        expect(page.locator('#job-details-section')).to_contain_text('力学 › 动量定理')
        link=page.get_by_role('link',name='动量定理',exact=True)
        expect(link).to_have_attribute('href','https://zujuan.xkw.com/gzwl/zsd42421/')
        expect(page.locator('#job-details-section')).to_contain_text('尚未映射：另一目标')
        self.assertEqual(self.errors,[])

    def test_automatic_settings_persist_and_partial_delivery_remains_incomplete(self):
        from awe.course_web import public_job
        job=self.manager.create({'workflow':'guided','url':REQUEST['url'],'submission_id':'d'*32},False)
        page=self.page;page.goto(self.url+'/')
        page.locator('summary.exam-options,details.exam-options > summary').click()
        automatic=page.get_by_label('自动补题和恢复临时故障',exact=True)
        expect(automatic).to_be_checked()
        expect(page.locator('details.exam-options')).to_contain_text('累计运行45分钟')
        automatic.uncheck();page.reload()
        expect(page.get_by_label('自动补题和恢复临时故障',exact=True)).not_to_be_checked()
        page.get_by_label('题数',exact=True).fill('1')
        page.get_by_role('button',name='确认要求，开始组卷',exact=True).click()
        expect(page.get_by_role('link',name='学生卷 Word',exact=True)).to_be_visible(timeout=15000)
        self.assertFalse(self.manager.store.get(job['id'])['execution_policy']['enabled'])
        snapshot=public_job(self.manager.store.get(job['id']))
        snapshot.update(status='official_export_failed',stage='官网组卷与下载',message='教师版缺少解析',downloads={},
            delivery_progress={'audit_passed':True,'selected_count':1,'student':True,'teacher':False,'complete':False})
        page.route('**/api/course/jobs',lambda route:route.fulfill(json=[snapshot]))
        page.reload()
        panel=page.locator('.delivery-progress')
        expect(panel).to_contain_text('整卷核验通过 1题')
        expect(panel).to_contain_text('学生卷已保存');expect(panel).to_contain_text('教师版待下载')
        expect(page.locator('.job-status .status-badge')).to_contain_text('官网下载未完成')
        expect(page.get_by_role('link',name='学生卷 Word',exact=True)).to_have_count(0)
        page.set_viewport_size({'width':390,'height':844})
        self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'),390)
        self.assertEqual(self.errors,[])

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.model=PrecisionModel();self.model.analyze=Mock(return_value={
            'title':'离线页面验收课程','prefix':'gzwl','subject':'物理','stage':'高中',
            'topics':['动量定理','拓展内容'],'keywords':['动量定理'],'summary':'仅用于页面流程验收的离线课程。'})
        self.extractor=Mock(return_value=copy.deepcopy(MATERIAL));self.bank=PrecisionBank()
        self.references=ReferenceStore(self.root/'private/course-references')
        self.manager=CourseJobs(root=self.root/'jobs',output=self.root/'out',model_factory=lambda:self.model,
            extractor=self.extractor,browser_factory=lambda:contextlib.nullcontext(object()),bank_factory=lambda *args:self.bank,
            official_exporter=offline_exporter,reference_store=self.references)
        self.patches=[patch.object(config,'HOME',self.root),patch('awe.config.load',return_value={'out_dir':str(self.root/'out')}),
            patch('awe.course_jobs.manager',return_value=self.manager),patch('awe.course_references.reference_store',return_value=self.references),
            patch('awe.course_ai.public_settings',return_value={'base_url':'https://example.invalid','model':'offline','has_key':True})]
        for item in self.patches:item.start()
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.url=f'http://127.0.0.1:{self.server.server_port}'
        self.engine=sync_playwright().start();self.browser=self.engine.chromium.launch(channel='chrome',headless=True)
        self.context=self.browser.new_context(viewport={'width':1360,'height':1050})
        self.context.route('**/*',lambda route:route.continue_() if route.request.url.startswith(self.url+'/') else route.abort())
        self.page=self.context.new_page();self.errors=[];self.page.on('pageerror',lambda error:self.errors.append(str(error)))

    def tearDown(self):
        self.context.close();self.browser.close();self.engine.stop()
        self.server.shutdown();self.server.server_close();self.thread.join();self.manager.close();self.references.close()
        for item in reversed(self.patches):item.stop()
        self.temp.cleanup()

    def test_actual_material_scope_settings_plan_export_and_clone_flow(self):
        page=self.page;page.goto(self.url+'/')
        expect(page.get_by_role('link',name='备课控制台 ↗',exact=True)).to_have_count(0)
        expect(page.get_by_role('button',name='分析课程',exact=True)).to_be_enabled()
        expect(page.locator('#start-note')).not_to_contain_text('请先')
        self.assertEqual(page.get_by_label('题数',exact=True).count(),0)
        combined=REQUEST['url']+'\n\n只复习动量定理，拓展内容不考。'
        page.get_by_label('课程链接与说明',exact=True).fill(combined)
        page.get_by_label('添加参考资料（可选）',exact=True).set_input_files({
            'name':'离线样卷.txt','mimeType':'text/plain','buffer':'仅用于离线验收：参考单选题题型，不扩大视频范围。'.encode()})
        expect(page.locator('#reference-list')).to_contain_text('已读取')
        page.get_by_label('这份资料用于',exact=True).select_option('sample')
        page.reload()
        expect(page.get_by_label('课程链接与说明',exact=True)).to_have_value(combined)
        expect(page.get_by_label('这份资料用于',exact=True)).to_have_value('sample')
        page.get_by_role('button',name='分析课程',exact=True).click()
        expect(page.get_by_text('待确认范围和要求',exact=True)).to_be_visible(timeout=15000)
        self.assertFalse(self.bank.pages)
        self.assertEqual(self.model.analyze.call_args.kwargs['references'][0]['purpose'],'sample')
        self.assertEqual(self.model.analyze.call_args.kwargs['requirements'],'只复习动量定理，拓展内容不考。')
        self.assertEqual(self.extractor.call_args.args[0],REQUEST['url'])
        expect(page.get_by_text('画面与讲解处理',exact=True)).to_be_visible()
        page.get_by_text('画面与讲解处理',exact=True).click()
        expect(page.locator('.material-review')).to_contain_text('没有增加视觉模型调用')
        expect(page.locator('.material-review')).to_contain_text('没有可靠时间标记')
        page.get_by_text('画面与讲解处理',exact=True).click()
        page.get_by_label('拓展内容',exact=True).uncheck()
        expect(page.locator('#workspace-stage')).to_have_text('第2步 · 确认范围与试卷要求')
        expect(page.locator('#workspace-stage')).to_have_text('第2步 · 确认范围与试卷要求')
        page.get_by_label('题数',exact=True).fill('1')
        page.get_by_label('单选题',exact=True).check()
        page.locator('.exam-options > summary').click()
        page.get_by_label('学生基础',exact=True).select_option('foundation')
        expect(page.get_by_label('限制整卷作答时长',exact=True)).not_to_be_checked()
        expect(page.get_by_label('最长用时（分钟）',exact=True)).not_to_be_visible()
        page.get_by_label('其他选题要求（可选）',exact=True).fill('侧重方向判断，避免复杂计算')
        page.reload()
        expect(page.get_by_label('题数',exact=True)).to_have_value('1')
        expect(page.get_by_label('其他选题要求（可选）',exact=True)).to_have_value('侧重方向判断，避免复杂计算')
        page.evaluate('jobs()')
        expect(page.locator('#workspace-stage')).to_have_text('第2步 · 确认范围与试卷要求')
        expect(page.get_by_label('其他选题要求（可选）',exact=True)).to_have_value('侧重方向判断，避免复杂计算')
        page.locator('.exam-options').evaluate('(node)=>node.open=true')
        page.get_by_label('先查看并调整详细方案',exact=True).check()
        page.get_by_role('button',name='确认要求，开始组卷',exact=True).click()
        expect(page.get_by_text('待确认组卷方案',exact=True)).to_be_visible(timeout=15000)
        self.assertFalse(self.bank.pages)
        page.get_by_label('分配题量',exact=True).fill('0')
        expect(page.get_by_role('button',name='确认方案，开始找题',exact=True)).to_be_disabled()
        page.get_by_role('button',name='按当前比例分配总题量',exact=True).click()
        expect(page.get_by_label('分配题量',exact=True)).to_have_value('1')
        page.get_by_role('button',name='确认方案，开始找题',exact=True).click()
        expect(page.get_by_text('官网导出完成',exact=True)).to_be_visible(timeout=15000)
        expect(page.get_by_role('link',name='学生卷 Word',exact=True)).to_be_visible()
        expect(page.get_by_role('link',name='教师版 Word',exact=True)).to_be_visible()
        self.assertEqual(self.extractor.call_count,1);self.assertEqual(self.model.analyze.call_count,1)
        page.get_by_role('button',name='用本课重新组卷',exact=True).click()
        expect(page.get_by_text('待确认范围和要求',exact=True)).to_be_visible(timeout=15000)
        expect(page.get_by_label('拓展内容',exact=True)).to_be_visible()
        expect(page.get_by_label('拓展内容',exact=True)).not_to_be_checked()
        self.assertEqual(self.extractor.call_count,1);self.assertEqual(self.model.analyze.call_count,1)
        output=Path(__file__).resolve().parent.parent/'.buildlogs';output.mkdir(exist_ok=True)
        page.screenshot(path=str(output/'workflow-desktop.png'),full_page=True)
        page.set_viewport_size({'width':390,'height':844})
        self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'),390)
        page.screenshot(path=str(output/'workflow-mobile.png'),full_page=True)
        self.assertEqual(self.errors,[])

    def test_missing_model_blocks_analysis_with_a_clear_next_action(self):
        self.page.route('**/api/course/settings',lambda route:route.fulfill(json={
            'base_url':'https://example.invalid','model':'offline','has_key':False}))
        self.page.goto(self.url+'/course')
        expect(self.page.get_by_role('button',name='分析课程',exact=True)).to_be_disabled()
        expect(self.page.locator('#start-note')).to_contain_text('模型设置')
        expect(self.page.locator('#model-readiness')).to_have_text('未配置')
        expect(self.page.locator('#preparation-panel')).to_have_count(0)
        expect(self.page.locator('#model-panel')).not_to_be_visible()
        self.page.get_by_role('button',name='去配置模型',exact=True).click()
        expect(self.page.locator('#key')).to_be_focused()
        self.assertEqual(self.manager.store.recent(),[])
        self.assertEqual(self.errors,[])

    def test_workspace_keeps_task_context_and_draft_with_result_records_separate(self):
        job=self.manager.create(REQUEST,False)
        page=self.page;page.goto(self.url+'/')
        expect(page.locator('#workspace-stage')).to_have_text('第4步 · 预览与下载')
        expect(page.locator('#materials-section')).not_to_be_visible()
        expect(page.locator('#jobs .result-supporting')).to_have_count(0)
        expect(page.locator('#job-details .result-supporting')).to_have_count(1)
        clone=page.locator('#clone-course');expect(clone).to_be_visible()
        expect(page.locator('#new-course')).to_be_visible()
        self.assertLess(page.locator('#task-context').bounding_box()['y'],page.locator('#jobs').bounding_box()['y'])
        page.locator('#new-course').click()
        expect(page.locator('#jobs-section')).not_to_be_visible()
        expect(page.locator('#job-details-section')).not_to_be_visible()
        draft=REQUEST['url']+'\n\n另一节课程的草稿，保留我的要求'
        page.locator('#url').fill(draft)
        page.locator('#return-job').click()
        expect(page.locator('#workspace-stage')).to_contain_text('预览与下载')
        page.locator('#new-course').click()
        expect(page.locator('#url')).to_have_value(draft)
        page.reload();expect(page.locator('#url')).to_have_value(draft)
        page.locator('#return-job').click()
        page.locator('#job-details .result-supporting > details').first.locator(':scope > summary').click()
        page.locator('.evidence-section').first.locator(':scope > summary').click()
        output=Path(__file__).resolve().parent.parent/'.buildlogs';output.mkdir(exist_ok=True)
        for width in (1360,768,390,360):
            page.set_viewport_size({'width':width,'height':844})
            self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'),width)
            page.screenshot(path=str(output/f'workspace-{width}.png'),full_page=True)
            page.locator('#job-details-section').scroll_into_view_if_needed()
            context=page.locator('#task-context').bounding_box()
            self.assertGreaterEqual(context['y'],0)
            self.assertLess(context['y'],100)
            expect(page.locator('#workspace-title')).to_be_visible()
            expect(clone).to_be_visible()
            page.screenshot(path=str(output/f'workspace-sticky-{width}.png'))
        self.assertEqual(len(self.manager.store.recent()),1)
        self.assertEqual(self.errors,[])

    def test_preparation_shows_saved_model_light_disabled_buttons_and_help_on_demand(self):
        page=self.page;state={'model':'deepseek-flash','has_key':True,'base_url':'https://example.invalid'}
        def settings(route):
            if route.request.method=='POST':state['model']=route.request.post_data_json.get('model',state['model'])
            route.fulfill(json=state)
        page.route('**/api/course/settings',settings)
        page.route('**/api/course/probe',lambda route:route.fulfill(json={'ok':True,'models':[state['model']]}))
        page.route('**/api/course/login',lambda route:route.fulfill(json={'status':'closed','message':'登录窗口已关闭'}))
        page.goto(self.url+'/')
        expect(page.locator('#model-panel')).to_have_js_property('open',False)
        expect(page.locator('#model-panel h2')).to_have_text('模型设置')
        expect(page.locator('aside')).to_have_count(0)
        expect(page.locator('#preflight-section')).to_be_visible()
        expect(page.locator('#model-readiness')).to_contain_text('deepseek-flash')
        expect(page.locator('#bank-readiness')).to_have_text('待取题核验')
        expect(page.locator('#prepare-bank,#preparation-panel')).to_have_count(0)
        expect(page.get_by_role('heading',name='最终会得到什么？',exact=True)).to_have_count(0)
        login=page.locator('#login-close');expect(login).to_be_disabled()
        self.assertEqual(login.evaluate('n=>getComputedStyle(n).backgroundColor'),'rgba(0, 0, 0, 0)')
        self.assertEqual(login.evaluate('n=>getComputedStyle(n).borderTopStyle'),'dashed')
        self.assertEqual(login.evaluate('n=>getComputedStyle(n).borderTopWidth'),'1px')
        self.assertEqual(page.locator('#login').evaluate('n=>getComputedStyle(n).borderTopStyle'),'solid')
        page.locator('#prepare-model').click()
        page.get_by_label('模型标识',exact=True).fill('provider/custom-model')
        expect(page.locator('#model-panel h2')).to_have_text('模型设置')
        page.get_by_role('button',name='保存并测试',exact=True).click()
        expect(page.locator('#model-note')).to_contain_text('连接通过')
        expect(page.locator('#model-readiness')).to_have_text('provider/custom-model')
        expect(page.locator('#model-panel')).to_have_js_property('open',False)
        trigger=page.get_by_role('button',name='使用帮助',exact=True);trigger.click()
        dialog=page.get_by_role('dialog',name='使用帮助',exact=True)
        expect(dialog).to_be_visible();expect(dialog).to_contain_text('学生卷 Word')
        expect(dialog).to_contain_text('教师版 Word');expect(dialog).to_contain_text('导出权限')
        expect(page.get_by_role('button',name='关闭帮助',exact=True)).to_be_focused()
        page.keyboard.press('Escape');expect(dialog).not_to_be_visible();expect(trigger).to_be_focused()
        self.assertFalse(page.evaluate("document.body.classList.contains('help-open')"))
        trigger.click();dialog.get_by_role('button',name='关闭帮助',exact=True).click()
        expect(trigger).to_be_focused()
        state['model']='provider/'+('long-model-name-'*10);page.reload()
        expect(page.locator('#model-readiness')).to_have_text(state['model'])
        for width in (1360,390,360):
            page.set_viewport_size({'width':width,'height':844})
            self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'),width)
            trigger.click();self.assertLessEqual(dialog.bounding_box()['width'],width)
            page.keyboard.press('Escape')
        self.assertEqual(self.errors,[])

    def test_material_composer_migrates_draft_and_keeps_input_and_attachments_after_failure(self):
        page=self.page
        legacy={'url':REQUEST['url'],'course_notes':'只复习前半段，保留说明。','submission_id':'f'*32}
        page.add_init_script("if(!sessionStorage.getItem('awe-material-draft'))sessionStorage.setItem('awe-material-draft',"+json.dumps(json.dumps(legacy,ensure_ascii=False))+')')
        page.goto(self.url+'/')
        combined=REQUEST['url']+'\n\n'+legacy['course_notes']
        expect(page.get_by_label('课程链接与说明',exact=True)).to_have_value(combined)
        expect(page.locator('#course-notes')).to_have_count(0)
        with page.expect_file_chooser() as chooser:page.get_by_role('button',name='添加资料',exact=True).click()
        chooser.value.set_files([])
        expect(page.locator('#reference-list > .reference')).to_have_count(0)
        page.locator('#references').set_input_files({'name':'不支持.doc','mimeType':'application/msword','buffer':b'offline'})
        expect(page.get_by_role('button',name='分析课程',exact=True)).to_be_disabled()
        expect(page.locator('#reference-list')).to_contain_text('资料上传无效')
        page.get_by_role('button',name='移除',exact=True).click()
        expect(page.get_by_role('button',name='分析课程',exact=True)).to_be_enabled()
        page.locator('#references').set_input_files({'name':'讲义.txt','mimeType':'text/plain','buffer':'离线参考材料：只复习已教内容。'.encode()})
        expect(page.locator('#reference-list')).to_contain_text('已读取')
        page.get_by_label('这份资料用于',exact=True).select_option('requirements')
        def reject_post(route):
            if route.request.method=='POST':route.fulfill(status=503,json={'ok':False,'error':'离线模拟提交失败，请重试'})
            else:route.continue_()
        page.route('**/api/course/jobs',reject_post)
        page.get_by_role('button',name='分析课程',exact=True).click()
        expect(page.locator('#start-note')).to_contain_text('离线模拟提交失败')
        expect(page.get_by_label('课程链接与说明',exact=True)).to_have_value(combined)
        expect(page.get_by_role('button',name='添加资料',exact=True)).to_be_enabled()
        self.assertEqual(self.manager.store.recent(),[])
        page.reload()
        expect(page.get_by_label('课程链接与说明',exact=True)).to_have_value(combined)
        expect(page.get_by_label('这份资料用于',exact=True)).to_have_value('requirements')
        expect(page.locator('#reference-list')).to_contain_text('已读取')
        saved=page.evaluate("JSON.parse(sessionStorage.getItem('awe-material-draft'))")
        self.assertEqual(saved['course_input'],combined);self.assertNotIn('course_notes',saved)
        page.unroute('**/api/course/jobs',reject_post)
        page.get_by_role('button',name='分析课程',exact=True).click()
        expect(page.get_by_text('待确认范围和要求',exact=True)).to_be_visible(timeout=15000)
        self.assertEqual(self.model.analyze.call_args.kwargs['requirements'],legacy['course_notes'])
        self.assertEqual(self.model.analyze.call_args.kwargs['references'][0]['purpose'],'requirements')
        expect(page.locator('#url')).to_have_value('')
        expect(page.locator('#reference-list > .reference')).to_have_count(0)
        self.assertEqual(self.errors,[])

    def test_material_links_are_blue_while_native_editing_draft_and_scrolling_stay_intact(self):
        page=self.page;page.goto(self.url+'/')
        input=page.get_by_label('课程链接与说明',exact=True);mirror=page.locator('#material-input-highlight')
        text='【用「时空累计」理解动量、冲量】 https://bili2233.cn/zyOWPAE\n\n只考前半段，说明保持原样。'
        input.fill(text)
        expect(mirror.locator('.material-link')).to_have_text([text.split('\n\n')[0]])
        self.assertEqual(mirror.locator('.material-link').evaluate('n=>getComputedStyle(n).color'),'rgb(35, 81, 165)')
        self.assertEqual(mirror.evaluate('n=>getComputedStyle(n).color'),'rgb(17, 17, 17)')
        expect(mirror).to_have_attribute('aria-hidden','true')
        expect(mirror.locator('a')).to_have_count(0)
        input.press('Control+End');input.press('Backspace')
        expect(input).to_have_value(text[:-1])
        input.press('Control+z');expect(input).to_have_value(text)
        input.press('Control+a')
        self.assertEqual(input.evaluate('n=>n.value.slice(n.selectionStart,n.selectionEnd)'),text)
        page.reload();expect(input).to_have_value(text)
        expect(mirror.locator('.material-link')).to_have_text([text.split('\n\n')[0]])
        for value,blue in [
            ('只复习基础。\n【课程标题】\nhttps://b23.tv/one\n\n后半段不考。','【课程标题】\nhttps://b23.tv/one'),
            ('我的要求 https://b23.tv/one','https://b23.tv/one'),
            ('【课程说明】\n\nhttps://b23.tv/one','https://b23.tv/one'),
            ('【其他要求】 https://example.com/reference','https://example.com/reference')]:
            input.fill(value)
            expect(mirror.locator('.material-link')).to_have_text([blue])
            self.assertEqual(mirror.text_content()[:-1],value)
        input.fill('https://b23.tv/one。\n其他要求 <img src=x onerror=window.inputInjected=true>\nhttps://www.bilibili.com/video/BV1BDKA64E8L/?p=2')
        expect(mirror.locator('.material-link')).to_have_text(['https://b23.tv/one','https://www.bilibili.com/video/BV1BDKA64E8L/?p=2'])
        expect(mirror.locator('img')).to_have_count(0)
        self.assertIsNone(page.evaluate('window.inputInjected'))
        long='\n'.join('第'+str(i)+'行：保持文字与链接对齐 https://b23.tv/offline' for i in range(40))
        input.fill(long)
        for width in (1360,390,360):
            page.set_viewport_size({'width':width,'height':844})
            input.evaluate('n=>{n.scrollTop=n.scrollHeight;n.dispatchEvent(new Event("scroll"))}')
            self.assertEqual(mirror.evaluate('n=>n.scrollTop'),input.evaluate('n=>n.scrollTop'))
            styles=page.evaluate("()=>['#url','#material-input-highlight'].map(s=>{const c=getComputedStyle(document.querySelector(s));return [c.fontFamily,c.fontSize,c.lineHeight,c.padding,c.whiteSpace,c.overflowWrap]})")
            self.assertEqual(styles[0],styles[1])
            self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'),width)
        page.emulate_media(forced_colors='active')
        self.assertEqual(mirror.evaluate('n=>getComputedStyle(n).display'),'none')
        self.assertNotEqual(input.evaluate('n=>getComputedStyle(n).color'),'rgba(0, 0, 0, 0)')
        self.assertEqual(self.errors,[])

    def test_pasting_course_share_adds_two_line_breaks_and_places_caret_for_requirements(self):
        page=self.page;page.goto(self.url+'/')
        input=page.get_by_label('课程链接与说明',exact=True)
        def paste(text):
            input.focus()
            input.evaluate('''(node,text)=>{
                const data=new DataTransfer();data.setData('text/plain',text);
                const event=new ClipboardEvent('paste',{clipboardData:data,bubbles:true,cancelable:true});
                if(node.dispatchEvent(event))document.execCommand('insertText',false,text);
            }''',text)
        share='【动量定理分享】 https://bili2233.cn/offline'
        paste(share)
        expect(input).to_have_value(share+'\n\n')
        self.assertEqual(input.evaluate('n=>n.selectionStart'),len(share)+2)
        expect(page.locator('.material-link')).to_have_text(share)
        input.press('Control+z');expect(input).to_have_value('')
        input.press('Control+y');expect(input).to_have_value(share+'\n\n')
        input.press_sequentially('只考前半段。')
        expected=share+'\n\n只考前半段。'
        expect(input).to_have_value(expected)
        page.reload();expect(input).to_have_value(expected)
        for text,expected in [(share+'\n',share+'\n\n'),(share+'\n\n',share+'\n\n'),
            (share+'\n\n只复习基础。',share+'\n\n只复习基础。'),
            ('普通要求，不是链接。','普通要求，不是链接。'),
            ('https://example.com/reference','https://example.com/reference')]:
            input.fill('');paste(text);expect(input).to_have_value(expected)
        input.fill('这里保留已有要求。');input.evaluate('n=>n.setSelectionRange(0,0)')
        paste(share)
        expect(input).to_have_value(share+'这里保留已有要求。')
        input.fill('\n\n');input.evaluate('n=>n.setSelectionRange(0,0)');paste(share)
        expect(input).to_have_value(share+'\n\n')
        self.assertEqual(input.evaluate('n=>n.selectionStart'),len(share)+2)
        input.fill('字'*(6000-len(share)-1));input.press('Control+End');paste(share)
        self.assertEqual(len(input.input_value()),5999)
        self.assertTrue(input.input_value().endswith(share))
        self.assertEqual(self.manager.store.recent(),[])
        self.assertEqual(self.errors,[])

    def test_local_svg_icons_cover_actions_without_changing_native_controls_or_labels(self):
        from awe.course_web import public_job
        job=self.manager.create(REQUEST,False);base=public_job(job);page=self.page
        snapshot={'job':base};page.route('**/api/course/jobs',lambda route:route.fulfill(json=[snapshot['job']]))
        for state in ('completed','needs_blueprint','needs_login','needs_search_decision','search_paused'):
            with self.subTest(state=state):
                value=copy.deepcopy(base);value['status']=state
                if state in ('needs_search_decision','search_paused'):
                    value.update(search_choice={'revision':'offline','can_continue':True},existing_offer={'can_generate':True,'notice':'离线预览','revision':'offer'})
                snapshot['job']=value;page.goto(self.url+'/')
                expect(page.locator('#jobs .job')).to_be_visible()
                expect(page.locator('h1 svg,h2 svg,h3 svg,h4 svg,summary svg,dt svg,.result-processing-time svg,.status-badge svg')).to_have_count(0)
                self.assertTrue(page.locator('svg.icon').evaluate_all('nodes=>nodes.every(n=>n.closest("button,a"))'))
                self.assertEqual(page.locator('button:not(:has(svg.icon))').count(),0)
                self.assertEqual(page.locator('svg.icon:not([aria-hidden="true"]),svg.icon:not([focusable="false"])').count(),0)
                missing=page.locator('svg.icon use').evaluate_all('nodes=>nodes.map(n=>n.getAttribute("href")).filter(id=>!document.querySelector(id))')
                self.assertEqual(missing,[])
                expect(page.locator('#start')).to_have_text('分析课程')
                expect(page.locator('details[aria-expanded],summary[aria-expanded]')).to_have_count(0)
                expect(page.locator('#login-close svg use')).to_have_attribute('href','#i-x')
                for select in page.locator('select').all():
                    self.assertEqual(select.evaluate('n=>getComputedStyle(n).appearance'),'auto')
                page.set_viewport_size({'width':390,'height':844})
                self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'),390)
        self.assertEqual(self.errors,[])

    def test_completed_processing_duration_is_distinct_from_student_answer_time(self):
        from awe.course_web import public_job
        job=self.manager.create(REQUEST,False)
        base=public_job(job);snapshot={'job':base};page=self.page
        page.route('**/api/course/jobs',lambda route:route.fulfill(json=[snapshot['job']]))
        for seconds,complete,label in [(125,True,'2分5秒'),(3723,True,'1小时2分3秒'),(.4,True,'不足1秒'),(65,False,'1分5秒')]:
            with self.subTest(seconds=seconds,complete=complete):
                snapshot['job']={**base,'processing_seconds':seconds,'processing_time_complete':complete}
                page.goto(self.url+'/')
                row=page.locator('.result-processing-time')
                expect(row.locator('strong')).to_have_text(label)
                expect(row).to_contain_text('本次处理耗时' if complete else '已记录处理耗时')
                expect(row).to_contain_text('不含排队、暂停和等待确认' if complete else '此前处理未计时')
                expect(page.locator('.result-estimate')).to_contain_text('预计作答')
        snapshot['job']=dict(base)
        snapshot['job'].pop('processing_seconds',None);snapshot['job'].pop('processing_time_complete',None)
        page.reload()
        expect(page.locator('.result-processing-time strong')).to_have_text('未记录')
        page.set_viewport_size({'width':390,'height':844})
        self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'),390)
        self.assertEqual(self.errors,[])

    def test_supporting_files_preview_in_page_with_native_dialog_and_original_download(self):
        from awe.course_web import public_job
        job=self.manager.create(REQUEST,False);base=public_job(job);page=self.page
        documents={
            'receipt':('官网导出记录',{'导出方式':'学科网官网组卷下载','本地重新排版':False}),
            'sources_json':('来源数据',[{'题号':1,'平台题号':'12','来源':'<img src=x onerror=window.previewInjected=true>',
                '原题链接':'https://zujuan.xkw.com/13q12.html','无效链接':'javascript:window.previewInjected=true'}]),
            'sources':('题目来源','# 题目来源\n\n离线来源说明。\n\n| 题号 | 原题 |\n|---|---|\n| 1 | [12](https://zujuan.xkw.com/13q12.html) |'),
            'scope':('课程范围',{'title':'离线预览课程','topics':['动量定理'],'summary':'只考已教内容'}),
            'verification':('核验摘要',{'题量':1,'官网组卷导出':True,'说明':'仅用于预览验收'}),
            'precision':('教学匹配说明',{'组卷目标':{'policy':'仅使用已教方法','objectives':[{'id':'o1','title':'动量定理'}]},'说明':'离线匹配说明'})}
        base['downloads'].update({key:'/files/preview/'+key+('.md' if key=='sources' else '.json') for key in documents})
        page.route('**/api/course/jobs',lambda route:route.fulfill(json=[base]))
        state={'fail':False,'invalid':False};calls=[]
        def document(route):
            key=route.request.url.rsplit('/',1)[-1].split('.')[0];calls.append(key)
            if state['fail']:route.fulfill(status=404,body='not found');return
            if state['invalid']:route.fulfill(content_type='application/json',body='not valid json');return
            value=documents[key][1]
            if isinstance(value,str):route.fulfill(content_type='text/markdown; charset=utf-8',body=value)
            else:route.fulfill(json=value)
        page.route('**/files/preview/*',document)
        page.goto(self.url+'/')
        page.get_by_text('来源文件与处理记录',exact=True).click()
        dialog=page.get_by_role('dialog');content=page.locator('#file-preview-content')
        expect(page.locator('.result-extra-files button')).to_have_count(6)
        for key,(title,value) in documents.items():
            with self.subTest(key=key):
                trigger=page.locator('.result-extra-files').get_by_role('button',name=title+' 在线预览 →',exact=True)
                trigger.click();expect(dialog).to_be_visible()
                expect(page.locator('#file-preview-title')).to_have_text(title)
                expect(page.locator('#file-preview-message')).to_be_empty()
                expect(page.locator('#file-preview-download')).to_have_attribute('href','http://'+self.url.split('://')[1]+base['downloads'][key])
                expect(page.get_by_role('button',name='关闭预览',exact=True)).to_be_focused()
                if key=='sources_json':
                    expect(content).to_contain_text(value[0]['来源'])
                    expect(content.locator('img')).to_have_count(0)
                    expect(content.locator('a[href^="javascript:"]')).to_have_count(0)
                    self.assertIsNone(page.evaluate('window.previewInjected'))
                    expect(content.get_by_role('link',name='https://zujuan.xkw.com/13q12.html',exact=True)).to_have_attribute('rel','noopener noreferrer')
                elif key=='sources':
                    expect(content.locator('table tr')).to_have_count(2)
                    expect(content.get_by_role('link',name='12',exact=True)).to_have_attribute('href','https://zujuan.xkw.com/13q12.html')
                elif key=='scope':expect(content).to_contain_text('课程名称')
                elif key=='precision':expect(content).to_contain_text('选题原则')
                page.keyboard.press('Escape');expect(dialog).not_to_be_visible();expect(trigger).to_be_focused()
                self.assertFalse(page.evaluate("document.body.classList.contains('preview-open')"))
        self.assertEqual(calls,list(documents))
        state['fail']=True
        page.locator('.result-extra-files').get_by_role('button',name='核验摘要 在线预览 →',exact=True).click()
        expect(page.locator('#file-preview-message')).to_contain_text('文件暂时无法读取')
        state['fail']=False;dialog.get_by_role('button',name='重新读取',exact=True).click()
        expect(content).to_contain_text('仅用于预览验收')
        page.keyboard.press('Escape');state['invalid']=True
        page.locator('.result-extra-files').get_by_role('button',name='核验摘要 在线预览 →',exact=True).click()
        expect(page.locator('#file-preview-message')).to_contain_text('文件内容暂时无法解析')
        state['invalid']=False;dialog.get_by_role('button',name='重新读取',exact=True).click()
        expect(content).to_contain_text('仅用于预览验收')
        page.set_viewport_size({'width':390,'height':844})
        self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'),390)
        self.assertLessEqual(dialog.bounding_box()['width'],390)
        dialog.get_by_role('button',name='关闭预览',exact=True).click()
        expect(page.get_by_role('link',name='学生卷 Word',exact=True)).to_be_visible()
        self.assertEqual(self.manager.store.get(job['id'])['status'],'completed')
        self.assertEqual(self.errors,[])

    def test_statuses_distinguish_progress_actions_errors_and_completion(self):
        # Only replace API snapshots: no real task is resumed or moved into a running state.
        from awe.course_web import public_job
        job=self.manager.create(REQUEST,False)
        self.assertEqual(job['status'],'completed',job)
        base=public_job(job);page=self.page;snapshot={'jobs':[]}
        page.route('**/api/course/jobs',lambda route:route.fulfill(json=snapshot['jobs']))
        page.add_init_script("sessionStorage.setItem('awe-active-job',JSON.stringify('status-preview'))")
        cases=[('running','active','处理中','当前安排'),
            ('queued','pending','等待运行','当前安排'),
            ('needs_login','attention','需要题库登录或验证','下一步'),
            ('search_paused','paused','已暂停找题','下一步'),
            ('selection_invalid','error','组卷方案需调整或重试','下一步'),
            ('official_export_failed','error','官网下载未完成','下一步'),
            ('completed','success','官网导出完成','下一步')]
        colors=set()
        for status,kind,label,next_label in cases:
            with self.subTest(status=status):
                preview=copy.deepcopy(base)
                preview.update(id='status-preview',status=status,stage='检查现有题目组成的试卷',
                    message='离线状态验收：保留现有题目与已完成进度。',
                    precision_progress={'round':2,'candidates':48,'reviewed':46,'eligible':10,'deficits':{}})
                snapshot['jobs']=[preview,base]
                page.set_viewport_size({'width':1360,'height':1050});page.goto(self.url+'/')
                panel=page.locator('#jobs .job-status')
                expect(panel).to_have_attribute('data-state-kind',kind)
                expect(panel.locator('.status-badge > span:last-child')).to_have_text(label)
                expect(panel.locator('.status-next strong')).to_have_text(next_label)
                expect(panel.locator('svg')).to_have_count(0)
                colors.add(panel.locator('.status-badge').evaluate('node=>getComputedStyle(node).backgroundColor'))
                if status=='running':
                    expect(panel.locator('h4')).to_have_text(preview['stage'])
                    expect(panel.locator('.status-facts')).to_contain_text('48')
                    expect(panel.locator('.status-facts')).to_contain_text('10')
                    expect(panel).not_to_contain_text('%')
                    expect(panel.locator('[role=progressbar]')).to_have_count(0)
                elif status=='queued':
                    expect(panel.locator('h4')).to_have_text('等待开始下一步')
                    expect(panel).not_to_contain_text(preview['stage'])
                elif status=='selection_invalid':
                    expect(panel.locator('.status-next')).to_contain_text('重试当前步骤')
                    retry=page.get_by_role('button',name='重试当前步骤',exact=True)
                    expect(retry).to_be_enabled()
                    self.assertLess(retry.bounding_box()['y'],page.locator('#job-details-section').bounding_box()['y'])
                elif status=='official_export_failed':
                    expect(page.get_by_role('button',name='重试下载',exact=True)).to_be_enabled()
                elif status=='completed':
                    expect(page.get_by_role('link',name='学生卷 Word',exact=True)).to_be_visible()
                expect(page.locator('#history .history-row[data-job="'+base['id']+'"] .status-badge')).to_have_attribute('data-state-kind','success')
                page.set_viewport_size({'width':390,'height':844})
                self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'),390)
                self.assertTrue(panel.locator('.status-next').is_visible())
        self.assertEqual(len(colors),6)
        # Long error messages stay available in a native disclosure without filling the card.
        preview.update(status='failed',message='这是离线长提示，需要保留完整内容。'*30)
        snapshot['jobs']=[preview];page.reload()
        panel=page.locator('#jobs .job-status')
        self.assertLess(len(panel.locator('.status-description').inner_text()),200)
        panel.get_by_text('查看完整提示',exact=True).click()
        expect(panel.locator('details p')).to_have_text(preview['message'])
        self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'),390)
        self.assertEqual(self.manager.store.get(job['id'])['status'],'completed')
        self.assertEqual(self.errors,[])

    def test_native_accordion_groups_keyboard_navigation_and_reduced_motion(self):
        job=self.manager.create(REQUEST,False)
        self.assertEqual(job['status'],'completed',job)
        report=copy.deepcopy(job['precision_report'])
        report['existing_generation']={'count':1,'requested_count':1,'coverage_changes':[],
            'notice':'离线界面验收：保留现有题目，展开查看排除说明。',
            'excluded_questions':{'101':'离线原因甲：需要未教方法。','102':'离线原因乙：思维情境重复。'}}
        self.manager.store.update(job['id'],precision_report=report)
        page=self.page;page.goto(self.url+'/')
        main=page.locator('.result-supporting > details')
        expect(main).to_have_count(2)
        evidence=main.nth(0);record=main.nth(1)
        self.assertTrue(evidence.get_attribute('name'))
        self.assertEqual(evidence.get_attribute('name'),record.get_attribute('name'))
        evidence.locator(':scope > summary').focus();page.keyboard.press('Enter')
        expect(evidence).to_have_js_property('open',True)
        marker=evidence.locator(':scope > summary')
        self.assertEqual(marker.evaluate('node=>getComputedStyle(node).listStyleType'),'none')
        self.assertEqual(marker.evaluate("node=>getComputedStyle(node,'::marker').content"),'""')
        self.assertEqual(marker.evaluate("node=>getComputedStyle(node,'::after').content"),'""')
        expect(marker.locator('svg')).to_have_count(0)
        children=evidence.locator(':scope > details[name]')
        page.keyboard.press('Tab')
        expect(children.nth(0).locator(':scope > summary')).to_be_focused()
        page.keyboard.press('Space');expect(children.nth(0)).to_have_js_property('open',True)
        children.nth(1).locator(':scope > summary').focus();page.keyboard.press('Enter')
        expect(children.nth(1)).to_have_js_property('open',True)
        expect(children.nth(0)).to_have_js_property('open',False)
        expect(evidence).to_have_js_property('open',True)
        record.locator(':scope > summary').focus();page.keyboard.press('Space')
        expect(record).to_have_js_property('open',True);expect(evidence).to_have_js_property('open',False)
        if page.evaluate("CSS.supports('interpolate-size','allow-keywords') && CSS.supports('selector(details::details-content)')"):
            self.assertEqual(record.evaluate("node=>getComputedStyle(node,'::details-content').animationName"),'accordion-reveal')
        page.keyboard.press('Enter');expect(record).to_have_js_property('open',False)
        page.keyboard.press('Shift+Tab')
        expect(evidence.locator(':scope > summary')).to_be_focused()
        clone=page.get_by_role('button',name='用本课重新组卷',exact=True)
        expect(clone).to_be_visible()
        clone.focus();expect(clone).to_be_focused()
        page.get_by_text('查看出卷调整说明',exact=True).click()
        page.get_by_text('查看剔除题目及原因（2道）',exact=True).click()
        reasons=page.locator('.accordion-list > details')
        reasons.nth(0).locator(':scope > summary').focus();page.keyboard.press('Enter')
        expect(page.get_by_text('离线原因甲：需要未教方法。',exact=True)).to_be_visible()
        reasons.nth(1).locator(':scope > summary').focus();page.keyboard.press('Space')
        expect(reasons.nth(0)).to_have_js_property('open',False)
        expect(reasons.nth(1)).to_have_js_property('open',True)
        expect(page.locator('.accordion-list')).to_have_js_property('open',True)
        expect(page.get_by_text('离线原因甲：需要未教方法。',exact=True)).not_to_be_visible()
        expect(page.get_by_text('离线原因乙：思维情境重复。',exact=True)).to_be_visible()
        expect(page.locator('details[aria-expanded], details > summary[aria-expanded]')).to_have_count(0)
        page.emulate_media(reduced_motion='reduce')
        self.assertEqual(reasons.nth(1).evaluate("node=>getComputedStyle(node,'::details-content').animationName"),'none')
        self.assertEqual(self.errors,[])

    def test_completed_evidence_has_grouped_sections_and_independent_nested_details(self):
        from awe.course_web import public_job
        job=self.manager.create(REQUEST,False);preview=public_job(job);page=self.page
        preview['precision_progress']={'candidates':48,'reviewed':46,'eligible':10,'deficits':{'o1':3}}
        diagnostic={'same_topic':40,'uncertain_topic':2,'deferred_topic':6,'source_read_failed':1,'pending':1,
            'rejection_counts':{'unlearned_method':3,'unreadable':1}}
        preview['precision_progress']['diagnostics']=diagnostic
        preview['precision_report']['diagnostics']=diagnostic
        preview['generated_count']=2
        second=copy.deepcopy(preview['blueprint']['objectives'][0]);second.update(id='o2',title='第二个已教考点')
        preview['blueprint']['objectives'].append(second)
        first=preview['precision_report']['question_checks'][0]
        first.update(taught_solution_path=[{'step':'离线课堂论证：用已教方法核对本题'}],solved_answer='A')
        preview['precision_report']['question_checks'].append({**first,'id':'13','reason':'离线第二题选用理由',
            'official_solution_path':[{'step':'离线完整官方路径：按已教动量定理确定唯一作答'}]})
        page.route('**/api/course/jobs',lambda route:route.fulfill(json=[preview]))
        page.goto(self.url+'/');page.get_by_text('课程与选题依据',exact=True).click()
        parent=page.locator('.completed-evidence')
        expect(parent.locator('.evidence-metrics dt')).to_have_text(['候选原题','已核对','初步适配','最终入卷'])
        expect(parent.locator('.evidence-metrics strong')).to_have_text(['48','46','10','2'])
        sections=parent.locator(':scope > .evidence-section')
        expect(sections.locator(':scope > summary > .evidence-title')).to_have_text(['课程范围与要求','组卷方案','检索记录','核验结果'])
        expect(parent.locator(':scope > p')).to_have_count(0)
        expect(parent.locator(':scope > details[open]')).to_have_count(0)
        sections.nth(0).locator(':scope > summary').click()
        sections.nth(0).get_by_text('画面与讲解处理',exact=True).click()
        expect(sections.nth(0).locator('.material-review')).to_contain_text('仅经过本地OCR')
        sections.nth(1).locator(':scope > summary').focus();page.keyboard.press('Enter')
        goals=sections.nth(1).locator(':scope > .evidence-body > .evidence-item')
        expect(goals).to_have_count(2)
        goals.nth(0).locator(':scope > summary').focus();page.keyboard.press('Space')
        goals.nth(1).locator(':scope > summary').focus();page.keyboard.press('Enter')
        expect(goals.nth(0)).to_have_js_property('open',False)
        expect(goals.nth(1)).to_have_js_property('open',True)
        expect(sections.nth(1)).to_have_js_property('open',True)
        expect(parent).to_have_js_property('open',True)
        sections.nth(2).locator(':scope > summary').click()
        expect(sections.nth(1)).to_have_js_property('open',False)
        expect(sections.nth(2).locator('.evidence-history')).to_contain_text('停止找题时的原方案缺口')
        expect(sections.nth(2).locator('.evidence-history')).to_contain_text('当时还缺3题')
        expect(sections.nth(2)).to_contain_text('原题读取失败 1题')
        expect(sections.nth(2)).to_contain_text('需要未教方法 3题')
        expect(sections.nth(2)).to_contain_text('读取失败和信息不足不等于题目不适配')
        sections.nth(3).locator(':scope > summary').click()
        questions=sections.nth(3).locator(':scope > .evidence-body > .evidence-item')
        expect(questions).to_have_count(2)
        questions.nth(0).locator(':scope > summary').click()
        expect(questions.nth(0)).to_contain_text('课堂方法适配论证（程序分析）')
        expect(questions.nth(0)).to_contain_text('核对官方答案：A')
        questions.nth(1).locator(':scope > summary').click()
        expect(questions.nth(0)).to_have_js_property('open',False)
        expect(questions.nth(1)).to_have_js_property('open',True)
        expect(questions.nth(1)).to_contain_text('离线第二题选用理由')
        expect(questions.nth(1)).to_contain_text('官方解析依据')
        expect(questions.nth(1)).to_contain_text('按已教动量定理确定唯一作答')
        expect(page.locator('details[aria-expanded],summary[aria-expanded]')).to_have_count(0)
        for width in (360,390,768,1360):
            page.set_viewport_size({'width':width,'height':844})
            self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'),width)
        self.assertEqual(self.errors,[])

    def test_bilibili_login_recovery_stays_on_the_only_page_and_does_not_restart_task(self):
        self.extractor.side_effect=NeedAction('needs_bili_login','离线验收：课程需要B站登录')
        job=self.manager.create({'workflow':'guided','url':REQUEST['url'],'submission_id':'e'*32},False)
        self.assertEqual(job['status'],'needs_bili_login')
        page=self.page;state={'saved':False,'polls':0}
        page.route('**/api/course/bilibili',lambda route:route.fulfill(json={'has_cookie':state['saved']}))
        page.route('**/api/course/bilibili/qr/start',lambda route:route.fulfill(json={
            'ok':True,'key':'f'*32,'expires_in':180,
            'qr':'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j3xoAAAAASUVORK5CYII='}))
        def poll(route):
            state['polls']+=1;state['saved']=state['polls']>=2
            route.fulfill(json={'ok':True,'state':'ok' if state['saved'] else 'scanned',
                'message':'B站登录信息已保存，可重试当前步骤。' if state['saved'] else '已扫码，请在手机上确认登录。'})
        page.route('**/api/course/bilibili/qr/poll',poll)
        page.goto(self.url+'/')
        expect(page.locator('#bili-start')).not_to_be_visible()
        page.get_by_role('button',name='登录B站',exact=True).click()
        expect(page.locator('#bili-start')).to_be_focused()
        page.locator('#bili-start').click()
        expect(page.get_by_alt_text('B站登录二维码',exact=True)).to_be_visible()
        expect(page.locator('#bili-note')).to_contain_text('已扫码',timeout=10000)
        expect(page.locator('#bili-note')).to_contain_text('登录信息已保存',timeout=10000)
        expect(page.get_by_alt_text('B站登录二维码',exact=True)).not_to_be_visible()
        expect(page.locator('#bili-state')).to_contain_text('已保存B站登录信息')
        self.assertEqual(page.url,self.url+'/')
        self.assertEqual(self.manager.store.get(job['id'])['status'],'needs_bili_login')
        self.assertEqual(self.extractor.call_count,1);self.assertEqual(self.errors,[])

    def test_shortage_choice_pause_reload_and_one_more_round(self):
        self.bank.search_page=Mock(return_value={'questions':[],'next_url':'https://zujuan.xkw.com/gzwl/zsd42421/d2p2/'})
        job=self.manager.create({'workflow':'guided','url':REQUEST['url'],'submission_id':'b'*32},False)
        job=configure(self.manager,job['id'],{'scope_topics':['动量定理'],'count':1,'question_types':['单选题'],
            'time_limit':False},job['settings_revision'],False)
        self.manager.approve_blueprint(job['id'],{'objectives':[{'id':'o1','target_count':1,
            'question_types':['单选题'],'focus':'方向判断'}]},job['blueprint_key'],False)
        page=self.page;page.goto(self.url+'/course')
        expect(page.get_by_text('是否继续找题？',exact=True)).to_be_visible()
        expect(page.get_by_text('待选择是否继续找题',exact=True)).to_be_visible()
        expect(page.get_by_role('button',name='继续找题',exact=True)).to_be_enabled()
        expect(page.get_by_role('button',name='用现有题目生成',exact=True)).to_be_disabled()
        expect(page.get_by_role('button',name='重试当前步骤',exact=True)).to_have_count(0)
        before=self.bank.search_page.call_count
        page.get_by_role('button',name='暂不继续',exact=True).click()
        expect(page.get_by_text('已暂停找题',exact=True)).to_be_visible()
        page.reload()
        expect(page.get_by_text('已暂停找题',exact=True)).to_be_visible()
        expect(page.get_by_role('button',name='暂不继续',exact=True)).not_to_be_visible()
        self.assertEqual(self.bank.search_page.call_count,before)
        page.get_by_role('button',name='继续找题',exact=True).click()
        expect(page.get_by_text('待选择是否继续找题',exact=True)).to_be_visible(timeout=15000)
        self.assertEqual(self.manager.store.get(job['id'])['search_rounds_completed'],2)
        self.assertEqual({call.args[2] for call in self.bank.search_page.call_args_list[before:]},{2})
        expect(page.get_by_role('button',name='暂不继续',exact=True)).to_be_visible()
        self.assertEqual(self.extractor.call_count,1);self.assertEqual(self.errors,[])
        page.screenshot(path=str(Path(__file__).resolve().parent.parent/'.buildlogs'/'workflow-search-choice.png'),full_page=True)

    def test_paused_task_shows_generation_preview_and_exports_existing_questions(self):
        def blueprint(analysis,sources,request,references):
            value=copy.deepcopy(BLUEPRINT);value['objectives'][0]['target_count']=request.count;return value
        self.model.blueprint=Mock(side_effect=blueprint)
        job=self.manager.create({'workflow':'guided','url':REQUEST['url'],'submission_id':'d'*32},False)
        job=configure(self.manager,job['id'],{'scope_topics':['动量定理'],'count':2,'question_types':['单选题'],
            'time_limit':False},job['settings_revision'],False)
        job=self.manager.approve_blueprint(job['id'],{'objectives':[{'id':'o1','target_count':2,
            'question_types':['单选题'],'focus':'方向判断'}]},job['blueprint_key'],False)
        self.assertEqual(job['status'],'needs_search_decision',job)
        page=self.page;page.goto(self.url+'/course')
        expect(page.get_by_role('button',name='用现有题目生成',exact=True)).to_be_enabled()
        expect(page.locator('.search-choice')).to_contain_text('生成1题（原定2题）')
        page.get_by_role('button',name='暂不继续',exact=True).click()
        expect(page.get_by_text('已暂停找题',exact=True)).to_be_visible()
        page.reload()
        expect(page.get_by_role('button',name='用现有题目生成',exact=True)).to_be_enabled()
        before=list(self.bank.pages)
        page.screenshot(path=str(Path(__file__).resolve().parent.parent/'.buildlogs'/'workflow-existing-preview.png'),full_page=True)
        page.get_by_role('button',name='用现有题目生成',exact=True).click()
        expect(page.get_by_text('官网导出完成',exact=True)).to_be_visible(timeout=15000)
        expect(page.get_by_role('link',name='学生卷 Word',exact=True)).to_be_visible()
        expect(page.locator('.result-adjustment')).to_contain_text('原定2题，实际生成1题')
        expect(page.locator('.result-metrics')).to_contain_text('不限时长')
        completed=self.manager.store.get(job['id'])
        expect(page.get_by_text(completed['message'],exact=True)).not_to_be_visible()
        self.assertLess(page.locator('.result-primary-downloads').bounding_box()['y'],page.locator('.result-adjustment').bounding_box()['y'])
        page.get_by_text('查看考点调整（1项）',exact=True).click()
        expect(page.locator('.result-coverage')).to_contain_text('单过程平均作用力')
        expect(page.locator('.result-coverage')).to_contain_text('2题')
        expect(page.locator('.result-coverage')).to_contain_text('1题')
        page.get_by_text('查看考点调整（1项）',exact=True).click()
        output=Path(__file__).resolve().parent.parent/'.buildlogs'
        page.screenshot(path=str(output/'workflow-result-desktop.png'),full_page=True)
        page.set_viewport_size({'width':390,'height':844})
        self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'),390)
        expect(page.get_by_role('link',name='学生卷 Word',exact=True)).to_be_visible()
        page.screenshot(path=str(output/'workflow-result-mobile.png'),full_page=True)
        self.assertEqual(self.bank.pages,before);self.assertEqual(self.model.calls['assemble'],0)
        self.assertEqual(self.extractor.call_count,1);self.assertEqual(self.errors,[])


if __name__=='__main__':unittest.main()
