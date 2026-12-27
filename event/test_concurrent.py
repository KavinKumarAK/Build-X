from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connections
from django.test import Client, TransactionTestCase, override_settings
from registration.models import Registration
from .models import Contest, LeaderboardEntry, Problem, Submission
from .services import create_problem_test_case


class ConcurrentWrites(TransactionTestCase):
    def test_two_contestants_finish_together(self):
        with TemporaryDirectory() as root, override_settings(
            PROBLEMS_ROOT=root, CACHE_DIR=root, BUILD_X_SLOTS=2, BUILD_X_PYTHON_ENGINE='local'
        ):
            contest = Contest.objects.create(Contest_Name='Parallel practice')
            problem = Problem.objects.create(contest=contest, title='Double', description='Double')
            case = create_problem_test_case(problem, '3', '6', 5, False)
            clients = []
            for identifier in ['01', '02']:
                user = get_user_model().objects.create_user('Dev_'+identifier)
                Registration.objects.create(contest=contest, Reg_No=identifier)
                client = Client()
                client.force_login(user)
                clients.append(client)
            barrier = Barrier(2)

            def finish(problem, source, cases):
                barrier.wait(timeout=15)
                return [dict(test_case_id=case.pk, verdict='ACCEPTED', marks_awarded=5,
                             execution_time_ms=1, memory_used_kb=8, actual_output='', error_output='')], ''

            def submit(client):
                try:
                    return client.post(f'/api/problems/{problem.pk}/submissions/',
                                       {'source_code':'print(6)','language':'python'},
                                       content_type='application/json').status_code
                finally:
                    connections.close_all()

            with patch('event.local_judge.evaluate', side_effect=finish), ThreadPoolExecutor(2) as pool:
                self.assertEqual(list(pool.map(submit, clients)), [201, 201])
            self.assertEqual(Submission.objects.count(), 2)
            self.assertEqual(list(LeaderboardEntry.objects.order_by('rank').values_list('rank', flat=True)), [1, 2])
