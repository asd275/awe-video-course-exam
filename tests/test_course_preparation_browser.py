"""准备区按真实决策验收：设置只负责配置，登录直接操作专用窗口。"""
import unittest
from playwright.sync_api import expect
import test_course_workflow_browser as workflow
from test_course_jobs import REQUEST


class PreparationBrowserTests(unittest.TestCase):
    def setUp(self):workflow.GuidedBrowserTests.setUp(self)
    def tearDown(self):workflow.GuidedBrowserTests.tearDown(self)

    def test_connected_assistant_setup_link_is_consumed_without_opening_dialog_on_reload(self):
        page=self.page;posts=[];page.on('request',lambda request:posts.append(request.url) if request.method=='POST' else None)
        page.route('**/api/course/login',lambda route:route.fulfill(json={'mode':'assistant','status':'ready','message':'组卷助手已连接'}))
        page.goto(self.url+'/?setup=chrome&keep=1#materials-section')
        expect(page.locator('#bank-readiness')).to_have_text('组卷助手已连接')
        expect(page.locator('#browser-panel')).not_to_be_visible()
        self.assertEqual(page.url,self.url+'/?keep=1#materials-section')
        page.reload();expect(page.locator('#bank-readiness')).to_have_text('组卷助手已连接')
        expect(page.locator('#browser-panel')).not_to_be_visible()
        page.locator('#login').click();expect(page.locator('#browser-panel')).to_be_visible()
        self.assertEqual(posts,[]);self.assertEqual(self.errors,[])

    def test_disconnected_setup_link_opens_once_and_refresh_keeps_it_closed(self):
        page=self.page;posts=[];page.on('request',lambda request:posts.append(request.url) if request.method=='POST' else None)
        page.route('**/api/course/login',lambda route:route.fulfill(json={'mode':'assistant','status':'closed','message':'组卷助手尚未连接'}))
        page.goto(self.url+'/?setup=chrome')
        expect(page.locator('#browser-panel')).to_be_visible();self.assertEqual(page.url,self.url+'/')
        page.locator('#close-browser-panel').click();page.reload()
        expect(page.locator('#bank-readiness')).to_have_text('待取题核验')
        expect(page.locator('#browser-panel')).not_to_be_visible()
        page.locator('#login').click();expect(page.locator('#browser-panel')).to_be_visible()
        self.assertEqual(posts,[]);self.assertEqual(self.errors,[])

    def test_new_assistant_verification_does_not_require_disconnect_or_reconnect(self):
        page=self.page;job=self.manager.create(REQUEST,False)
        self.manager.store.update(job['id'],status='needs_manual_verification',message='旧连接已释放Chrome调试连接。')
        page.route('**/api/course/login',lambda route:route.fulfill(json={'mode':'assistant','status':'ready','message':'组卷助手已连接'}))
        page.goto(self.url+'/')
        expect(page.get_by_text('等待官网手动验证',exact=True)).to_be_visible()
        expect(page.get_by_role('button',name='验证完成，继续任务',exact=True)).to_be_enabled()
        expect(page.get_by_role('button',name='验证后重新连接Chrome',exact=True)).to_have_count(0)
        expect(page.locator('.status-description')).to_contain_text('无需断开或重连')
        expect(page.locator('.status-description')).not_to_contain_text('已释放Chrome')
        self.assertEqual(self.errors,[])

    def test_automatic_verification_wait_has_stop_control_and_no_continue_button(self):
        page=self.page;job=self.manager.create(REQUEST,False)
        self.manager.store.update(job['id'],status='needs_manual_verification',auto_verification_resume=True,
            message='请手动完成官网验证，检测到恢复后将自动继续。')
        page.route('**/api/course/login',lambda route:route.fulfill(json={'mode':'assistant','status':'ready','message':'组卷助手已连接'}))
        page.goto(self.url+'/')
        expect(page.get_by_text('等待验证 · 通过后自动继续',exact=True)).to_be_visible()
        expect(page.get_by_role('button',name='验证完成，继续任务',exact=True)).to_have_count(0)
        expect(page.locator('#stop-job')).to_be_visible()
        expect(page.locator('.status-next')).to_contain_text('无需返回点击按钮')
        page.locator('#stop-job').click()
        expect(page.get_by_text('已停止并保留进度',exact=True)).to_be_visible()
        self.assertFalse(self.manager.store.get(job['id'])['auto_verification_resume'])
        self.assertEqual(self.errors,[])

    def test_connected_assistant_header_wraps_buttons_without_squeezing_status(self):
        page=self.page
        page.route('**/api/course/login',lambda route:route.fulfill(json={'mode':'assistant','status':'ready','message':'组卷助手已连接'}))
        page.goto(self.url+'/')
        expect(page.locator('#bank-readiness')).to_have_text('组卷助手已连接')
        expect(page.locator('#login-close')).to_contain_text('断开组卷助手')
        expect(page.locator('#bank-readiness')).to_have_attribute('data-ready','true')
        expect(page.locator('#login-note')).not_to_contain_text('调试器')
        for width in (1360,1000,929,900,821,768,390,360):
            with self.subTest(width=width):
                page.set_viewport_size({'width':width,'height':1000})
                box=page.locator('#bank-readiness').bounding_box()
                self.assertLessEqual(box['height'],22)
                if width>=900:self.assertLess(page.locator('#preflight-section').bounding_box()['height'],150)
                for identity in ('login','login-close'):
                    button=page.locator('#'+identity).bounding_box()
                    overlap=min(box['x']+box['width'],button['x']+button['width'])-max(box['x'],button['x'])
                    vertical=min(box['y']+box['height'],button['y']+button['height'])-max(box['y'],button['y'])
                    self.assertFalse(overlap>1 and vertical>1)
                self.assertTrue(page.evaluate('document.documentElement.scrollWidth<=window.innerWidth'))
        self.assertEqual(self.errors,[])

    def test_new_assistant_pairing_is_explicit_and_does_not_resume_task_automatically(self):
        page=self.page;calls=[];state={'mode':'extension','status':'closed','message':'旧连接已关闭'}
        page.add_init_script("Object.defineProperty(window,'chrome',{value:{runtime:{sendMessage:(id,message,reply)=>reply({ok:true})}},configurable:true})")
        page.route('**/api/course/login',lambda route:route.fulfill(json=state))
        def pair(route):
            calls.append('pair');route.fulfill(json={'ok':True,'extension_id':'a'*32,'token':'fixture-token-'+'a'*32,'generation':'fixture'})
        def mode(route):
            calls.append('mode');state.update(mode='assistant',status='ready',message='组卷助手已连接');route.fulfill(json={'ok':True,**state})
        page.route('**/api/course/assistant/pair',pair);page.route('**/api/course/browser',mode)
        def probe(route):calls.append('probe');route.fulfill(json={'ok':True,'blank_page_supported':True})
        page.route('**/api/course/assistant/probe',probe)
        page.goto(self.url+'/');page.get_by_role('button',name='连接正常Chrome',exact=True).click()
        self.assertEqual(calls,[])
        page.locator('#assistant-connect').click()
        expect(page.locator('#assistant-note')).to_contain_text('组卷助手已连接')
        expect(page.locator('#assistant-connect')).to_be_disabled();self.assertEqual(calls,['pair','mode','probe'])
        self.assertEqual(self.manager.store.recent(),[]);self.assertEqual(self.errors,[])

    def test_server_update_prompts_refresh_without_losing_draft_or_starting_task(self):
        page=self.page;posts=[]
        page.on('request',lambda request:posts.append(request.url) if request.method=='POST' else None)
        page.goto(self.url+'/')
        text=REQUEST['url']+'\n\n保留这段课程范围说明。'
        page.get_by_label('课程链接与说明',exact=True).fill(text)
        expect(page.locator('#page-update')).not_to_be_visible()
        page.route('**/api/course/login',lambda route:route.fulfill(
            json={'mode':'extension','status':'closed','message':'未连接'},
            headers={'X-Awe-UI-Version':'new-fixture-version'}))
        page.evaluate('loginState()')
        expect(page.locator('#page-update')).to_be_visible()
        expect(page.get_by_label('课程链接与说明',exact=True)).to_have_value(text)
        page.get_by_role('button',name='分析课程',exact=True).click()
        expect(page.locator('#start-note')).to_contain_text('页面已更新')
        self.assertEqual(posts,[]);self.assertEqual(self.manager.store.recent(),[])
        page.unroute('**/api/course/login')
        page.get_by_role('button',name='刷新页面',exact=True).click()
        expect(page.locator('#page-update')).not_to_be_visible()
        expect(page.get_by_label('课程链接与说明',exact=True)).to_have_value(text)
        self.assertEqual(posts,[]);self.assertEqual(self.errors,[])

    def test_verification_requires_explicit_reconnect_then_continues_same_task(self):
        page=self.page;calls=[]
        job=self.manager.create(REQUEST,False)
        self.manager.store.update(job['id'],status='needs_manual_verification',message='已释放调试连接，请手动完成验证后重新连接。')
        state={'mode':'extension','status':'closed','message':'已释放调试连接；完成验证后重新连接'}
        page.route('**/api/course/login',lambda route:route.fulfill(json=state))
        def resume(route):
            import json
            calls.append(json.loads(route.request.post_data)['id']);route.fulfill(json={'ok':True})
        page.route('**/api/course/resume',resume)
        page.goto(self.url+'/')
        retry=page.get_by_role('button',name='验证完成，继续任务',exact=True)
        expect(page.get_by_text('等待手动验证 · 调试已释放',exact=True)).to_be_visible()
        expect(page.get_by_text('状态待确认',exact=True)).to_have_count(0)
        expect(page.get_by_role('button',name='重试当前步骤',exact=True)).to_have_count(0)
        expect(retry).to_be_disabled()
        page.get_by_role('button',name='验证后重新连接Chrome',exact=True).click()
        expect(page.locator('#browser-panel')).to_be_visible();self.assertEqual(calls,[])
        state.update(status='ready',message='正常Chrome已连接')
        page.evaluate('loginState()')
        page.locator('#close-browser-panel').click();expect(retry).to_be_enabled()
        self.assertEqual(calls,[])
        retry.click();page.wait_for_function('document.querySelector("[data-verification-resume]") && !document.querySelector("[data-verification-resume]").disabled')
        self.assertEqual(calls,[job['id']]);self.assertEqual(self.errors,[])

    def test_chrome_setup_never_connects_without_click_and_keeps_ready_browser_open(self):
        page=self.page;calls=[]
        state={'mode':'extension','status':'closed','message':'请先安装官方扩展，再确认本次连接'}
        def login(route):
            if route.request.method=='POST':
                calls.append('connect');state.update(status='opening',message='等待Chrome中确认')
            route.fulfill(json=dict(state))
        page.route('**/api/course/login',login)
        page.route('**/api/course/browser',lambda route:route.fulfill(json={'ok':True,'mode':'extension'}))
        page.goto(self.url+'/');page.get_by_role('button',name='连接正常Chrome',exact=True).click()
        expect(page.locator('#browser-panel')).to_be_visible()
        expect(page.locator('#chrome-note')).to_contain_text('安装官方扩展')
        from pathlib import Path
        shots=Path(__file__).resolve().parents[1]/'.buildlogs';shots.mkdir(exist_ok=True)
        page.screenshot(path=str(shots/'chrome-connection-panel.png'))
        self.assertEqual(calls,[])
        page.locator('#chrome-connect').click()
        expect(page.locator('#chrome-note')).to_contain_text('等待Chrome中确认')
        expect(page.locator('#chrome-connect')).to_be_disabled()
        self.assertEqual(calls,['connect'])
        state.update(status='ready',message='正常Chrome已连接；保持Chrome打开后继续原任务')
        page.evaluate('loginState()')
        expect(page.locator('#chrome-note')).to_contain_text('保持Chrome打开')
        expect(page.locator('#chrome-disconnect')).to_be_enabled()
        page.locator('#close-browser-panel').click()
        self.assertEqual(calls,['connect'])
        expect(page.locator('#bank-readiness')).to_have_text('正常Chrome已连接')
        self.assertEqual(self.errors,[])

    def test_all_dialogs_close_only_on_a_complete_backdrop_click(self):
        self.manager.create(REQUEST,False);page=self.page;page.goto(self.url+'/')
        for trigger_id,panel_id in [('prepare-model','model-panel'),('open-bili','bili-panel'),('open-help','usage-help'),('browser-setup','browser-panel')]:
            with self.subTest(dialog=panel_id):
                trigger=page.locator('#'+trigger_id);trigger.click();panel=page.locator('#'+panel_id)
                expect(panel).to_be_visible()
                panel.locator('h2').click();expect(panel).to_be_visible()
                box=panel.bounding_box();inside=(box['x']+box['width']/2,box['y']+30)
                page.mouse.move(*inside);page.mouse.down();page.mouse.move(5,5);page.mouse.up()
                expect(panel).to_be_visible()
                page.mouse.move(5,5);page.mouse.down();page.mouse.move(*inside);page.mouse.up()
                expect(panel).to_be_visible()
                page.mouse.click(5,5);expect(panel).not_to_be_visible();expect(trigger).to_be_focused()
        for label in ('预览学生卷','预览教师版'):
            trigger=page.get_by_role('button',name=label,exact=True);trigger.click()
            expect(page.locator('#file-preview-content iframe')).to_be_visible()
            page.locator('#file-preview-title').click();expect(page.locator('#file-preview')).to_be_visible()
            page.mouse.click(5,5);expect(page.locator('#file-preview')).not_to_be_visible();expect(trigger).to_be_focused()
            expect(page.locator('#file-preview-content')).to_be_empty()
            page.wait_for_function("!document.body.classList.contains('preview-open')")
        page.wait_for_function("!document.body.classList.contains('help-open')")
        self.assertEqual(self.errors,[])

    def test_direct_model_and_bilibili_dialogs_close_without_saving_or_starting_tasks(self):
        page=self.page;posts=[];page.on('request',lambda r:posts.append(r.url) if r.method=='POST' else None)
        page.goto(self.url+'/')
        expect(page.locator('#preflight-section button')).to_have_text(['模型设置','登录组卷网','关闭登录窗口','正常Chrome连接','B站登录（按需）'])
        expect(page.locator('#prepare-bank,#preparation-panel')).to_have_count(0)
        expect(page.locator('#preflight-section details')).to_have_count(0)
        expect(page.locator('#login-close')).not_to_be_visible()
        trigger=page.get_by_role('button',name='模型设置',exact=True);trigger.click()
        dialog=page.get_by_role('dialog',name='模型设置',exact=True);expect(dialog).to_be_visible()
        expect(page.locator('#model')).to_be_focused()
        expect(dialog.locator('#login,#bili-start')).to_have_count(0)
        page.locator('#model').fill('unsaved-model');page.locator('#key').fill('offline-placeholder')
        page.keyboard.press('Escape');expect(trigger).to_be_focused()
        expect(page.locator('#model-readiness')).to_have_text('offline')
        trigger.click();expect(page.locator('#model')).to_have_value('offline');expect(page.locator('#key')).to_have_value('')
        page.locator('#close-model').click();expect(trigger).to_be_focused()
        page.locator('#open-bili').click();expect(page.get_by_role('dialog',name='B站登录',exact=True)).to_be_visible()
        expect(page.locator('#bili-start')).to_be_focused();page.keyboard.press('Escape')
        expect(page.locator('#open-bili')).to_be_focused()
        self.assertEqual(posts,[]);self.assertEqual(self.manager.store.recent(),[])
        self.assertEqual(self.errors,[])

    def test_bank_login_is_one_action_and_close_waits_for_task_verification(self):
        job=self.manager.create(REQUEST,False);self.manager.store.update(job['id'],status='needs_login',message='离线：需要验证',files={})
        page=self.page;state={'status':'closed','opens':0,'closes':0};resumes=[]
        page.on('request',lambda r:resumes.append(r.url) if r.url.endswith('/resume') else None)
        def login(route):
            if route.request.method=='POST':state['opens']+=1;state['status']='opening'
            route.fulfill(json={'status':state['status'],'message':'离线窗口状态'})
        def close(route):
            state['closes']+=1;state['status']='closing';route.fulfill(json={'status':'closing','message':'正在关闭'})
        page.route('**/api/course/login',login);page.route('**/api/course/login/close',close)
        page.goto(self.url+'/');expect(page.locator('#bank-readiness')).to_have_text('需要登录或验证')
        page.get_by_role('button',name='登录组卷网',exact=True).click()
        expect(page.locator('#login')).not_to_be_visible();expect(page.locator('#login-close')).to_be_visible()
        expect(page.locator('#login-close')).to_be_focused()
        expect(page.locator('#bank-readiness')).to_have_text('正在打开登录窗口')
        state['status']='ready';page.evaluate('loginState()')
        expect(page.locator('#login-note')).to_contain_text('专用窗口完成登录或安全验证')
        page.locator('#login-close').click();expect(page.locator('#login-close')).to_be_disabled()
        expect(page.locator('#bank-readiness')).to_have_text('正在关闭登录窗口')
        state['status']='closed';page.evaluate('loginState()')
        expect(page.locator('#login')).to_be_visible();expect(page.locator('#login')).to_be_focused()
        expect(page.locator('#login-close')).not_to_be_visible()
        expect(page.locator('#bank-readiness')).to_have_text('待重试任务核验')
        expect(page.locator('#login-note')).to_contain_text('请重试原任务')
        self.assertEqual((state['opens'],state['closes']),(1,1));self.assertEqual(resumes,[])
        self.assertEqual(self.manager.store.get(job['id'])['status'],'needs_login');self.assertEqual(self.errors,[])

    def test_model_save_failure_stays_in_dialog_and_success_returns_to_workflow(self):
        page=self.page;state={'model':'offline','base_url':'https://example.invalid','has_key':True,'probe_ok':False}
        def settings(route):
            if route.request.method=='POST':state['model']=route.request.post_data_json['model']
            route.fulfill(json={key:state[key] for key in ('model','base_url','has_key')})
        page.route('**/api/course/settings',settings)
        page.route('**/api/course/probe',lambda r:r.fulfill(json={'ok':True,'models':[state['model']]}) if state['probe_ok'] else r.fulfill(status=503,json={'error':'离线验收：连接未通过'}))
        page.goto(self.url+'/');page.locator('#prepare-model').click();page.locator('#model').fill('new-model')
        page.get_by_role('button',name='保存并测试',exact=True).click()
        expect(page.locator('#model-note')).to_contain_text('连接未通过');expect(page.locator('#model-panel')).to_be_visible()
        expect(page.locator('#model-readiness')).to_have_text('new-model')
        state['probe_ok']=True;page.get_by_role('button',name='保存并测试',exact=True).click()
        expect(page.locator('#model-panel')).not_to_be_visible();expect(page.locator('#prepare-model')).to_be_focused()
        expect(page.locator('#workspace-note')).to_have_text('模型设置已保存，连接测试通过。')
        self.assertEqual(self.manager.store.recent(),[]);self.assertEqual(self.errors,[])


if __name__=='__main__':unittest.main()
