
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from threading import Barrier

from django.contrib.auth import get_user_model
from django.db import connections
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from . import grading
from .models import Contest, Problem, Submission, SubmissionJob
from .services import create_problem_test_case
from .queue_service import enqueue_submission, claim_next_job


@override_settings(
    BUILD_X_ASYNC_SUBMISSIONS=True,
    BUILD_X_QUEUE_LIMIT=200,
    BUILD_X_QUEUE_USER_LIMIT=1,
    BUILD_X_QUEUE_MAX_ATTEMPTS=3,
    BUILD_X_QUEUE_LEASE_SECONDS=600,
    BUILD_X_PYTHON_ENGINE='local'
)
class QueueConcurrencyTests(TransactionTestCase):

    def setUp(self):
        root = self.enterContext(TemporaryDirectory())

        self.enterContext(
            override_settings(
                PROBLEMS_ROOT=root,
                CACHE_DIR=root
            )
        )

        self.contest = Contest.objects.create(
            Contest_Name='Concurrent Queue Test'
        )

        self.problem = Problem.objects.create(
            contest=self.contest,
            title='Double',
            description='Double the input'
        )

        create_problem_test_case(
            self.problem, '3', '6', 5, False
        )

        self.problem.refresh_from_db()

        self.cases = grading.execution_cases(
            self.problem, True
        )

    def create_jobs(self, count):

        User = get_user_model()

        for i in range(count):

            user = User.objects.create_user(
                username=f'QueueStudent_{i:04d}'
            )

            enqueue_submission(
                user=user,
                problem=self.problem,
                language='python',
                source='print(6)',
                received=timezone.now(),
                engine='local',
                cases=self.cases,
                key=f'queue-request-{i}'
            )

    def run_claim_test(self, jobs, workers):

        self.create_jobs(jobs)

        barrier = Barrier(workers)

        def worker(index):

            try:
                barrier.wait(timeout=30)

                job = claim_next_job(
                    f'worker-{index}'
                )

                if job is None:
                    return None

                return {
                    'job_id': job.pk,
                    'submission_id': job.submission_id,
                    'claim_token': job.claim_token
                }

            finally:
                connections.close_all()

        with ThreadPoolExecutor(
            max_workers=workers
        ) as pool:

            futures = [
                pool.submit(worker, i)
                for i in range(workers)
            ]

            results = [
                future.result(timeout=60)
                for future in futures
            ]

        claimed = [
            result for result in results
            if result is not None
        ]

        expected = min(jobs, workers)

        job_ids = [
            result['job_id']
            for result in claimed
        ]

        submission_ids = [
            result['submission_id']
            for result in claimed
        ]

        tokens = [
            result['claim_token']
            for result in claimed
        ]

        self.assertEqual(len(claimed), expected)

        self.assertEqual(
            len(set(job_ids)), expected
        )

        self.assertEqual(
            len(set(submission_ids)), expected
        )

        self.assertEqual(
            len(set(tokens)), expected
        )

        self.assertEqual(
            SubmissionJob.objects.filter(
                state='RUNNING'
            ).count(),
            expected
        )

        self.assertEqual(
            SubmissionJob.objects.filter(
                state='QUEUED'
            ).count(),
            jobs - expected
        )

        self.assertEqual(
            Submission.objects.filter(
                status='RUNNING',
                attempt_count=1
            ).count(),
            expected
        )

        self.assertEqual(
            Submission.objects.filter(
                status='PENDING',
                attempt_count=0
            ).count(),
            jobs - expected
        )

        self.assertEqual(
            Submission.objects.count(), jobs
        )

        print('\n' + '=' * 60)
        print('CONCURRENT JOB CLAIM BENCHMARK')
        print(f'Available jobs: {jobs}')
        print(f'Concurrent workers: {workers}')
        print(f'Successful claims: {len(claimed)}')
        print(f'Unique claimed jobs: {len(set(job_ids))}')
        print(f'Idle workers: {workers - expected}')
        print(f'Remaining queued jobs: {jobs - expected}')
        print('Duplicate claims: NONE')
        print('Database consistency: PASSED')
        print('=' * 60)

    def test_two_workers_one_job(self):
        self.run_claim_test(1, 2)

    def test_five_workers_five_jobs(self):
        self.run_claim_test(5, 5)

    def test_ten_workers_five_jobs(self):
        self.run_claim_test(5, 10)

    def test_five_workers_twenty_five_jobs(self):
        self.run_claim_test(25, 5)

    def test_sixteen_workers_twenty_five_jobs(self):
        self.run_claim_test(25, 16)

    def test_workers_empty_queue(self):
        self.run_claim_test(0, 5)
