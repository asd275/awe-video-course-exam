"""不使用调试器的新助手：传输、DOM适配、人工交接和官网导出离线回归。"""
import json
import base64
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from awe import course_assistant as assistant
from awe.course_dom import DOMContext
from awe.course_core import NeedAction,CourseRequest


class AssistantBrokerTests(unittest.TestCase):
    def test_answer_images_use_observed_task_page_and_browser_transport_without_cookie_export(self):
        from awe.course_bank import QuestionBank
        with tempfile.TemporaryDirectory() as directory,patch.object(assistant.config,'HOME',Path(directory)):
            source='https://imzujuan.xkw.com/getAnswerAndParse/11/12/fixture'
            transport=Mock();transport.command.side_effect=lambda operation,args,timeout=30: [source] if operation=='dom' else {'data':'iVBORw==','bytes':4}
            context=DOMContext(Mock(),task_id='image-fixture',transport=transport)
            context.roles['question-list']=context.register(1)
            bank=QuestionBank(context)
            self.assertEqual(bank.picture_data(source),b'\x89PNG')
            context.request.raw.get.assert_not_called()
            self.assertEqual([call.args[0] for call in transport.command.call_args_list],['dom','image_read'])
            transport.command.side_effect=lambda operation,args,timeout=30:[]
            with self.assertRaises(NeedAction):context.image_bytes(source)
            self.assertEqual(context.preserved,context.pages)
            self.assertNotIn('image_read',[call.args[0] for call in transport.command.call_args_list[2:]])

    def test_previous_protocol_is_not_accepted_for_authenticated_image_reads(self):
        broker=assistant.Broker();broker.pair()
        self.assertTrue(broker.poll({'protocol':3,'client':'old'},wait=0)['update_required'])
        self.assertTrue(broker.outdated)
    def test_long_download_wait_does_not_falsely_disconnect_and_expires(self):
        broker=assistant.Broker();broker.pair();broker.protocol=4
        broker.pending=[{'id':'fixture','expires':time.time()+90}]
        broker.poll({'protocol':4,'client':'fixture'},wait=0)
        broker.last_seen=time.monotonic()-40
        with patch.object(assistant,'_broker',broker):
            self.assertEqual(assistant.status()['status'],'ready')
            broker.busy_until=time.time()-1
            self.assertEqual(assistant.status()['status'],'closed')
        broker.busy_until=time.time()+90;broker.disconnect()
        self.assertFalse(broker.live())
    def test_service_restart_keeps_existing_pairing_and_explicit_disconnect_revokes_it(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'private/connection.json'
            first=assistant.Broker(path);pair=first.pair()
            restarted=assistant.Broker(path)
            self.assertTrue(restarted.authenticates(pair['token']));self.assertTrue(restarted.enabled)
            self.assertIsNone(restarted.protocol);restarted.disconnect()
            self.assertFalse(assistant.Broker(path).enabled)
    def test_connection_probe_checks_blank_url_and_closes_only_its_created_tab(self):
        broker=assistant.Broker();broker.pair();broker.poll({'protocol':4,'client':'fixture'},wait=0)
        with patch.object(assistant,'_broker',broker),patch.object(broker,'command',side_effect=[{'id':12},{'id':12,'url':'about:blank'},True]) as command:
            self.assertTrue(assistant.probe()['blank_page_supported'])
            self.assertEqual([call.args[0] for call in command.call_args_list],['new_page','tab_info','close'])
        with patch.object(assistant,'_broker',broker),patch.object(broker,'command',side_effect=[{'id':12},{'id':12},True]) as command:
            with self.assertRaises(NeedAction):assistant.probe()
            self.assertEqual(command.call_args_list[-1].args[0],'close')
    def test_old_extension_is_reported_as_needing_reload_instead_of_ready(self):
        broker=assistant.Broker();broker.pair()
        self.assertTrue(broker.poll({'client':'old-extension'},wait=0)['update_required'])
        with patch.object(assistant,'_broker',broker):
            value=assistant.status();self.assertEqual(value['status'],'closed');self.assertIn('重新加载',value['message'])
    def test_actual_worker_enforces_ownership_scope_expiry_and_download_capture(self):
        import subprocess
        from awe.course_chrome import runtime_paths
        node,_=runtime_paths()
        value=subprocess.run([str(node),str(Path(__file__).with_name('assistant_worker_fixture.js')),str(assistant.EXTENSION_ROOT)],capture_output=True,text=True,timeout=15)
        self.assertEqual(value.returncode,0,value.stdout+value.stderr)
    def test_manifest_has_no_debugger_cookies_or_all_sites_and_stable_identity(self):
        manifest=json.loads((assistant.EXTENSION_ROOT/'manifest.json').read_text('utf-8'))
        self.assertNotIn('debugger',manifest['permissions']);self.assertNotIn('cookies',manifest['permissions'])
        self.assertNotIn('<all_urls>',manifest['host_permissions']);self.assertEqual(len(assistant.extension_id()),32)
        script=(assistant.EXTENSION_ROOT/'background.js').read_text('utf-8')
        self.assertNotIn('chrome.debugger',script);self.assertNotIn('eval(',script)
    def test_poll_redelivers_same_command_until_receipt_and_returns_result_once(self):
        broker=assistant.Broker();broker.pair();broker.poll({'protocol':4,'client':'fixture'},wait=0)
        result=[]
        worker=threading.Thread(target=lambda:result.append(broker.command('new_page',{'task':'test'},timeout=2)));worker.start()
        command=broker.poll({'protocol':4,'client':'fixture'},wait=1)['command']
        self.assertEqual(broker.poll({'protocol':4,'client':'fixture'},wait=0)['command']['id'],command['id'])
        broker.poll({'protocol':4,'client':'fixture','receipt':{'id':command['id'],'value':{'id':12}}},wait=0)
        worker.join();self.assertEqual(result,[{'id':12}]);self.assertEqual(broker.pending,[])
        broker.poll({'protocol':4,'client':'fixture','receipt':{'id':command['id'],'value':{'id':13}}},wait=0)
        self.assertEqual(broker.replies,{})
    def test_wrong_token_and_unpaired_or_disconnected_clients_cannot_execute(self):
        broker=assistant.Broker();self.assertFalse(broker.authenticates('wrong'))
        with self.assertRaises(NeedAction):broker.command('click',timeout=.1)
        broker.pair();broker.poll({'protocol':4,'client':'fixture'},wait=0);broker.disconnect()
        with self.assertRaises(NeedAction):broker.command('click',timeout=.1)
        self.assertTrue(broker.poll({'protocol':4,'client':'fixture'},wait=0)['disconnect'])
    def test_timed_out_command_is_removed_and_not_silently_retried(self):
        broker=assistant.Broker();broker.pair();broker.poll({'protocol':4,'client':'fixture'},wait=0)
        with self.assertRaises(TimeoutError):broker.command('click',timeout=.02)
        self.assertEqual(broker.poll({'protocol':4,'client':'fixture'},wait=0)['command'],None)


class DOMFixture:
    """真实离线Chrome DOM替身，不是扩展安装或真实官网成功的证明。"""
    def __init__(self,context,directory):
        self.context=context;self.root=directory;self.pages={};self.next_id=0;self.events={};self.closed=[]
        self.script=(assistant.EXTENSION_ROOT/'dom.js').read_text('utf-8');self.calls=[];self.canonicalize=False
    def command(self,operation,arguments,timeout=30):
        a=arguments
        self.calls.append(operation)
        if operation=='new_page':
            self.next_id+=1;self.pages[self.next_id]=self.context.new_page();return {'id':self.next_id}
        if operation=='owned':return [{'id':key,'url':page.url} for key,page in self.pages.items() if not page.is_closed()]
        page=self.pages[a['tab']]
        if operation=='tab_info':return {'url':page.url,'status':'complete'}
        if operation=='navigate':
            target=a['url']+'/' if self.canonicalize and a['url'].endswith('/zsd1') else a['url']
            page.goto(target);return {'url':page.url}
        if operation=='focus':return True
        if operation=='close':page.close();self.closed.append(a['tab']);return True
        if operation=='load':page.wait_for_load_state();return True
        if operation=='dom':
            value=page.evaluate('(args)=>{'+self.script+';return globalThis.aweDOM(args[0],args[1])}',[a['operation'],a['data']])
            if isinstance(value,dict) and value.get('challenge'):raise NeedAction('needs_manual_verification','离线验证提示')
            return value
        if operation in ('download_arm','popup_arm'):
            event=page.expect_download(timeout=timeout*1000) if operation=='download_arm' else page.expect_popup(timeout=timeout*1000)
            info=event.__enter__();self.events[operation.split('_')[0]]=(event,info);return True
        if operation in ('download_wait','popup_wait'):
            event,info=self.events.pop(operation.split('_')[0]);event.__exit__(None,None,None)
            if operation=='popup_wait':
                self.next_id+=1;self.pages[self.next_id]=info.value;return {'id':self.next_id}
            target=self.root/'download.docx';info.value.save_as(target)
            return {'path':str(target.resolve()),'name':target.name,'id':1}
        raise AssertionError(operation)


class AssistantDOMTests(unittest.TestCase):
    def setUp(self):
        from playwright.sync_api import sync_playwright
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.home=patch.object(assistant.config,'HOME',self.root);self.home.start()
        self.engine=sync_playwright().start();self.browser=self.engine.chromium.launch(channel='chrome',headless=True)
        self.raw=self.browser.new_context(accept_downloads=True);self.transport=DOMFixture(self.raw,self.root)
        self.context=DOMContext(Mock(),task_id='fixture',transport=self.transport)
        self.raw.route('**/*',lambda route:route.abort())
    def tearDown(self):
        self.browser.close();self.engine.stop();self.home.stop();self.temp.cleanup()
    def route(self,body):
        self.raw.route('https://zujuan.xkw.com/**',lambda route:route.fulfill(content_type='text/html; charset=utf-8',body=body))
    def test_resume_from_detail_verification_does_not_navigate_list_home_or_detail_again(self):
        from awe.course_bank import QuestionBank
        listing='''<div class="subject-menu__title">高中数学</div>
        <div class="tk-quest-item" questionid="12" bankid="11"><div class="exam-item__cnt">离线原题</div>
        <div class="answer"></div><button quesid="12" qdname="适中" qdvalue="0.65" qyname="单选题" questitle="离线来源"></button></div>'''
        self.raw.route('https://zujuan.xkw.com/**',lambda route:route.fulfill(content_type='text/html; charset=utf-8',body='<p>请完成安全验证</p>' if '/11q12.html' in route.request.url else listing))
        self.transport.canonicalize=True
        bank=QuestionBank(self.context);analysis={'prefix':'gzsx','stage':'高中','subject':'数学'}
        route={'kind':'知识点','url':'https://zujuan.xkw.com/gzsx/zsd1'}
        bank.open_subject(analysis)
        with self.assertRaises(NeedAction):bank.search_page(route,'适中')
        list_id=self.context.roles['question-list'].identity;detail_id=self.context.roles['question-detail-12'].identity
        self.context.close();self.assertEqual(self.transport.closed,[])
        self.transport.pages[detail_id].set_content('<div class="answer-box"><div class="exam-item__opt"><img src="data:image/png;base64,dGVzdA=="></div></div>')
        before=list(self.transport.calls)
        restored=DOMContext(Mock(),task_id='fixture',transport=self.transport);restored.restore_pending()
        resumed=QuestionBank(restored);self.assertEqual(resumed.page.identity,list_id)
        resumed.open_subject(analysis);result=resumed.search_page(route,'适中')
        self.assertEqual([question['id'] for question in result['questions']],['12'])
        self.assertEqual(self.transport.calls.count('navigate'),before.count('navigate'))
        self.assertEqual(self.transport.calls.count('new_page'),before.count('new_page'))
        self.assertIn('img',result['questions'][0]['answer_html'])
    def test_second_detail_challenge_does_not_make_first_verified_question_reload(self):
        from awe.course_bank import QuestionBank
        listing='<div class="subject-menu__title">高中数学</div>'+''.join(f'''<div class="tk-quest-item" questionid="{identity}" bankid="11"><div class="exam-item__cnt">离线原题</div>
        <div class="answer"></div><button quesid="{identity}" qdname="适中" qdvalue="0.65" qyname="单选题" questitle="离线来源"></button></div>''' for identity in ('12','13'))
        self.raw.route('https://zujuan.xkw.com/**',lambda route:route.fulfill(content_type='text/html; charset=utf-8',body='<p>请完成安全验证</p>' if '.html' in route.request.url else listing))
        answer='<div class="answer-box"><div class="exam-item__opt"><img src="data:image/png;base64,dGVzdA=="></div></div>'
        analysis={'prefix':'gzsx','stage':'高中','subject':'数学'};route={'kind':'知识点','url':'https://zujuan.xkw.com/gzsx/zsd1/'}
        first=QuestionBank(self.context);first.open_subject(analysis)
        with self.assertRaises(NeedAction):first.search_page(route,'适中')
        self.context.close();id12=self.context.roles['question-detail-12'].identity;self.transport.pages[id12].set_content(answer)
        second_context=DOMContext(Mock(),task_id='fixture',transport=self.transport);second_context.restore_pending()
        second=QuestionBank(second_context);second.open_subject(analysis)
        with self.assertRaises(NeedAction):second.search_page(route,'适中')
        second_context.close();id13=second_context.roles['question-detail-13'].identity;self.transport.pages[id13].set_content(answer)
        before=self.transport.calls.count('navigate')
        final_context=DOMContext(Mock(),task_id='fixture',transport=self.transport);final_context.restore_pending()
        final=QuestionBank(final_context);final.open_subject(analysis);result=final.search_page(route,'适中')
        self.assertEqual([question['id'] for question in result['questions']],['12','13'])
        self.assertEqual(self.transport.calls.count('navigate'),before)
        final.release_search_details();self.assertIn(id12,self.transport.closed);self.assertIn(id13,self.transport.closed)
        self.assertNotIn(final.page.identity,self.transport.closed)
    def test_readonly_identity_accepts_canonical_slash_but_not_different_keyword_or_page(self):
        from awe.course_bank import same_readonly_target
        self.assertTrue(same_readonly_target('https://zujuan.xkw.com/gzsx/zsd1/','https://zujuan.xkw.com/gzsx/zsd1'))
        self.assertTrue(same_readonly_target('https://zujuan.xkw.com/gzsx/zsd1/?verification_callback=fixture','https://zujuan.xkw.com/gzsx/zsd1'))
        self.assertFalse(same_readonly_target('https://zujuan.xkw.com/gzsx/zsd2/','https://zujuan.xkw.com/gzsx/zsd1'))
        self.assertFalse(same_readonly_target('https://unrelated.invalid/gzsx/zsd1/','https://zujuan.xkw.com/gzsx/zsd1'))
        self.assertFalse(same_readonly_target('https://zujuan.xkw.com/quessearch/d2/?keyword=b','https://zujuan.xkw.com/quessearch/d2/?keyword=a'))
    def test_resume_verified_filtered_catalog_does_not_reopen_unfiltered_entry(self):
        from awe.course_bank import QuestionBank
        listing='''<div class="subject-menu__title">高中数学</div><a href="/gzsx/zsd1/d2o2/">适中</a>
        <div class="tk-quest-item" questionid="12" bankid="11"><div class="exam-item__cnt">离线原题</div>
        <div class="answer"><img src="data:image/png;base64,dGVzdA=="></div>
        <button quesid="12" qdname="适中" qdvalue="0.65" qyname="单选题" questitle="离线来源"></button></div>'''
        self.raw.route('https://zujuan.xkw.com/**',lambda route:route.fulfill(content_type='text/html; charset=utf-8',body='<p>请进行验证</p>' if '/d2o2/' in route.request.url else listing))
        bank=QuestionBank(self.context);analysis={'prefix':'gzsx','stage':'高中','subject':'数学'};route={'kind':'知识点','url':'https://zujuan.xkw.com/gzsx/zsd1'}
        bank.open_subject(analysis)
        with self.assertRaises(NeedAction):bank.search_page(route,'适中')
        retained=bank.page.identity;self.context.close();self.transport.pages[retained].set_content(listing)
        before=self.transport.calls.count('navigate')
        restored=DOMContext(Mock(),task_id='fixture',transport=self.transport);restored.restore_pending()
        resumed=QuestionBank(restored);resumed.open_subject(analysis);result=resumed.search_page(route,'适中')
        self.assertEqual([question['id'] for question in result['questions']],['12'])
        self.assertEqual(self.transport.calls.count('navigate'),before)
    def test_still_challenged_page_is_not_refreshed_or_closed_on_continue(self):
        from awe.course_bank import check_browser_access
        self.route('<p>请完成安全验证</p>');page=self.context.new_page(role='question-list');page.goto('https://zujuan.xkw.com/gzsx/')
        with self.assertRaises(NeedAction):check_browser_access(self.context,page)
        self.context.close();before=self.transport.calls.count('navigate')
        restored=DOMContext(Mock(),task_id='fixture',transport=self.transport)
        with self.assertRaises(NeedAction):restored.restore_pending()
        restored.close();self.assertEqual(self.transport.calls.count('navigate'),before);self.assertEqual(self.transport.closed,[])
    def test_explicit_logged_out_detail_is_preserved_without_captcha_challenge_and_resumes_same_page(self):
        from awe.course_bank import check_browser_access
        self.route('<section class="answer-box">抱歉~您未登录，不能查看试题答案和解析</section>')
        page=self.context.new_page(role='question-detail-12');page.goto('https://zujuan.xkw.com/11q12.html')
        access=Mock();self.context.access_policy=access
        with self.assertRaises(NeedAction) as captured:check_browser_access(self.context,page)
        self.assertEqual(captured.exception.status,'needs_login');self.assertTrue(captured.exception.login_required)
        access.challenge.assert_not_called();self.context.close();self.assertEqual(self.transport.closed,[])
        with patch.object(assistant,'_broker',self.transport):state=assistant.verification_state('fixture')
        self.assertTrue(state['login_required'])
        self.transport.pages[page.identity].set_content('<section class="answer-box"><div class="exam-item__opt"><img src="data:image/png;base64,dGVzdA=="></div></section>')
        before=list(self.transport.calls);restored=DOMContext(Mock(),task_id='fixture',transport=self.transport);restored.restore_pending()
        self.assertEqual(restored.new_page(role='question-detail-12').identity,page.identity)
        self.assertEqual(self.transport.calls.count('navigate'),before.count('navigate'))
        self.assertEqual(self.transport.calls.count('new_page'),before.count('new_page'))
    def test_sms_verification_blocks_reading_and_resume_until_visible_form_is_completed(self):
        from awe.course_bank import check_browser_access
        self.route('<section class="answer-box">答案解析</section><label>手机验证码:</label><input placeholder="请输入验证码" value="private-code-fixture">')
        page=self.context.new_page(role='question-detail-12');page.goto('https://zujuan.xkw.com/11q12.html')
        with self.assertRaises(NeedAction) as captured:check_browser_access(self.context,page)
        self.assertTrue(captured.exception.login_required);self.assertIn('短信验证',str(captured.exception))
        self.context.close();before=list(self.transport.calls)
        with patch.object(assistant,'_broker',self.transport):state=assistant.verification_state('fixture')
        self.assertTrue(state['sms_verification_required']);self.assertTrue(state['login_required'])
        self.assertNotIn('private-code-fixture',json.dumps(state))
        restored=DOMContext(Mock(),task_id='fixture',transport=self.transport)
        with self.assertRaises(NeedAction):restored.restore_pending()
        restored.close()
        self.assertEqual(self.transport.calls.count('navigate'),before.count('navigate'));self.assertEqual(self.transport.closed,[])
        self.transport.pages[page.identity].set_content('<section class="answer-box">官方答案解析</section><div hidden><label>手机验证码:</label><input placeholder="请输入验证码"></div>')
        with patch.object(assistant,'_broker',self.transport):state=assistant.verification_state('fixture')
        self.assertFalse(state['sms_verification_required']);self.assertFalse(state['login_required'])
        resumed=DOMContext(Mock(),task_id='fixture',transport=self.transport);resumed.restore_pending()
        self.assertEqual(resumed.new_page(role='question-detail-12').identity,page.identity)
        self.assertEqual(self.transport.calls.count('navigate'),before.count('navigate'))
    def test_verification_diagnostic_is_read_only_and_does_not_return_page_text_or_url(self):
        self.route('<p>请完成安全验证</p><p>private-account-fixture</p>')
        page=self.context.new_page(role='question-list');page.goto('https://zujuan.xkw.com/gzsx/')
        with self.assertRaises(NeedAction):self.context.handoff(page)
        before=list(self.transport.calls)
        with patch.object(assistant,'_broker',self.transport):result=assistant.verification_state('fixture')
        self.assertTrue(result['readable']);self.assertIn('请完成安全验证',result['verification_signals'])
        self.assertNotIn('private-account-fixture',json.dumps(result));self.assertNotIn('https://',json.dumps(result))
        after=self.transport.calls[len(before):];self.assertNotIn('navigate',after);self.assertNotIn('new_page',after);self.assertNotIn('close',after)
    def test_missing_url_preserves_task_tab_and_returns_action_instead_of_key_error(self):
        def command(operation,arguments,timeout=30):
            if operation=='new_page':return {'id':1}
            if operation=='tab_info':return {'id':1,'status':'complete'}
            if operation=='focus':return True
            raise AssertionError(operation)
        transport=Mock();transport.command.side_effect=command
        context=DOMContext(Mock(),task_id='missing',transport=transport);page=context.new_page()
        with self.assertRaises(NeedAction) as error:_=page.url
        self.assertEqual(error.exception.status,'needs_manual_verification')
        self.assertIn('地址',str(error.exception));context.close()
        self.assertEqual(json.loads(context.checkpoint.read_text('utf-8'))['tab'],1)
    def test_legacy_unreadable_blank_checkpoint_is_replaced_without_touching_old_tab(self):
        transport=Mock();transport.command.side_effect=[[{'id':1,'url':None}],{'id':2}]
        context=DOMContext(Mock(),task_id='legacy',transport=transport)
        context.checkpoint.parent.mkdir(parents=True,exist_ok=True);context.checkpoint.write_text('{"tab":1}','utf-8')
        context.restore_pending();self.assertEqual(context.new_page().identity,2)
        self.assertEqual([call.args[0] for call in transport.command.call_args_list],['owned','new_page'])
    def test_new_blank_checkpoint_is_not_treated_as_verified_content(self):
        transport=Mock();transport.command.return_value=[{'id':1,'url':'about:blank'}]
        context=DOMContext(Mock(),task_id='blank',transport=transport)
        context.checkpoint.parent.mkdir(parents=True,exist_ok=True);context.checkpoint.write_text('{"tab":1,"transport_version":2}','utf-8')
        context.restore_pending();self.assertEqual(context.new_page().identity,1);self.assertIsNone(context.recovered_page)
        self.assertEqual(transport.command.call_count,1)
    def test_incomplete_new_page_reply_has_recoverable_connection_status(self):
        transport=Mock();transport.command.return_value={}
        context=DOMContext(Mock(),task_id='incomplete',transport=transport)
        with self.assertRaises(NeedAction) as error:context.new_page()
        self.assertEqual(error.exception.status,'needs_browser_connection')
    def test_question_bank_reads_real_dom_and_same_official_question_id(self):
        from awe.course_bank import QuestionBank
        self.route('''<div class="subject-menu__title">高中数学</div><input type="checkbox" id="showAllInfo" checked>
        <div class="tk-quest-item" questionid="12" bankid="11"><div class="exam-item__cnt">离线原题</div>
        <div class="answer"><img src="https://static.zxxk.com/offline.png"></div>
        <button quesid="12" qdname="适中" qdvalue="0.65" qyname="单选题" questitle="离线来源"></button></div>''')
        bank=QuestionBank(self.context);bank.open_subject({'prefix':'gzsx','stage':'高中','subject':'数学'})
        result=bank.search_page({'kind':'知识点','url':'https://zujuan.xkw.com/gzsx/zsd1/'},'适中')
        self.assertEqual([question['id'] for question in result['questions']],['12'])
    def test_list_deduplication_happens_before_detail_reads_and_does_not_cap_at_four(self):
        from awe.course_bank import QuestionBank
        from awe.course_resume import seal_question
        rows=''.join(f'''<div class="tk-quest-item" questionid="{identity}" bankid="11"><div class="exam-item__cnt">离线原题{identity}</div>
        <div class="answer"></div><button quesid="{identity}" qdname="适中" qdvalue="0.65" qyname="单选题" questitle="离线来源"></button></div>''' for identity in range(12,21))
        listing='<div class="subject-menu__title">高中数学</div>'+rows
        answer='<div class="answer-box"><div class="exam-item__opt"><img src="data:image/png;base64,dGVzdA=="></div></div>'
        self.raw.route('https://zujuan.xkw.com/**',lambda route:route.fulfill(content_type='text/html; charset=utf-8',body=answer if '.html' in route.request.url else listing))
        bank=QuestionBank(self.context);bank.question_types=['单选题'];bank.new_question_limit=240;bank.question_limit=9
        bank.known_questions={str(identity):seal_question({'id':str(identity),'body_html':'<p>本地已缓存题干</p>',
            'answer_html':'<p>本地官方解析</p>','type':'单选题','difficulty':'适中','media':{}}) for identity in range(12,15)}
        bank.open_subject({'prefix':'gzsx','stage':'高中','subject':'数学'})
        before=self.transport.calls.count('navigate')
        result=bank.search_page({'kind':'知识点','url':'https://zujuan.xkw.com/gzsx/zsd1/'},'适中')
        self.assertEqual(len(result['questions']),9)
        self.assertEqual(result['selection']['reused'],3);self.assertEqual(result['selection']['new_selected'],6)
        self.assertFalse(result['unread'])
        self.assertEqual(self.transport.calls.count('navigate')-before,7)  # One list and six new details.
        self.assertEqual(len([role for role in self.context.roles if role.startswith('question-detail-')]),6)
    def test_next_batch_skips_previously_processed_ids_but_keeps_unread_questions(self):
        from awe.course_bank import QuestionBank
        rows=''.join(f'''<div class="tk-quest-item" questionid="{identity}" bankid="11"><div class="exam-item__cnt">离线原题{identity}</div>
        <div class="answer"><img src="data:image/png;base64,dGVzdA=="></div><button quesid="{identity}" qdname="适中" qdvalue="0.65" qyname="单选题" questitle="离线来源"></button></div>''' for identity in range(12,21))
        self.route('<div class="subject-menu__title">高中数学</div>'+rows)
        bank=QuestionBank(self.context);bank.new_question_limit=240;bank.question_limit=5
        bank.open_subject({'prefix':'gzsx','stage':'高中','subject':'数学'});route={'kind':'知识点','url':'https://zujuan.xkw.com/gzsx/zsd1/'}
        first=bank.search_page(route,'适中');self.assertEqual(len(first['questions']),5);self.assertTrue(first['unread'])
        bank.skip_question_ids={q['id'] for q in first['questions']}
        second=bank.search_page(route,'适中')
        self.assertEqual(len(second['questions']),4);self.assertFalse(second['unread'])
        self.assertEqual({q['id'] for q in first['questions']+second['questions']},{str(identity) for identity in range(12,21)})
    def test_challenge_is_preserved_and_resume_reuses_page_without_disconnect(self):
        from awe.course_bank import check_browser_access
        self.route('<p>请完成安全验证</p>');page=self.context.new_page();page.goto('https://zujuan.xkw.com/gzsx/')
        with patch('awe.course_chrome.disconnect') as disconnect:
            with self.assertRaises(NeedAction):check_browser_access(self.context,page)
        disconnect.assert_not_called();self.context.close();self.assertEqual(self.transport.closed,[])
        self.transport.pages[page.identity].set_content('<div class="subject-menu__title">高中数学</div>')
        restored=DOMContext(Mock(),task_id='fixture',transport=self.transport);restored.restore_pending()
        self.assertEqual(restored.new_page().identity,page.identity);self.assertFalse(restored.checkpoint.exists())
    def test_restoring_confirmed_page_clears_old_program_backoff_before_next_navigation(self):
        from awe.course_access import SiteAccess
        self.route('<p>请完成安全验证</p>');page=self.context.new_page(role='question-list');page.goto('https://zujuan.xkw.com/gzsx/')
        with self.assertRaises(NeedAction):self.context.handoff(page)
        self.context.close();self.transport.pages[page.identity].set_content('<div class="subject-menu__title">高中数学</div>')
        access=SiteAccess(self.root/'site-access.json',clock=lambda:1000)
        for tab in range(3):access.challenge('fixture',tab)
        self.assertEqual(access.remaining(),300)
        restored=DOMContext(Mock(),task_id='fixture',transport=self.transport);restored.access_policy=access
        restored.restore_pending();self.assertEqual(access.remaining(),0)
        self.assertEqual(restored.new_page().identity,page.identity)
    def test_static_dom_commands_support_filters_parent_visibility_and_reject_arbitrary_script(self):
        self.route('''<div class="tk-selector"><span class="selector__current">A4</span><select name="papersize"></select></div>
        <div hidden><button>隐藏按钮</button></div><button id="click" onclick="this.textContent='已点击'">动作</button>''')
        page=self.context.new_page();page.goto('https://zujuan.xkw.com/gzsx/')
        selector=page.locator('.tk-selector').filter(has=page.locator('select[name="papersize"]'))
        self.assertEqual(selector.locator('.selector__current').inner_text(),'A4')
        self.assertEqual(selector.locator('select').locator('..').get_attribute('class'),'tk-selector')
        self.assertEqual(page.locator('button:visible').count(),1)
        page.get_by_role('button',name='动作',exact=True).click();self.assertEqual(page.locator('#click').inner_text(),'已点击')
        with self.assertRaises(ValueError):page.evaluate('document.cookie')
    def test_official_download_uses_real_iframe_and_preserves_downloaded_word(self):
        self.official_download(False)
    def test_official_title_waits_for_delayed_editor_control_before_filling(self):
        from awe.course_official import OfficialPaper
        self.route('''<p>试卷编辑页加载中</p><script>setTimeout(()=>{const input=document.createElement('input');
        input.id='pui_maintitle';document.body.appendChild(input)},300)</script>''')
        paper=OfficialPaper(self.context,lambda message:None);paper.page.goto('https://zujuan.xkw.com/zujuan/')
        paper.set_title('离线测试标题')
        self.assertEqual(self.transport.pages[paper.page.identity].locator('#pui_maintitle').input_value(),'离线测试标题')
    def test_real_editor_contenteditable_title_is_filled_and_verified(self):
        from awe.course_official import OfficialPaper
        self.route('<div id="pui_maintitle" contenteditable="true">原始试卷标题</div>')
        paper=OfficialPaper(self.context,lambda message:None);paper.page.goto('https://zujuan.xkw.com/zujuan/')
        paper.set_title('新的官网试卷标题')
        self.assertEqual(paper.page.locator('#pui_maintitle').input_value(),'新的官网试卷标题')
    def test_download_options_are_chosen_by_displayed_meaning_when_values_are_numeric(self):
        from awe.course_official import OfficialPaper
        self.route('''<div class="tk-selector"><button class="selector__current">纸张</button>
        <select name="papersize"><option value="1">Letter</option><option value="3">A4（210×297mm）</option></select>
        <ul class="selector__items"><li value="1">Letter</li><li value="3" onclick="document.querySelector('select[name=papersize]').value='3'">A4（210×297mm）</li></ul></div>
        <div class="tk-selector"><button class="selector__current">格式</button>
        <select name="docversion"><option value="0">Word（.doc）</option><option value="2">Word（.docx）</option></select>
        <ul class="selector__items"><li value="0">Word（.doc）</li><li value="2" onclick="document.querySelector('select[name=docversion]').value='2'">Word（.docx）</li></ul></div>''')
        paper=OfficialPaper(self.context,lambda message:None);paper.page.goto('https://zujuan.xkw.com/zujuan/')
        paper.select_download_option(paper.page,'papersize','A4');paper.select_download_option(paper.page,'docversion','docx')
        self.assertEqual(paper.page.locator('select[name=papersize]').input_value(),'3')
        self.assertEqual(paper.page.locator('select[name=docversion]').input_value(),'2')
    def test_live_custom_selector_storage_is_verified_without_reopening_hidden_menu(self):
        from awe.course_official import OfficialPaper
        self.route('''<script>window.menuClicks=0</script><div class="tk-selector"><div class="selector__current" onclick="window.menuClicks++">A4</div>
        <select name="papersize" value="A4" data-prop-value="A4" hidden></select><ul class="selector__items" hidden><li value="A4">A4</li></ul></div>
        <div class="tk-selector"><div class="selector__current" onclick="window.menuClicks++">DOCX</div>
        <select name="docversion" value="docx" data-prop-value="docx" hidden></select><ul class="selector__items" hidden><li value="docx">DOCX</li></ul></div>''')
        paper=OfficialPaper(self.context,lambda message:None);paper.page.goto('https://zujuan.xkw.com/zujuan/')
        self.assertEqual(paper.page.locator('select[name=papersize]').input_value(),'')
        paper.select_download_option(paper.page,'papersize','A4');paper.select_download_option(paper.page,'docversion','docx')
        self.assertFalse(paper.page.locator('.selector__items').first.is_visible())
        self.assertEqual(self.transport.pages[paper.page.identity].evaluate('window.menuClicks'),0)
    def test_official_teacher_download_keeps_answers_and_parse_options(self):
        self.official_download(True)
    def test_download_waits_for_delayed_iframe_form_before_filling(self):
        self.official_download(False,delayed=True)
    def official_download(self,teacher,delayed=False):
        from docx import Document
        from awe.course_official import OfficialPaper
        doc=Document();doc.add_paragraph('1．离线测试题干');source=self.root/'source.docx';doc.save(source)
        if teacher:
            doc.add_paragraph('参考答案');doc.add_paragraph('1．A');doc.add_paragraph('【详解】离线测试官方解析正文');doc.save(source)
        radios=''.join(f'<div onclick="this.classList.add(\'radio--checked\')"><input hidden id="{key}"></div>' for key in ('student','normal','isNo','notShowOrigin','isShowOrigin-quesanwser'))
        selectors=''.join(f'<div class="tk-selector"><div class="selector__current">{value}</div><select name="{name}"><option value="{value}">{value}</option></select><ul class="selector__items"><li value="{value}">{value}</li></ul></div>' for name,value in [('papersize','A4'),('docversion','docx')])
        top='''<script>window.ZujuanCom={Paper:{GetQuesIDList:()=>['12']}}</script><button data-action="downloadPaper" onclick="let f=document.createElement('iframe');f.src='/dialog/downloadword';document.body.appendChild(f)">下载</button>'''
        payload=base64.b64encode(source.read_bytes()).decode('ascii')
        frame=f'''<input name="paperTitle">{radios}<input type="checkbox" id="tag3"><label for="tag3">小测</label>{selectors}
        <input type="checkbox" id="downParse"><label for="downParse">解析</label><input type="checkbox" id="downExplainQrCode"><label for="downExplainQrCode">二维码</label>
        <a id="btnDownloadPaper" href="data:application/vnd.openxmlformats-officedocument.wordprocessingml.document;base64,{payload}" download="fixture.docx">免费下载</a><a href="#" onclick="parent.document.querySelector('iframe').remove()">关闭</a>'''
        if delayed:frame='<body><script>setTimeout(()=>document.body.innerHTML='+json.dumps(frame)+',400)</script></body>'
        def route(r):
            if '/fixture.docx' in r.request.url:r.fulfill(content_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document',body=source.read_bytes(),headers={'Content-Disposition':'attachment; filename=fixture.docx'})
            else:r.fulfill(content_type='text/html; charset=utf-8',body=frame if '/dialog/downloadword' in r.request.url else top)
        self.raw.route('https://zujuan.xkw.com/**',route)
        paper=OfficialPaper(self.context,lambda message:None);paper.page.goto('https://zujuan.xkw.com/zujuan/')
        target=self.root/'result.docx';paper.download([{'id':'12'}],CourseRequest('https://b23.tv/test','容易',1,30),'离线测试',teacher,target)
        self.assertEqual(target.read_bytes(),source.read_bytes())
        second=self.root/'second.docx'
        paper.download([{'id':'12'}],CourseRequest('https://b23.tv/test','容易',1,30),'离线测试',teacher,second)
        self.assertEqual(second.read_bytes(),source.read_bytes())
        self.assertEqual(len(paper.page.frames),1)


if __name__=='__main__':unittest.main()
