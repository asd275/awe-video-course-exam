"""真实 Chrome 的高频、乱序与故障注入；所有写入均落在临时隔离目录。"""
import json
import random
import unittest
from concurrent.futures import ThreadPoolExecutor
import requests
from playwright.sync_api import expect
import test_course_workflow_browser as workflow
from awe.course_web import public_job
from awe.course_workflow import configure
from test_course_jobs import REQUEST


class InteractionStressTests(unittest.TestCase):
    def setUp(self):workflow.GuidedBrowserTests.setUp(self)
    def tearDown(self):workflow.GuidedBrowserTests.tearDown(self)

    def completed(self):
        job=self.manager.create(REQUEST,False)
        self.page.goto(self.url+'/')
        expect(self.page.locator('#clone-course')).to_be_visible()
        return job

    def setup_job(self):
        job=self.manager.create({'workflow':'guided','url':REQUEST['url'],'submission_id':'a'*32},False)
        self.page.goto(self.url+'/')
        expect(self.page.locator('[data-setup-form]')).to_be_visible()
        return job

    def test_slow_poll_cannot_overwrite_the_task_created_by_clone(self):
        job=self.completed();page=self.page;old=[public_job(job)];pending=[]
        page.route('**/api/course/jobs',lambda r:pending.append(r) if r.request.method=='GET' and not pending else r.continue_())
        page.evaluate('void jobs()')
        with page.expect_response('**/api/course/clone'):page.locator('#clone-course').click()
        page.wait_for_function('activeJob!=='+json.dumps(job['id']))
        new_id=page.evaluate('activeJob')
        self.assertTrue(pending)
        # The poll began before the clone existed. Deliver that old snapshot last.
        first=pending[0];first.fulfill(json=old)
        expect(page.locator('#jobs > article')).to_have_attribute('data-job',new_id,timeout=1500)
        expect(page.locator('#workspace-stage')).to_contain_text('确认范围与试卷要求')
        self.assertEqual(len(self.manager.store.recent()),2)
        self.assertEqual(self.errors,[])

    def test_empty_scope_stays_empty_across_reload(self):
        self.setup_job();page=self.page
        page.get_by_label('动量定理',exact=True).uncheck();page.get_by_label('拓展内容',exact=True).uncheck()
        page.reload()
        expect(page.get_by_label('动量定理',exact=True)).not_to_be_checked()
        expect(page.get_by_label('拓展内容',exact=True)).not_to_be_checked()
        page.get_by_role('button',name='确认要求，开始组卷',exact=True).click()
        expect(page.locator('[data-setup-form]')).to_contain_text('至少选择一个知识点')
        self.assertEqual(self.errors,[])

    def test_unlimited_time_does_not_validate_the_hidden_invalid_minutes(self):
        self.setup_job();page=self.page
        page.locator('.exam-options > summary').click()
        limited=page.get_by_label('限制整卷作答时长',exact=True)
        limited.check();page.get_by_label('最长用时（分钟）',exact=True).fill('0');limited.uncheck()
        page.get_by_label('题数',exact=True).fill('1')
        page.locator('.exam-options').evaluate('(node)=>node.open=true')
        page.get_by_label('先查看并调整详细方案',exact=True).check()
        page.get_by_role('button',name='确认要求，开始组卷',exact=True).click()
        expect(page.locator('[data-blueprint-form]')).to_be_visible(timeout=15000)
        self.assertFalse(self.bank.pages)

    def test_model_enter_submit_and_save_clear_are_one_pending_operation(self):
        page=self.page;page.goto(self.url+'/');pending=[]
        page.locator('#prepare-model').click()
        page.route('**/api/course/settings',lambda r:pending.append(r) if r.request.method=='POST' else r.continue_())
        page.evaluate("document.querySelector('#model-form').requestSubmit()")
        expect(page.locator('#clear-key')).to_be_disabled(timeout=1000)
        expect(page.locator('#model')).to_be_disabled()
        self.assertEqual(len(pending),1)
        pending.pop().fulfill(status=503,json={'error':'离线验收：模型保存失败'})
        expect(page.locator('#model')).to_be_enabled()
        expect(page.locator('#model-note')).to_contain_text('模型保存失败')
        self.assertEqual(self.errors,[])

    def test_late_clone_response_respects_more_recent_navigation(self):
        self.completed();page=self.page;pending=[]
        def clone(route):pending.append((route,route.fetch()))
        page.route('**/api/course/clone',clone)
        page.locator('#clone-course').click();page.locator('#new-course').click()
        draft=REQUEST['url']+'\n\n我现在要写新的课程'
        page.locator('#url').fill(draft)
        pending[0][0].fulfill(response=pending[0][1])
        page.wait_for_function('!document.querySelector("#clone-course").disabled')
        expect(page.locator('#materials-section')).to_be_visible()
        expect(page.locator('#url')).to_have_value(draft)
        self.assertEqual(len(self.manager.store.recent()),2)

    def test_login_close_cannot_repeat_or_claim_account_authentication(self):
        page=self.page;state={'status':'closed','opens':0,'closes':0}
        def login(route):
            if route.request.method=='POST':state['opens']+=1;state['status']='ready'
            route.fulfill(json={'status':state['status'],'message':'离线登录窗口状态'})
        def close(route):
            state['closes']+=1;state['status']='closed'
            route.fulfill(json={'status':'closed','message':'离线窗口已关闭'})
        page.route('**/api/course/login',login);page.route('**/api/course/login/close',close)
        page.goto(self.url+'/')
        expect(page.locator('#login-close')).to_be_disabled()
        page.locator('#login').click()
        expect(page.locator('#login-close')).to_be_enabled(timeout=1000)
        page.locator('#login-close').click()
        expect(page.locator('#login-close')).to_be_disabled(timeout=500)
        expect(page.locator('#bank-readiness')).to_have_text('待取题核验')
        self.assertEqual((state['opens'],state['closes']),(1,1))
        self.assertEqual(self.errors,[])

    def test_lost_create_response_and_100_repeated_submits_create_one_task(self):
        page=self.page;page.goto(self.url+'/');submitted=[]
        def create(route):
            submitted.append(route.request.post_data_json)
            if len(submitted)==1:
                route.fetch();route.abort('failed')
            else:route.continue_()
        page.route('**/api/course/jobs',lambda r:create(r) if r.request.method=='POST' else r.continue_())
        page.locator('#url').fill(REQUEST['url']+'\n\n丢失响应后仍保留这份材料')
        page.locator('#start').click()
        expect(page.locator('#start-note')).to_contain_text('无法连接本地服务')
        expect(page.locator('#url')).to_have_value(REQUEST['url']+'\n\n丢失响应后仍保留这份材料')
        page.evaluate("for(let i=0;i<100;i++)document.querySelector('#course-form').requestSubmit()")
        expect(page.locator('[data-setup-form]')).to_be_visible(timeout=5000)
        self.assertEqual(len(submitted),2)
        self.assertEqual(submitted[0]['submission_id'],submitted[1]['submission_id'])
        self.assertEqual(len(self.manager.store.recent()),1)
        self.assertEqual(self.extractor.call_count,1)
        self.assertFalse(self.bank.pages)

    def test_80_concurrent_repeated_http_creates_are_idempotent(self):
        body={'workflow':'guided','course_input':REQUEST['url'],'submission_id':'e'*32}
        def submit(_):
            response=requests.post(self.url+'/api/course/jobs',json=body,headers={'Origin':self.url},timeout=10)
            return response.status_code,response.json()
        with ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(submit,range(80)))
        self.assertTrue(all(status in (200,409) for status,_ in results),results)
        identities={data['id'] for status,data in results if status==200}
        self.assertEqual(len(identities),1)
        self.manager.close()
        self.assertEqual(len(self.manager.store.recent()),1)
        self.assertEqual(self.extractor.call_count,1)
        self.assertFalse(self.bank.pages)

    def test_80_concurrent_settings_submits_accept_the_revision_once(self):
        job=self.setup_job()
        body={'id':job['id'],'revision':job['settings_revision'],
              'settings':{'scope_topics':['动量定理'],'count':1,'time_limit':False}}
        def submit(_):
            r=requests.post(self.url+'/api/course/configure',json=body,headers={'Origin':self.url},timeout=10)
            return r.status_code
        with ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(submit,range(80)))
        self.assertEqual(results.count(200),1,results)
        self.assertEqual(results.count(409),79,results)
        self.manager.close()
        self.assertEqual(self.manager.store.get(job['id'])['status'],'needs_blueprint')
        self.assertEqual(self.model.calls['plan'],1)
        self.assertEqual(self.extractor.call_count,1)
        self.assertFalse(self.bank.pages)

    def test_empty_background_poll_does_not_count_as_user_navigation_during_create(self):
        page=self.page;page.goto(self.url+'/');pending=[];state={'empty':True}
        def create(route):pending.append(route)
        page.route('**/api/course/jobs',lambda r:create(r) if r.request.method=='POST' else r.fulfill(json=[]) if state['empty'] else r.continue_())
        page.locator('#url').fill(REQUEST['url']);page.locator('#start').click()
        page.evaluate('jobs()')
        state['empty']=False;pending[0].fulfill(response=pending[0].fetch())
        expect(page.locator('[data-setup-form]')).to_be_visible(timeout=5000)
        self.assertEqual(len(self.manager.store.recent()),1)

    def test_invalid_fields_and_failed_attachments_recover(self):
        self.setup_job();page=self.page;calls=[]
        page.on('request',lambda r:calls.append(r.url) if r.method=='POST' and r.url.endswith('/configure') else None)
        count=page.get_by_label('题数',exact=True)
        for value in ('0','61','-1','1.5',''):
            count.fill(value);page.get_by_role('button',name='确认要求，开始组卷',exact=True).click()
            self.assertFalse(count.evaluate('(n)=>n.checkValidity()'))
        self.assertEqual(calls,[])
        page.locator('#new-course').click()
        page.locator('#references').set_input_files({'name':'空文件.txt','mimeType':'text/plain','buffer':b''})
        expect(page.locator('#reference-list')).to_contain_text('大于0字节')
        expect(page.locator('#start')).to_be_disabled()
        page.get_by_role('button',name='移除',exact=True).click()
        expect(page.locator('#start')).to_be_enabled()
        page.locator('#references').set_input_files([{'name':f'{i}.txt','mimeType':'text/plain','buffer':b'offline'} for i in range(6)])
        expect(page.locator('#references-note')).to_contain_text('最多选择5份')
        expect(page.locator('#reference-list > .reference')).to_have_count(0)
        self.assertEqual(self.errors,[])

    def test_poll_preserves_the_users_native_material_disclosure_choice(self):
        page=self.page;page.goto(self.url+'/')
        page.locator('#materials-panel > summary').click()
        expect(page.locator('#materials-panel')).to_have_js_property('open',False)
        page.evaluate('jobs()')
        expect(page.locator('#materials-panel')).to_have_js_property('open',False)

    def test_history_keyboard_focus_is_not_stolen_by_polling(self):
        self.manager.create(REQUEST,False);self.completed();page=self.page
        page.locator('#back-to-history').click()
        target=page.locator('#history button').first;target.focus()
        page.evaluate('jobs()')
        expect(target).to_be_focused(timeout=1000)
        page.keyboard.press('Enter')
        expect(page.locator('#jobs-section')).to_be_focused()

    def test_requirements_cannot_change_while_submission_is_pending(self):
        self.setup_job();page=self.page;pending=[]
        page.route('**/api/course/configure',lambda r:pending.append(r))
        page.get_by_role('button',name='确认要求，开始组卷',exact=True).click()
        expect(page.get_by_label('题数',exact=True)).to_be_disabled(timeout=1000)
        expect(page.get_by_label('其他选题要求（可选）',exact=True)).to_be_disabled()
        self.assertEqual(len(pending),1)
        pending.pop().fulfill(status=503,json={'error':'离线验收：服务暂不可用'})
        expect(page.get_by_label('题数',exact=True)).to_be_enabled()
        expect(page.locator('[data-setup-form]')).to_contain_text('服务暂不可用')

    def test_plan_cannot_be_submitted_again_by_editing_during_request(self):
        job=self.manager.create({'workflow':'guided','url':REQUEST['url'],'submission_id':'b'*32},False)
        configure(self.manager,job['id'],{'scope_topics':['动量定理'],'count':1,'time_limit':False},job['settings_revision'],False)
        page=self.page;page.goto(self.url+'/');pending=[]
        page.route('**/api/course/blueprint',lambda r:pending.append(r))
        page.get_by_role('button',name='确认方案，开始找题',exact=True).click()
        expect(page.get_by_label('分配题量',exact=True)).to_be_disabled(timeout=1000)
        expect(page.get_by_label('选题侧重（可选）',exact=True)).to_be_disabled()
        page.evaluate("for(let i=0;i<100;i++)document.querySelector('[data-blueprint-form]').requestSubmit()")
        self.assertEqual(len(pending),1)
        pending.pop().fulfill(status=503,json={'error':'离线验收：失败后可继续修改'})
        expect(page.get_by_label('分配题量',exact=True)).to_be_enabled()
        expect(page.get_by_role('button',name='确认方案，开始找题',exact=True)).to_be_enabled()
        self.assertEqual(self.bank.pages,[])

    def test_failed_clone_is_visible_after_switching_to_materials(self):
        self.completed();page=self.page;pending=[]
        page.route('**/api/course/clone',lambda r:pending.append(r))
        page.locator('#clone-course').click();page.locator('#new-course').click()
        page.locator('#url').fill(REQUEST['url']+'\n\n保留这份草稿')
        pending.pop().fulfill(status=503,json={'error':'离线验收：另组失败，请重试'})
        expect(page.get_by_text('离线验收：另组失败，请重试',exact=True)).to_be_visible(timeout=1000)
        self.assertIn('保留这份草稿',page.locator('#url').input_value())

    def test_search_choice_locks_adjustments_and_reports_failure_after_navigation(self):
        job=self.manager.create(REQUEST,False);snapshot=public_job(job);page=self.page;pending=[]
        snapshot.update(status='needs_search_decision',search_choice={'revision':'offline','can_continue':True},
                        existing_offer={'can_generate':True,'notice':'离线选题','revision':'offer'})
        page.route('**/api/course/jobs',lambda r:r.fulfill(json=[snapshot]))
        page.route('**/api/course/search-decision',lambda r:pending.append(r))
        page.goto(self.url+'/')
        page.get_by_role('button',name='继续找题',exact=True).click()
        expect(page.get_by_role('button',name='调整范围和试卷要求',exact=True)).to_be_disabled()
        expect(page.get_by_role('button',name='用现有题目生成',exact=True)).to_be_disabled()
        page.locator('#new-course').click()
        pending[0].fulfill(status=503,json={'error':'离线验收：找题选择未保存'})
        expect(page.locator('#workspace-note')).to_have_text('离线验收：找题选择未保存')
        expect(page.locator('#workspace-note')).to_be_visible()
        page.locator('#return-job').click()
        expect(page.get_by_role('button',name='调整范围和试卷要求',exact=True)).to_be_enabled()
        self.assertEqual(self.errors,[])

    def test_corrupted_saved_form_stage_cannot_hide_both_steps(self):
        job=self.manager.create({'workflow':'guided','url':REQUEST['url'],'submission_id':'c'*32},False)
        saved={'revision':job['settings_revision'],'stage':99,'scope_topics':['动量定理']}
        self.page.add_init_script('sessionStorage.setItem('+json.dumps('awe-setup-'+job['id'])+','+json.dumps(json.dumps(saved))+')')
        self.page.goto(self.url+'/')
        expect(self.page.get_by_role('button',name='确认要求，开始组卷',exact=True)).to_be_visible(timeout=1000)
        self.assertEqual(self.errors,[])

    def test_400_seeded_actions_keep_drafts_task_identity_and_native_controls(self):
        jobs=[self.manager.create(REQUEST,False) for _ in range(3)]
        page=self.page;page.goto(self.url+'/');rng=random.Random(20261205)
        expected_draft='';view='job';operations={}
        for index in range(400):
            choice=rng.choice(['new','return','edit','history','poll','reload','help','details','resize'])
            operations[choice]=operations.get(choice,0)+1
            if choice=='new' and view=='job':page.locator('#new-course').click();view='materials'
            elif choice=='return' and view=='materials':page.locator('#return-job').click();view='job'
            elif choice=='edit' and view=='materials':
                expected_draft=REQUEST['url']+'\n\n第'+str(index)+'轮，保留我的要求 <svg onload=alert(1)>'
                page.locator('#url').fill(expected_draft)
            elif choice=='history':
                page.locator('#back-to-history').click()
                page.locator('#history button').nth(rng.randrange(2)).click();view='job'
            elif choice=='poll':page.evaluate('jobs()')
            elif choice=='reload':page.reload()
            elif choice=='help':page.locator('#open-help').click();page.keyboard.press('Escape')
            elif choice=='details' and view=='job':
                page.locator('#job-details .result-supporting > details > summary').nth(rng.randrange(2)).click()
            elif choice=='resize':page.set_viewport_size({'width':rng.choice([360,390,768,1360]),'height':844})
            expect(page.locator('#materials-section')).to_be_visible() if view=='materials' else expect(page.locator('#jobs-section')).to_be_visible()
            self.assertEqual(page.locator('#url').input_value(),expected_draft,(index,choice))
            expect(page.locator('#jobs > article')).to_have_attribute('data-job',page.evaluate('activeJob'))
            self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'),page.viewport_size['width'])
            self.assertFalse(page.evaluate("document.body.classList.contains('help-open')"))
            self.assertEqual(self.errors,[],(index,choice))
        self.assertEqual(len(self.manager.store.recent()),3)
        print('Seeded browser stress:',operations)


if __name__=='__main__':unittest.main()
