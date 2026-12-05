"""Chrome桥接的权限边界、断线恢复与隔离浏览器集成；不访问真实题库。"""
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from awe import course_chrome as bridge
from awe.course_core import NeedAction,atomic_json


class ChromeBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.home=patch.object(bridge.config,'HOME',self.root);self.home.start()
    def tearDown(self):self.home.stop();self.temp.cleanup()
    def test_public_status_never_exposes_private_endpoint(self):
        atomic_json(bridge.private_root()/'chrome-session.json',{'status':'ready','pid':os.getpid(),'endpoint':'ws://localhost/private-secret'})
        value=bridge.status()
        self.assertEqual(value['status'],'ready')
        self.assertNotIn('private-secret',json.dumps(value));self.assertNotIn('endpoint',value)
        with patch.object(bridge,'process_alive',return_value=False):self.assertEqual(bridge.status()['status'],'closed')
    def test_navigation_and_resource_requests_are_scoped(self):
        for url in ('https://zujuan.xkw.com/gzsx/','https://sso.zxxk.com/login','about:blank'):
            self.assertTrue(bridge.allowed_navigation(url))
        for url in ('https://example.com','http://zujuan.xkw.com','https://zujuan.xkw.com:9443/','https://zujuan.xkw.com.evil.test/'):
            self.assertFalse(bridge.allowed_navigation(url))
        raw=Mock();request=bridge.ScopedRequest(raw)
        request.get('https://static.zxxk.com/formula.png')
        with self.assertRaises(NeedAction):request.get('https://unrelated.invalid/private')
        self.assertEqual(raw.get.call_count,1)
    def test_only_owned_pages_are_closed_and_unrelated_page_events_are_ignored(self):
        raw=Mock();api=Mock();user=Mock();owned=Mock();owned.is_closed.return_value=False
        raw.new_page.return_value=owned;context=bridge.ChromeContext(raw,api)
        listener=Mock();context.on('page',listener)
        context.new_page();other=Mock();other.opener.return_value=None
        context._popup(other)
        self.assertEqual(context.pages,[owned]);listener.assert_called_once_with(owned)
        context.close();owned.close.assert_called_once();other.close.assert_not_called();user.close.assert_not_called();raw.close.assert_not_called();api.dispose.assert_called_once()
    def test_disconnected_bridge_never_falls_back_to_new_automated_browser(self):
        engine=Mock()
        with self.assertRaises(NeedAction) as captured:
            with bridge.browser(engine):pass
        self.assertEqual(captured.exception.status,'needs_browser_connection')
        engine.chromium.launch.assert_not_called();engine.chromium.connect.assert_not_called()
    def test_connector_does_not_use_another_projects_auto_approval_token(self):
        with patch.dict(os.environ,{'PLAYWRIGHT_MCP_EXTENSION_TOKEN':'do-not-use','PWTEST_FAKE':'do-not-use'}),patch.object(bridge.subprocess,'Popen') as launch:
            bridge.connect()
        env=launch.call_args.kwargs['env']
        self.assertNotIn('PLAYWRIGHT_MCP_EXTENSION_TOKEN',env);self.assertNotIn('PWTEST_FAKE',env)
        self.assertEqual(launch.call_args.kwargs['stdout'],subprocess.DEVNULL)
    def test_verification_releases_debugger_and_cleanup_preserves_detail_tab(self):
        raw=Mock();api=Mock();page=Mock();page.is_closed.return_value=False
        raw.new_page.return_value=page;context=bridge.ChromeContext(raw,api,'task1');context.new_page()
        from awe.course_bank import check_browser_access
        with patch('awe.course_bank.check_page',side_effect=NeedAction('needs_login','验证')):
            with self.assertRaises(NeedAction) as error:check_browser_access(context,page)
        self.assertEqual(error.exception.status,'needs_manual_verification')
        self.assertEqual((bridge.private_root()/'chrome-disconnect').read_text('utf-8'),'manual_verification')
        record=json.loads(context.handoff_path.read_text('utf-8'))
        self.assertEqual(set(record),{'marker'});self.assertEqual(len(record['marker']),32)
        page.goto.assert_not_called();page.reload.assert_not_called();page.wait_for_timeout.assert_not_called()
        context.release_page(page);context.close()
        page.close.assert_not_called();page.unroute.assert_called_once();api.dispose.assert_called_once()
    def test_reconnection_checks_only_marked_task_page_before_any_navigation(self):
        raw=Mock();api=Mock();page=Mock();other=Mock()
        for p in (page,other):p.url='https://zujuan.xkw.com/gzsx/';p.is_closed.return_value=False
        marker='a'*32;page.evaluate.return_value=marker;other.evaluate.return_value=None
        raw.pages=[other,page];context=bridge.ChromeContext(raw,api,'task1')
        atomic_json(context.handoff_path,{'marker':marker})
        with patch('awe.course_bank.check_page') as check:context.restore_pending()
        check.assert_called_once_with(page);self.assertIs(context.new_page(),page)
        raw.new_page.assert_not_called();page.goto.assert_not_called();page.reload.assert_not_called()
        self.assertFalse(context.handoff_path.exists());context.close();other.close.assert_not_called()
    def test_reconnection_while_challenge_remains_hands_page_back_again(self):
        raw=Mock();api=Mock();page=Mock();page.url='https://zujuan.xkw.com/gzsx/';page.is_closed.return_value=False
        page.evaluate.return_value='a'*32;raw.pages=[page]
        context=bridge.ChromeContext(raw,api,'task1');atomic_json(context.handoff_path,{'marker':'a'*32})
        with patch('awe.course_bank.check_page',side_effect=NeedAction('needs_login','仍需验证')):
            with self.assertRaises(NeedAction) as error:context.restore_pending()
        self.assertEqual(error.exception.status,'needs_manual_verification')
        context.close();page.close.assert_not_called();page.goto.assert_not_called()
    def test_missing_retained_tab_does_not_adopt_unrelated_or_other_tasks_page(self):
        raw=Mock();other=Mock();other.url='https://zujuan.xkw.com/gzsx/';other.evaluate.return_value='b'*32
        raw.pages=[other];context=bridge.ChromeContext(raw,Mock(),'task1')
        atomic_json(context.handoff_path,{'marker':'a'*32})
        atomic_json(bridge.private_root()/'handoff-task2.json',{'marker':'c'*32})
        context.restore_pending();context.new_page()
        raw.new_page.assert_called_once();other.close.assert_not_called()
        self.assertTrue((bridge.private_root()/'handoff-task2.json').exists())
    def test_real_bundled_connector_preserves_host_browser_and_supports_downloads(self):
        from playwright.sync_api import sync_playwright
        node,core=bridge.runtime_paths();root=bridge.private_root();root.mkdir(parents=True)
        env={**os.environ,'AWE_CHROME_BRIDGE_TEST':'1'}
        helper=Path(bridge.__file__).with_name('bin')/'chrome-bridge.js'
        process=subprocess.Popen([str(node),str(helper),str(core),str(root),str(os.getpid()),'isolated-test'],env=env,
            stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        try:
            deadline=time.monotonic()+20
            while time.monotonic()<deadline:
                value=bridge.session()
                if value['status']=='ready':break
                if process.poll() is not None:self.fail('Bundled connector failed in isolated fixture mode: '+str(value))
                time.sleep(.1)
            self.assertEqual(bridge.session()['status'],'ready')
            with sync_playwright() as engine:
                with bridge.browser(engine) as context:
                    page=context.new_page()
                    page.route('https://zujuan.xkw.com/**',lambda route:route.fulfill(content_type='text/html',body='<h1>Offline bank fixture</h1><a download="fixture.docx" href="data:application/octet-stream;base64,dGVzdA==">Download</a>'))
                    page.goto('https://zujuan.xkw.com/gzsx/')
                    self.assertEqual(page.locator('h1').inner_text(),'Offline bank fixture')
                    with page.expect_download() as download:page.get_by_text('Download',exact=True).click()
                    target=self.root/'fixture.docx';download.value.save_as(target)
                    self.assertEqual(target.read_bytes(),b'test')
                    # An existing host tab remains outside this task's owned pages.
                    user=context.raw.new_page();user.set_content('<p>Existing host tab</p>')
                    from awe.course_bank import QuestionBank
                    bank=QuestionBank(context)
                    html='''<div class="subject-menu__title">高中数学</div><input type="checkbox" id="showAllInfo" checked>
                    <div class="tk-quest-item" questionid="12" bankid="11"><div class="exam-item__cnt">Offline question</div>
                    <div class="answer"><img src="data:image/png;base64,dGVzdA=="></div>
                    <button quesid="12" qdname="适中" qdvalue="0.65" qyname="单选题" questitle="Offline source"></button></div>'''
                    bank.page.route('https://zujuan.xkw.com/**',lambda route:route.fulfill(content_type='text/html; charset=utf-8',body=html))
                    bank.open_subject({'prefix':'gzsx','stage':'高中','subject':'数学'})
                    result=bank.search_page({'kind':'知识点','url':'https://zujuan.xkw.com/gzsx/zsd1/'},'适中')
                    self.assertEqual([q['id'] for q in result['questions']],['12'])
                    self.assertEqual(context.request.raw.storage_state()['cookies'],[])
                self.assertEqual(bridge.session()['status'],'ready')
                with bridge.browser(engine) as context:
                    self.assertEqual(context.pages,[])
                    self.assertTrue(any(p.locator('body').inner_text()=='Existing host tab' for p in context.raw.pages))
                # A real DOM challenge is handed off without polling or closing
                # its tab. Only helper shutdown is stubbed so this isolated host
                # remains available to simulate the user's verification.
                challenge='<p>请完成安全验证</p>'
                with bridge.browser(engine,task_id='verification') as context:
                    retained=context.new_page()
                    retained.route('https://zujuan.xkw.com/**',lambda route:route.fulfill(content_type='text/html; charset=utf-8',body=challenge))
                    retained.goto('https://zujuan.xkw.com/gzsx/')
                    from awe.course_bank import check_browser_access
                    with patch.object(bridge,'disconnect') as detach:
                        with self.assertRaises(NeedAction) as error:check_browser_access(context,retained)
                    self.assertEqual(error.exception.status,'needs_manual_verification');detach.assert_called_once_with('manual_verification')
                host=engine.chromium.connect(bridge.session()['endpoint'])
                try:
                    retained=next(p for p in host.contexts[0].pages if p.url=='https://zujuan.xkw.com/gzsx/')
                    self.assertIn('请完成安全验证',retained.locator('body').inner_text())
                    retained.set_content('<div class="subject-menu__title">高中数学</div>')
                finally:host.close()
                with bridge.browser(engine,task_id='verification') as context:
                    retained=context.new_page()
                    self.assertEqual(retained.locator('body').inner_text(),'高中数学')
                    self.assertEqual(len(context.pages),1)
                    self.assertFalse(context.handoff_path.exists())
        finally:
            bridge.disconnect()
            try:process.wait(timeout=8)
            except subprocess.TimeoutExpired:process.terminate();process.wait(timeout=5)


if __name__=='__main__':unittest.main()
