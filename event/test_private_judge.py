"""Integration tests use private synthetic cases, no external execution service."""
from datetime import timedelta
from tempfile import TemporaryDirectory
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from registration.models import Registration
from . import grading
from .local_judge import run_case
from .models import Contest, LeaderboardEntry, Problem, Submission
from .services import create_problem_test_case


@override_settings(BUILD_X_PYTHON_ENGINE='local', BUILD_X_TRUST_JUDGE=False)
@patch.dict('os.environ', BUILD_X_SAMPLE_ENGINE='wandbox', BUILD_X_WANDBOX_DEMO_PROBLEM='')
class PrivateJudgeTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(override_settings(PROBLEMS_ROOT=tmp.name, CACHE_DIR=tmp.name))
        self.student = get_user_model().objects.create_user('Dev_01')
        self.staff = get_user_model().objects.create_user('Judge_Staff', is_staff=True)
        self.client.force_login(self.student)
        self.contest = Contest.objects.create(Contest_Name='Practice', start_time=timezone.now()-timedelta(minutes=2))
        Registration.objects.create(contest=self.contest, Reg_No='01')
        self.problem = Problem.objects.create(contest=self.contest, title='Double', description='Double')
        create_problem_test_case(self.problem, '3', '6', 3, True)
        create_problem_test_case(self.problem, '2713', '5426', 27, False)
        self.api = f'/api/problems/{self.problem.pk}/submissions/'

    def send(self, source, key=''):
        return self.client.post(self.api, {'language':'python','source_code':source},
                                content_type='application/json', HTTP_IDEMPOTENCY_KEY=key)

    @patch('requests.Session.request', side_effect=AssertionError('Unexpected remote call'))
    def test_private_grade_and_own_history(self, _request):
        source = 'print(int(input())*2)'
        first = self.send(source, 'submit-1')
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(first.json()['score'], 30)
        self.assertEqual(first.json()['total'], 2)
        self.assertNotIn(b'5426', first.content)
        self.assertTrue(self.send(source, 'submit-1').json()['replay'])
        self.assertEqual(self.send('print(6)', 'submit-1').status_code, 409)
        self.assertEqual(Submission.objects.count(), 1)
        partial = self.send('print(6)')
        self.assertEqual(partial.json()['score'], 3)
        self.assertEqual(partial.json()['status'], 'WRONG_ANSWER')
        self.assertEqual(LeaderboardEntry.objects.get().total_score, 30)
        self.assertEqual(self.client.get('/api/leaderboard/').status_code, 403)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get('/api/leaderboard/').json()['rows'][0]['solved'], 1)
        self.client.force_login(self.student)
        self.assertEqual(Submission.objects.first().test_results.last().actual_output, '')
        url = f"/api/submissions/{first.json()['id']}/"
        detail = self.client.get(url)
        self.assertEqual(detail.json()['source_code'],source)
        for val in [b'2713',b'5426',b'actual_output',b'expected_output']:
            self.assertNotIn(val, detail.content)
        self.client.force_login(get_user_model().objects.create_user('Other_02'))
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_sandbox_limits(self):
        for code, expected in [
            ('print(', 'COMPILATION_ERROR'), ('1/0', 'RUNTIME_ERROR'),
            ('while True: pass', 'TIME_LIMIT_EXCEEDED'),
            ('a=bytearray(100000000)', 'MEMORY_LIMIT_EXCEEDED'),
        ]:
            with self.subTest(code=code):
                self.assertEqual(run_case(code,'',1500,64)['verdict'],expected)

    def test_wandbox_never_receives_private_inputs(self):
        with patch('requests.Session.request', side_effect=AssertionError('Unexpected remote call')):
            res = self.client.post(self.api, {'language':'java','source_code':'class Main {}'},
                                   content_type='application/json')
            self.assertEqual(res.status_code,503)
            self.assertFalse(Submission.objects.exists())

    @override_settings(BUILD_X_SLOTS=1)
    def test_concurrency_guards(self):
        for lease in [grading.lock(f'user-{self.student.pk}'), grading.lock('slot-0')]:
            with lease:
                self.assertEqual(self.send('pass').status_code,429)
        self.assertFalse(Submission.objects.exists())

    def test_stale_disk_visibility_fails_closed(self):
        self.problem.test_cases.filter(is_public=True).update(is_public=False)
        self.assertEqual(self.client.get(f'/contests/{self.contest.pk}/code/').status_code,409)
        self.assertEqual(self.send('pass').status_code,409)

    @override_settings(BUILD_X_TRUST_JUDGE=True, JUDGE_URL='https://judge.invalid',
                       JUDGE_LANGUAGES={'java':62, 'cpp':54, 'c':50})
    @patch.dict('os.environ', RAPIDAPI_KEY='')
    @patch('event.judge.requests.Session')
    def test_judge_contract(self, session):
        remote = session.return_value.__enter__.return_value
        remote.post.return_value.json.return_value = [{'token':'one'}, {'token':'two'}]
        for language, code in [('java',62),('cpp',54),('c',50)]:
            remote.get.return_value.json.return_value = {'submissions':[
                {'token':'one','status':{'id':3},'stdout':'6'},
                {'token':'two','status':{'id':3},'stdout':'5426'}]}
            res = self.client.post(self.api, {'language':language, 'source_code':'sample'},
                                   content_type='application/json')
            self.assertEqual(res.status_code,201)
            self.assertEqual(res.json()['score'],30)
            batch = remote.post.call_args.kwargs['json']['submissions']
            self.assertEqual([r['language_id'] for r in batch],[code]*2)
            self.assertEqual(batch[1]['cpu_time_limit'],2)
            self.assertEqual(batch[1]['memory_limit'],262144)
            self.assertFalse(batch[1]['enable_network'])
            self.assertNotIn(b'5426',res.content)

    def test_end_and_excluded_results(self):
        self.contest.end_time=timezone.now()-timedelta(seconds=1)
        self.contest.save()
        self.assertEqual(self.send('print(1)').status_code,403)
        for status in ('PENDING','RUNNING','DISQUALIFIED'):
            Submission.objects.create(problem=self.problem,contest=self.contest,user=self.student,
                                      source_code='pass',status=status)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get('/api/leaderboard/').json()['rows'], [])

    @patch.dict('os.environ', BUILD_X_SAMPLE_ENGINE='')
    @patch('requests.Session.request', side_effect=AssertionError('Unexpected external call'))
    def test_manual_local_editor(self, _request):
        url = f'/contests/{self.contest.pk}/code/'
        page = self.client.get(url)
        self.assertEqual(list(page.context['languages']), ['python'])
        self.assertNotContains(page, 'value="cpp"')
        self.contest.refresh_from_db()
        self.assertIn('cpp', self.contest.allowed_languages)

    @override_settings(
        BUILD_X_LOCAL_COMPILERS=True,
        BUILD_X_PYTHON_ENGINE='local',
        BUILD_X_TRUST_JUDGE=False,
    )
    @patch.dict('os.environ', BUILD_X_SAMPLE_ENGINE='')
    @patch('requests.Session.request', side_effect=AssertionError('Unexpected external call'))
    def test_local_compilers_compile_and_grade_c_cpp_java_js(self, _request):
        from .local_judge import has_compiler

        programs = {
            'c': (
                '#include <stdio.h>\n'
                'int main(void){ long long x; if(scanf("%lld",&x)==1) printf("%lld", x*2); return 0; }'
            ),
            'cpp': (
                '#include <iostream>\n'
                'int main(){ long long x; if(std::cin >> x) std::cout << (x*2); return 0; }'
            ),
            'java': (
                'class Solution { public static void main(String[] args){ '
                'long x = new java.util.Scanner(System.in).nextLong(); System.out.println(x * 2); } }'
            ),
            'javascript': (
                'const n = Number(require("fs").readFileSync(0, "utf8").trim()); console.log(n * 2);'
            ),
        }
        broken_programs = {
            'c': '#include <stdio.h>\nint main(void){ int x = ; return 0; }',
            'cpp': '#include <iostream>\nint main(){ std::cout << undeclared_var << "\\n"; }',
            'java': 'public class BrokenMain { public static void main(String[] args){ int x = ; } }',
            'javascript': 'function broken( { return 1; }',
        }

        self.contest.allowed_languages = 'python,cpp,c,java,javascript'
        self.contest.save(update_fields=['allowed_languages'])

        page = self.client.get(f'/contests/{self.contest.pk}/code/')
        self.assertEqual(page.status_code, 200)
        run_url = f'/api/problems/{self.problem.pk}/runs/'

        for lang, valid_code in programs.items():
            if not has_compiler(lang):
                continue
            with self.subTest(language=lang):
                self.assertIn(lang, page.context['languages'])

                run_res = self.client.post(
                    run_url,
                    {'language': lang, 'source_code': valid_code},
                    content_type='application/json',
                )
                self.assertEqual(run_res.status_code, 200, run_res.content)
                self.assertEqual(run_res.json()['status'], 'ACCEPTED')

                sub_res = self.client.post(
                    self.api,
                    {'language': lang, 'source_code': valid_code},
                    content_type='application/json',
                )
                self.assertEqual(sub_res.status_code, 201, sub_res.content)
                payload = sub_res.json()
                self.assertEqual(payload['status'], 'ACCEPTED')
                self.assertEqual(payload['score'], 30)
                self.assertNotIn(b'5426', sub_res.content)

                err_res = self.client.post(
                    run_url,
                    {'language': lang, 'source_code': broken_programs[lang]},
                    content_type='application/json',
                )
                self.assertEqual(err_res.status_code, 200, err_res.content)
                err_payload = err_res.json()
                self.assertEqual(err_payload['status'], 'COMPILATION_ERROR')
                self.assertTrue(err_payload['compiler'])
