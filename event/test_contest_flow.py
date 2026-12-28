"""End-to-end synthetic contest checks. External calls require the explicit verify launcher."""
import os
from datetime import timedelta
from tempfile import TemporaryDirectory
from unittest import skipUnless

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from registration.models import Registration
from .languages import ALL_CODES
from .models import Contest, Problem, Submission, LeaderboardEntry
from .services import create_problem_test_case

LIVE = os.getenv('BUILD_X_VERIFY_VM') == '1'
DOUBLE = 'print(int(input()) * 2)'


class ContestFlow(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(override_settings(
            CACHE_DIR=root, PROBLEMS_ROOT=root,
            BUILD_X_PYTHON_ENGINE='judge0' if LIVE else 'local',
            BUILD_X_TRUST_JUDGE=LIVE))
        if LIVE:
            self.assertEqual(settings.JUDGE_URL, 'http://127.0.0.1:2358')
            self.assertTrue(settings.JUDGE_TOKEN)
        self.players = [get_user_model().objects.create_user(f'Student_{n}') for n in ('01','02')]
        self.staff = get_user_model().objects.create_user('Staff_Coord', is_staff=True)
        self.client.force_login(self.players[0])
        self.now = timezone.now()
        self.round = Contest.objects.create(Contest_Name='Practice',
            start_time=self.now-timedelta(hours=1), end_time=self.now+timedelta(hours=1),
            allowed_languages=ALL_CODES+',kotlin')
        for number in ('01','02'):
            Registration.objects.create(contest=self.round, Reg_No=number)
        self.problem = Problem.objects.create(contest=self.round, title='Double', description='Double')
        create_problem_test_case(self.problem, '3', '6', 3, True)
        create_problem_test_case(self.problem, '2713', '5426', 27, False)
        self.board = f'/api/contests/{self.round.pk}/leaderboard/'

    def post(self, source, language='python', mode='submissions', expected=201):
        response = self.client.post(f'/api/problems/{self.problem.pk}/{mode}/',
            {'language':language, 'source_code':source}, content_type='application/json')
        self.assertEqual(response.status_code, expected, response.content)
        self.assertNotIn(b'5426', response.content)
        return response.json()

    def standings(self, url):
        current_user = self.client.session.get('_auth_user_id')
        self.client.force_login(self.staff)
        rows = [(r['rank'], r['name'], r['score'], r['solved'])
                for r in self.client.get(url).json()['rows']]
        if current_user:
            self.client.force_login(get_user_model().objects.get(pk=current_user))
        return rows

    def test_legacy_contest_cannot_run_disabled_language(self):
        self.assertNotContains(self.client.get(f'/contests/{self.round.pk}/code/'), 'value="kotlin"')
        for action in ('runs', 'submissions'):
            self.post('fun main() {}', 'kotlin', action, 400)
        self.assertFalse(Submission.objects.exists())

    def test_two_users_best_score_freeze_closure_and_overall(self):
        self.assertEqual(self.post(DOUBLE, mode='runs', expected=200)['status'], 'ACCEPTED')
        self.assertFalse(Submission.objects.exists())
        self.assertEqual(self.post('print(6)')['score'], 3)
        self.round.freeze_leaderboard_at = timezone.now()
        self.round.save()
        self.client.force_login(self.players[1])
        self.assertEqual(self.post(DOUBLE)['score'], 30)
        self.assertEqual(self.post('print(0)')['score'], 0)
        first = [(1,'Student_01',3,0)]
        self.assertEqual(self.standings(self.board), first)
        self.assertEqual(self.standings('/api/leaderboard/'), first)
        self.round.freeze_leaderboard_at = None
        self.round.save()
        final = [(1,'Student_02',30,1),(2,'Student_01',3,0)]
        self.assertEqual(self.standings(self.board), final)
        self.assertEqual(LeaderboardEntry.objects.get(user=self.players[1]).total_score, 30)
        past = Contest.objects.create(Contest_Name='Previous', Contest_State=False,
            start_time=self.now-timedelta(days=2),end_time=self.now-timedelta(days=1))
        other = Problem.objects.create(contest=past,title='Bonus',description='Bonus')
        Submission.objects.create(contest=past, problem=other, user=self.players[0],
            score=40,max_score=40,status='ACCEPTED',source_code='print(1)',
            submitted_at=past.start_time+timedelta(minutes=1))
        self.assertEqual(self.standings('/api/leaderboard/'),
                         [(1,'Student_01',43,1),(2,'Student_02',30,1)])
        self.round.freeze_leaderboard_at = self.now
        self.round.end_time = timezone.now()
        self.round.save()
        self.assertEqual(self.standings(self.board), final)
        self.post(DOUBLE, expected=403)

    def test_error_verdicts(self):
        self.problem.memory_limit_mb = 64
        self.problem.time_limit_ms = 1500
        self.problem.save()
        for source, expected in [('print(', 'COMPILATION_ERROR'), ('1/0', 'RUNTIME_ERROR'),
                                 ('while True: pass', 'TIME_LIMIT_EXCEEDED'),
                                 ('bytearray(100000000)', 'MEMORY_LIMIT_EXCEEDED')]:
            with self.subTest(expected=expected):
                data = self.post(source)
                self.assertEqual(data['score'],0)
                self.assertEqual(data['status'], expected, data['samples'])
                self.assertEqual(Submission.objects.get(pk=data['id']).status, expected)

    @skipUnless(LIVE, 'Requires a running local Judge0 tunnel')
    def test_cpp_java_javascript_samples_and_ranked_submissions(self):
        for lang, source in {
            'cpp':'#include <iostream>\nint main(){int n; std::cin>>n; std::cout<<2*n;}',
            'java':'public class Main {public static void main(String[] args){System.out.println(2*new java.util.Scanner(System.in).nextInt());}}',
            'javascript':'console.log(2*Number(require("fs").readFileSync(0,"utf8")));'
        }.items():
            with self.subTest(language=lang):
                sample = self.post(source,lang,'runs',200)
                self.assertEqual(sample['status'],'ACCEPTED', sample)
                self.assertEqual(len(sample['samples']),1)
                result = self.post(source,lang)
                self.assertEqual((result['status'],result['score'],result['passed']),('ACCEPTED',30,2))
                self.assertEqual(self.standings(self.board),[(1,'Student_01',30,1)])
