from datetime import timedelta
from tempfile import TemporaryDirectory
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from registration.models import Registration
from .models import Contest, Problem, Submission, LeaderboardEntry
from .services import create_problem_test_case
from .judge import verdict


@override_settings(JUDGE_URL='http://judge.invalid', BUILD_X_TRUST_JUDGE=True, BUILD_X_PYTHON_ENGINE='judge0')
@patch.dict('os.environ', RAPIDAPI_KEY='', BUILD_X_SAMPLE_ENGINE='')
class ArenaTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(override_settings(PROBLEMS_ROOT=tmp.name))
        self.user = get_user_model().objects.create_user('Alex_22C01')
        self.staff = get_user_model().objects.create_user('Coord_01', is_staff=True)
        self.client.force_login(self.user)
        self.c = Contest.objects.create(Contest_Name='Round', start_time=timezone.now()-timedelta(hours=1),
                                        end_time=timezone.now()+timedelta(hours=1))
        self.reg = Registration.objects.create(contest=self.c, Reg_No='22C01')
        self.p = Problem.objects.create(contest=self.c, title='Sum', description='Add')
        create_problem_test_case(self.p, '2', '4', 10, True)
        create_problem_test_case(self.p, 'secret', 'hidden', 20, False)
        self.url = f'/api/problems/{self.p.pk}/'

    def post(self, mode='submissions', language='python'):
        return self.client.post(self.url+mode+'/', {'language': language, 'source_code': 'print(4)'},
                                content_type='application/json')

    def test_pages(self):
        code_page = self.client.get(f'/contests/{self.c.pk}/code/')
        self.assertContains(code_page, 'Compile and Run')
        self.assertContains(code_page, 'Submit Code')
        self.assertContains(code_page, 'Submit All')
        self.assertNotContains(code_page, '/standings/')
        self.assertEqual(self.client.get('/standings/').status_code, 302)
        self.assertNotContains(self.client.get('/contests/'), '/standings/')
        self.client.force_login(self.staff)
        self.assertContains(self.client.get('/standings/'), 'Penalty (Time)')
        self.assertContains(self.client.get('/manage/contests/'), 'Leaderboard')

    @patch('event.judge.requests.Session')
    def test_batches(self, session):
        client = session.return_value.__enter__.return_value
        for mode, outputs in [('runs', ['4']), ('submissions', ['4','hidden']), ('submissions',['4','secret'])]:
            tokens = [{'token': str(i)} for i in range(len(outputs))]
            client.post.return_value.json.return_value = tokens
            client.get.return_value.json.return_value = {'submissions': [
                dict(token=str(i), stdout=value, status={'id':3}) for i,value in enumerate(outputs)][::-1]}
            r = self.post(mode)
            self.assertIn(r.status_code, (200,201), r.content)
            self.assertEqual(len(client.post.call_args.kwargs['json']['submissions']), len(outputs))
            self.assertNotIn(b'secret', r.content)
            self.assertNotIn(b'hidden', r.content)
            if mode == 'runs':
                self.assertFalse(Submission.objects.exists())
        self.assertEqual(r.json()['score'],10)
        self.assertEqual(Submission.objects.first().test_results.count(),2)
        self.assertEqual(LeaderboardEntry.objects.get().total_score,30)
        self.c.freeze_leaderboard_at = timezone.now()-timedelta(minutes=1)
        self.c.save()
        for path in ['/api/leaderboard/', f'/api/contests/{self.c.pk}/leaderboard/']:
            self.assertEqual(self.client.get(path).status_code, 403)
        self.client.force_login(self.staff)
        for path in ['/api/leaderboard/', f'/api/contests/{self.c.pk}/leaderboard/']:
            self.assertEqual(self.client.get(path).json()['rows'], [])
        self.c.Contest_State = False
        self.c.save()
        self.assertEqual(self.client.get('/api/leaderboard/').json()['rows'][0]['score'], 30)
        self.client.force_login(self.user)
        self.assertEqual(self.post().status_code, 403)

    @override_settings(JUDGE_URL='')
    def test_access(self):
        self.assertEqual(self.post().status_code,503)
        self.assertFalse(Submission.objects.exists())
        self.assertEqual(self.post(language='ruby').status_code,400)
        self.reg.delete()
        self.assertEqual(self.post().status_code,403)
        self.client.logout()
        self.assertEqual(self.post().status_code,401)

    def test_errors(self):
        for code, message, expected in [(6,'','COMPILATION_ERROR'),(5,'','TIME_LIMIT_EXCEEDED'),
             (11,'','RUNTIME_ERROR'),(11,'Memory limit exceeded','MEMORY_LIMIT_EXCEEDED')]:
            self.assertEqual(verdict({'status':{'id':code}, 'message':message}, {}, 64),expected)

    def test_combined_scores(self):
        other = get_user_model().objects.create_user('Bo_22C02')
        closed = Contest.objects.create(Contest_Name='Past', Contest_State=False)
        problem = Problem.objects.create(contest=closed, title='Old', description='Old')
        for p, user, score in [(problem,self.user,8),(self.p,self.user,4),(self.p,other,10)]:
            Submission.objects.create(user=user, problem=p, contest=p.contest,
                                      status='ACCEPTED', score=score, max_score=score, source_code='x')
        self.client.force_login(self.staff)
        overall = self.client.get('/api/leaderboard/').json()['rows']
        current = self.client.get(f'/api/contests/{self.c.pk}/leaderboard/').json()['rows']
        self.assertEqual([r['score'] for r in overall], [12, 10])
        self.assertEqual([r['score'] for r in current], [10, 4])
        self.assertEqual(overall[0]['solved'], 2)

    @patch('event.wandbox.requests.Session')
    @patch('event.judge.evaluate')
    def test_public_samples_only(self, original, mock_session):
        from . import wandbox
        client = mock_session.return_value.__enter__.return_value
        client.post.return_value.status_code = 200
        client.post.return_value.json.return_value = dict(status='0', program_output='4\n')
        with patch.dict('os.environ', BUILD_X_SAMPLE_ENGINE='wandbox'):
            self.assertContains(self.client.get(f'/contests/{self.c.pk}/code/'), 'Wandbox')
            resp = self.post('runs')
            self.assertEqual(resp.json()['status'], 'ACCEPTED')
            original.assert_not_called()
            self.assertEqual(client.post.call_count, 1)
            self.assertNotIn('secret', str(client.post.call_args))
            self.assertFalse(Submission.objects.exists())
            with self.assertRaises(wandbox.SampleError):
                wandbox.evaluate('python', 'print(4)', [{'is_public': False}])
            from .judge import JudgeUnavailable
            original.side_effect = JudgeUnavailable()
            self.assertEqual(self.post().status_code, 503)
            original.assert_called_once()
            self.assertEqual(client.post.call_count, 1)

    @override_settings(DEBUG=True, BUILD_X_TRUST_JUDGE=False)
    @patch('event.wandbox.requests.Session')
    def test_demo(self, session):
        from . import wandbox
        client = session.return_value.__enter__.return_value
        response = client.post.return_value
        response.status_code = 200
        with patch.dict('os.environ', BUILD_X_SAMPLE_ENGINE='wandbox',
                        BUILD_X_WANDBOX_DEMO_PROBLEM=str(self.p.pk)):
            with override_settings(DEBUG=False):
                self.assertFalse(wandbox.demo_enabled(self.p))
            self.assertContains(self.client.get(f'/contests/{self.c.pk}/code/'), 'Demo mode')
            response.json.return_value = dict(status='0', program_output='4')
            preview = self.post().json()
            self.assertTrue(preview['preview'])
            self.assertEqual(preview['score'], 10)
            self.assertEqual(client.post.call_count, 1)
            self.assertNotIn('secret', str(client.post.call_args))
            self.assertFalse(Submission.objects.exists())
            from .services import delete_problem_test_case
            delete_problem_test_case(self.p, self.p.test_cases.get(is_public=False))
            create_problem_test_case(self.p, '3', '6', 20, True)
            for last, score in [('0', 10), ('6', 30)]:
                response.json.side_effect = [dict(status='0', program_output=v) for v in ('4',last)]
                result = self.post()
                self.assertEqual(result.status_code,201)
                self.assertEqual(result.json()['score'], score)
                self.assertEqual(LeaderboardEntry.objects.get().total_score, score)
                self.assertEqual(Submission.objects.first().test_results.count(), 2)
            response.status_code = 502
            self.assertEqual(self.post().status_code,503)
            self.assertEqual(Submission.objects.count(),2)

    @patch('event.judge.requests.Session')
    def test_language_matrix(self, session):
        from .forms import ContestManageForm
        from .languages import CATALOG, ALL_CODES
        from .management.commands.check_languages import PROGRAMS
        form = ContestManageForm()
        form.cleaned_data = {'allowed_languages': 'all'}
        self.c.allowed_languages = form.clean_allowed_languages()
        self.assertEqual(self.c.allowed_languages, ALL_CODES)
        self.c.full_clean(exclude=['Contest_Link', 'Contest_Date'])
        self.c.save()
        self.assertEqual(len(CATALOG), 23)
        self.assertNotIn('kotlin', CATALOG)
        self.assertEqual(set(PROGRAMS), set(CATALOG))
        page = self.client.get(f'/contests/{self.c.pk}/code/')
        remote = session.return_value.__enter__.return_value
        for code, (label, ident) in CATALOG.items():
            self.assertContains(page, f'value="{code}">{label}</option>')
            for action, outputs in [('runs', ['4']), ('submissions', ['4', 'hidden'])]:
                with self.subTest(language=code, action=action):
                    remote.post.return_value.json.return_value = [
                        {'token': str(i)} for i in range(len(outputs))]
                    remote.get.return_value.json.return_value = {'submissions': [
                        dict(token=str(i), status={'id': 3}, stdout=value)
                        for i, value in enumerate(outputs)]}
                    response = self.post(action, code)
                    self.assertEqual(response.status_code, 200 if action == 'runs' else 201)
                    batch = remote.post.call_args.kwargs['json']['submissions']
                    self.assertEqual([item['language_id'] for item in batch], [ident]*len(outputs))
                    self.assertNotIn(b'hidden', response.content)
                    if action == 'submissions':
                        self.assertEqual(Submission.objects.get(language=code).score, 30)

    @patch.dict('os.environ', BUILD_X_SAMPLE_ENGINE='wandbox')
    def test_additional_languages_do_not_use_wandbox(self):
        from .grading import route
        self.assertEqual(route('rust', self.p, False), 'judge0')
        with override_settings(BUILD_X_TRUST_JUDGE=False, DEBUG=True):
            with patch.dict('os.environ', BUILD_X_WANDBOX_DEMO_PROBLEM=str(self.p.pk)):
                for submit in (False, True):
                    self.assertEqual(route('rust', self.p, submit), 'unavailable')

    def test_judge_memory_evidence(self):
        row = {'status':{'id':11}, 'stderr':'Memory limit exceeded', 'memory':'24'}
        self.assertEqual(verdict(row, {}, 64), 'RUNTIME_ERROR')
        self.assertEqual(verdict({**row, 'memory':'65'}, {}, 64), 'MEMORY_LIMIT_EXCEEDED')
        self.assertEqual(verdict({**row, 'message':'Out of memory'}, {}, 64), 'MEMORY_LIMIT_EXCEEDED')

    @patch('event.judge.batch')
    def test_judge_failures_through_submission_api(self, batch):
        for code, msg, expected in [(6,'','COMPILATION_ERROR'),(5,'','TIME_LIMIT_EXCEEDED'),
                                    (11,'','RUNTIME_ERROR'),(11,'Memory limit exceeded','MEMORY_LIMIT_EXCEEDED')]:
            with self.subTest(expected=expected):
                batch.return_value = [dict(status={'id':code},message=msg,
                    compile_output=detail,stderr=detail) for detail in ['public', 'sensitive']]
                response = self.post()
                self.assertEqual(response.status_code, 201)
                self.assertEqual(response.json()['status'],expected)
                self.assertNotIn(b'sensitive',response.content)
                self.assertEqual(response.json()['score'],0)
        batch.return_value = [{'status':{'id':13}}]*2
        self.assertEqual(self.post().status_code,503)
        self.assertEqual(Submission.objects.count(),4)
