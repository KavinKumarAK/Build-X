from types import SimpleNamespace
from unittest.mock import patch
import requests
from django.test import SimpleTestCase, override_settings
from . import judge


@override_settings(JUDGE_URL='https://judge0-ce.p.rapidapi.com/', JUDGE_TOKEN='unused')
@patch.dict('os.environ', RAPIDAPI_KEY='example')
class RapidTests(SimpleTestCase):
    def run_sample(self):
        problem = SimpleNamespace(time_limit_ms=2000, memory_limit_mb=256)
        return judge.batch(problem, 'python', 'print(4)', [{'input_data': '2'}])

    @patch('event.judge.requests.Session')
    def test_batch_and_poll(self, session):
        client = session.return_value.__enter__.return_value
        client.post.return_value.json.return_value = [{'token':'abc'}]
        client.get.return_value.json.return_value = {'submissions':[
            {'token':'abc','status':{'id':3},'stdout':'4'}]}
        self.assertEqual(self.run_sample()[0]['stdout'],'4')
        client.headers.update.assert_called_once_with({
            'X-RapidAPI-Key':'example','X-RapidAPI-Host':'judge0-ce.p.rapidapi.com'})
        for method in (client.post,client.get):
            self.assertEqual(method.call_args.args[0], 'https://judge0-ce.p.rapidapi.com/submissions/batch')
            self.assertFalse(method.call_args.kwargs['allow_redirects'])

    @patch.dict('os.environ', RAPIDAPI_KEY='')
    def test_missing_key(self):
        with self.assertRaisesRegex(judge.JudgeUnavailable,'Missing'):
            self.run_sample()

    def test_wrong_host(self):
        with self.assertRaises(judge.JudgeUnavailable):
            judge._headers('https://other.invalid')

    @patch('event.judge.requests.Session')
    def test_gateway_errors(self, session):
        response = session.return_value.__enter__.return_value.post.return_value
        response.raise_for_status.side_effect = requests.HTTPError()
        for code in [401,403,429,502]:
            response.status_code = code
            with self.assertRaisesRegex(judge.JudgeUnavailable, str(code)):
                self.run_sample()
