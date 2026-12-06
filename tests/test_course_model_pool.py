"""全局请求上限、统一退让、停止及用量统计的行为验证。"""
import json,tempfile,threading,time,unittest
from pathlib import Path
from unittest.mock import Mock,patch
import requests
from awe.course_ai import ModelClient,save_settings,load_settings,public_settings
from awe.course_core import NeedAction
from awe.course_model_pool import ModelRequestPool


SETTINGS={'base_url':'https://example.invalid','model':'offline','api_key':'test-only','review_workers':4}


def response(status=200,data=None,headers=None):
    value=Mock(status_code=status,ok=status==200,headers=headers or {})
    value.json.return_value=data if data is not None else {'usage':{'prompt_tokens':10,'completion_tokens':5,'total_tokens':15}}
    return value


class RequestPoolTests(unittest.TestCase):
    def test_settings_validate_and_roundtrip_without_exposing_secret(self):
        with tempfile.TemporaryDirectory() as raw:
            path=Path(raw)/'settings.json'
            for value in (1,2,3,4):
                result=save_settings({**SETTINGS,'review_workers':value},path)
                self.assertEqual(result['review_workers'],value);self.assertNotIn('api_key',result)
                self.assertEqual(ModelClient(load_settings(path)).review_concurrency(),value)
            before=path.read_bytes()
            for value in (0,5,-1,2.,True,'4',None):
                with self.assertRaises(ValueError):save_settings({'review_workers':value},path)
                self.assertEqual(before,path.read_bytes())
            path.write_text(json.dumps({key:value for key,value in SETTINGS.items() if key!='review_workers'}),encoding='utf-8')
            self.assertEqual(public_settings(path)['review_workers'],2)

    def test_all_clients_share_a_four_request_ceiling(self):
        pool=ModelRequestPool();first_four=threading.Event();release=threading.Event()
        active=0;peak=0;lock=threading.Lock();errors=[]
        def send(*args,**kwargs):
            nonlocal active,peak
            with lock:
                active+=1;peak=max(peak,active)
                if active==4:first_four.set()
            try:release.wait(3);return response()
            finally:
                with lock:active-=1
        def call():
            try:ModelClient(SETTINGS).request('POST','/chat/completions',json={})
            except Exception as error:errors.append(error)
        with patch('awe.course_ai.REQUEST_POOL',pool),patch('awe.course_ai.requests.request',side_effect=send):
            threads=[threading.Thread(target=call) for _ in range(9)]
            for item in threads:item.start()
            try:self.assertTrue(first_four.wait(3));self.assertEqual(peak,4)
            finally:
                release.set()
                for item in threads:item.join(3)
        self.assertFalse(errors);self.assertTrue(all(not item.is_alive() for item in threads));self.assertEqual(peak,4)

    def test_an_older_two_slot_lease_keeps_its_ceiling_until_released(self):
        pool=ModelRequestPool();old,_=pool.acquire(2);new,_=pool.acquire(4)
        self.assertEqual(pool.effective_limit(4),2)
        pool.release(old);self.assertEqual(pool.effective_limit(4),4);pool.release(new)

    def test_cooldown_lowers_all_clients_then_recovers_after_successes(self):
        now=[10.];pool=ModelRequestPool(clock=lambda:now[0]);ticket,_=pool.acquire(4)
        pool.release(ticket,backoff=8);self.assertEqual(pool.effective_limit(4),3)
        self.assertEqual(pool.not_before,18.)
        now[0]=19.
        for _ in range(8):
            ticket,_=pool.acquire(4);pool.release(ticket,success=True)
        self.assertEqual(pool.effective_limit(4),4)

    def test_first_failure_lowers_the_actual_configured_limit(self):
        for configured in (2,3,4):
            with self.subTest(configured=configured):
                now=[10.];pool=ModelRequestPool(clock=lambda:now[0]);ticket,_=pool.acquire(configured)
                pool.release(ticket,backoff=1)
                self.assertEqual(pool.effective_limit(configured),configured-1)
                now[0]=12.
                for _ in range(8):
                    ticket,_=pool.acquire(configured);pool.release(ticket,success=True)
                self.assertEqual(pool.effective_limit(configured),configured)

    def test_default_two_client_really_reduces_to_one_after_a_rate_limit(self):
        pool=ModelRequestPool();client=ModelClient({**SETTINGS,'review_workers':2})
        with patch('awe.course_ai.REQUEST_POOL',pool),patch('awe.course_ai.requests.request',return_value=response(429,headers={'Retry-After':'120'})):
            with self.assertRaises(NeedAction):client.request('POST','/chat/completions')
            self.assertEqual(client.effective_review_concurrency(),1)

    def test_waiting_request_can_be_cancelled_without_sending_http(self):
        pool=ModelRequestPool();ticket,_=pool.acquire(1);client=ModelClient(SETTINGS)
        client.cancel=threading.Event();client.cancel.set()
        try:
            with patch('awe.course_ai.REQUEST_POOL',pool),patch('awe.course_ai.requests.request') as send:
                with self.assertRaises(NeedAction) as caught:client.request('POST','/chat/completions')
                self.assertEqual(caught.exception.status,'task_paused');send.assert_not_called()
        finally:pool.release(ticket)

    def test_429_retries_once_and_usage_is_accounted(self):
        pool=ModelRequestPool();client=ModelClient(SETTINGS)
        original=pool.release
        def release(ticket,**kwargs):
            original(ticket,**kwargs)
            with pool.condition:pool.not_before=0
        with patch('awe.course_ai.REQUEST_POOL',pool),patch.object(pool,'release',side_effect=release),patch(
            'awe.course_ai.requests.request',side_effect=[response(429),response()]) as send:
            client.request('POST','/chat/completions')
        self.assertEqual(send.call_count,2);self.assertEqual(client.request_metrics['http_retries'],1)
        self.assertEqual(client.request_metrics['rate_limits'],1);self.assertEqual(client.request_metrics['total_tokens'],15)
        self.assertEqual(client.review_concurrency(),4)
        self.assertEqual(pool.adaptive_limit,3);self.assertNotIn('api_key',client.request_metrics)

    def test_long_retry_after_does_not_start_an_immediate_retry(self):
        pool=ModelRequestPool();client=ModelClient(SETTINGS)
        with patch('awe.course_ai.REQUEST_POOL',pool),patch('awe.course_ai.requests.request',return_value=response(429,headers={'Retry-After':'120'})) as send:
            with self.assertRaises(NeedAction):client.request('POST','/chat/completions')
        self.assertEqual(send.call_count,1);self.assertGreater(pool.not_before-time.monotonic(),115)

    def test_stop_after_rate_limit_prevents_a_second_http_request(self):
        pool=ModelRequestPool();client=ModelClient(SETTINGS);client.cancel=threading.Event()
        def send(*args,**kwargs):client.cancel.set();return response(429)
        with patch('awe.course_ai.REQUEST_POOL',pool),patch('awe.course_ai.requests.request',side_effect=send) as http:
            with self.assertRaises(NeedAction) as caught:client.request('POST','/chat/completions')
        self.assertEqual(caught.exception.status,'task_paused');self.assertEqual(http.call_count,1)

    def test_timeout_retry_is_bounded_and_billing_errors_are_not_retried(self):
        for failure,expected in ((requests.Timeout(),2),(response(402),1),(response(401),1)):
            with self.subTest(failure=type(failure).__name__,status=getattr(failure,'status_code',None)):
                pool=ModelRequestPool();client=ModelClient(SETTINGS);original=pool.release
                def release(ticket,**kwargs):
                    original(ticket,**kwargs)
                    with pool.condition:pool.not_before=0
                effect=failure if isinstance(failure,Exception) else lambda *args,**kwargs:failure
                with patch('awe.course_ai.REQUEST_POOL',pool),patch.object(pool,'release',side_effect=release),patch('awe.course_ai.requests.request',side_effect=effect) as send:
                    with self.assertRaises(NeedAction):client.request('POST','/chat/completions')
                self.assertEqual(send.call_count,expected)
