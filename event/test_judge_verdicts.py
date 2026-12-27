from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests
from django.test import SimpleTestCase, override_settings

from . import judge


@override_settings(JUDGE_URL='http://judge.invalid', JUDGE_LANGUAGES={'python':71})
@patch.dict('os.environ', RAPIDAPI_KEY='')
class VerdictRegression(SimpleTestCase):
    problem = SimpleNamespace(time_limit_ms=1500, memory_limit_mb=64)
    case = dict(id=1, input_data='3', expected_output='6', marks=1, is_public=True)
    syntax = '  File "script.py", line 2\n    \n          ^\nSyntaxError: unexpected EOF while parsing\n'

    @patch('event.judge.batch')
    def test_parser_error_and_hidden_diagnostics(self, batch):
        batch.return_value = [dict(status={'id':11}, stderr=self.syntax),
                              dict(status={'id':11}, stderr=self.syntax.rstrip()+' sensitive')]
        results, compiler = judge.evaluate(self.problem, 'python', 'print(',
                                           [self.case, dict(self.case, id=2, is_public=False)])
        self.assertEqual(compiler, self.syntax)
        self.assertTrue(all(x['verdict']=='COMPILATION_ERROR' and not x['error_output'] for x in results))

    def test_runtime_syntax_exception(self):
        row = dict(status={'id':11}, stderr='Traceback (most recent call last):\n'+self.syntax)
        self.assertEqual(judge.verdict(row, self.case, 65536, 'python'), 'RUNTIME_ERROR')
        self.assertEqual(judge.verdict(dict(row,stderr=self.syntax),self.case,65536,'c'),'RUNTIME_ERROR')

    def test_confirmed_and_ambiguous_kills(self):
        row = dict(status={'id':11},stderr='run: line 1:  3 Killed  python3 script.py')
        for extra, verdict in [
                ({}, 'RUNTIME_ERROR'), (dict(exit_code=137,memory=8192),'RUNTIME_ERROR'),
                (dict(exit_code=137,memory=65536),'MEMORY_LIMIT_EXCEEDED'),
                (dict(exit_signal=9,memory=65520),'MEMORY_LIMIT_EXCEEDED'),
                (dict(status={'id':5},exit_signal=9,memory=65536),'TIME_LIMIT_EXCEEDED')]:
            self.assertEqual(judge.verdict({**row,**extra}, self.case, 65536, 'python'),verdict)

    @patch('event.judge.time.sleep')
    @patch('event.judge.requests.Session')
    def test_timeout_followed_by_confirmed_tle(self, session, sleep):
        client = session.return_value.__enter__.return_value
        client.post.return_value.json.return_value = [{'token':'t'}]
        response = Mock()
        response.json.return_value = {'submissions':[dict(token='t',status={'id':5})]}
        client.get.side_effect = [requests.ReadTimeout(), response]
        result, _ = judge.evaluate(self.problem,'python','while True: pass',[self.case])
        self.assertEqual(result[0]['verdict'],'TIME_LIMIT_EXCEEDED')
        client.post.assert_called_once()
        self.assertEqual(client.get.call_count,2)

    @patch('event.judge.time.monotonic',side_effect=[0,1,100])
    @patch('event.judge.time.sleep')
    @patch('event.judge.requests.Session')
    def test_timeout_is_not_a_verdict(self, session, sleep, clock):
        client = session.return_value.__enter__.return_value
        client.post.return_value.json.return_value = [{'token':'t'}]
        client.get.side_effect = requests.ReadTimeout()
        with self.assertRaises(judge.JudgeUnavailable):
            judge.batch(self.problem,'python','pass',[self.case])
        client.post.assert_called_once()

    @patch('event.judge.requests.Session')
    def test_no_duplicate_post(self, session):
        client = session.return_value.__enter__.return_value
        client.post.side_effect = requests.ReadTimeout()
        with self.assertRaises(judge.JudgeUnavailable):
            judge.evaluate(self.problem,'python','pass',[self.case])
        client.post.assert_called_once()
