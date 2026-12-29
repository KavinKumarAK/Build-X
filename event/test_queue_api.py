"""API integration tests for asynchronous submissions."""

from datetime import timedelta
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from registration.models import Registration

from . import (
    grading,
    queue_service,
    queue_worker,
    queue_recovery,
)

from .models import (
    Contest,
    Problem,
    Submission,
    SubmissionJob,
    ContestCompletion,
    LeaderboardEntry,
)

from .services import create_problem_test_case


@override_settings(
    BUILD_X_ASYNC_SUBMISSIONS=True,
    BUILD_X_PYTHON_ENGINE='local',
    BUILD_X_SLOTS=2,
    BUILD_X_QUEUE_LIMIT=200,
    BUILD_X_QUEUE_USER_LIMIT=1,
    BUILD_X_QUEUE_MAX_ATTEMPTS=3,
)
class QueueAPITests(TestCase):

    def setUp(self):

        root = self.enterContext(
            TemporaryDirectory()
        )

        self.enterContext(
            override_settings(
                CACHE_DIR=root,
                PROBLEMS_ROOT=root,
            )
        )

        now = timezone.now()

        self.user = (
            get_user_model()
            .objects.create_user('Student_01')
        )

        self.other_user = (
            get_user_model()
            .objects.create_user('Student_02')
        )

        self.contest = Contest.objects.create(
            Contest_Name='Async API Test',
            Contest_Date=now,
            start_time=now - timedelta(hours=1),
            end_time=now + timedelta(hours=1),
            Contest_Link='',
            allowed_languages='python',
        )

        Registration.objects.create(
            contest=self.contest,
            Reg_No='01',
        )

        Registration.objects.create(
            contest=self.contest,
            Reg_No='02',
        )

        self.problem = Problem.objects.create(
            contest=self.contest,
            title='Double',
            description='Double an integer.',
        )

        create_problem_test_case(
            self.problem,
            '3',
            '6',
            3,
            True,
        )

        create_problem_test_case(
            self.problem,
            '1234',
            '2468',
            27,
            False,
        )

        self.problem.refresh_from_db()

        self.source = (
            'print(int(input()) * 2)'
        )

        self.submit_url = (
            f'/api/problems/{self.problem.pk}/submissions/'
        )

        self.run_url = (
            f'/api/problems/{self.problem.pk}/runs/'
        )

        self.finish_url = (
            f'/api/contests/{self.contest.pk}/finish/'
        )

        self.client.force_login(self.user)

    def submit(self, key='api-test', source=None):

        return self.client.post(
            self.submit_url,
            {
                'language': 'python',
                'source_code': (
                    self.source
                    if source is None
                    else source
                ),
            },
            content_type='application/json',
            HTTP_IDEMPOTENCY_KEY=key,
        )

    def evaluate(self, engine, problem, language,
                 source, cases):

        return [
            {
                'test_case_id': case['id'],
                'verdict': 'ACCEPTED',
                'marks_awarded': case['marks'],
                'execution_time_ms': 10,
                'memory_used_kb': 1024,
                'actual_output': (
                    '6'
                    if case['is_public']
                    else 'PRIVATE-OUTPUT'
                ),
                'error_output': '',
            }

            for case in cases

        ], ''

    def complete(self):

        with patch(
            'event.grading.evaluate',
            side_effect=self.evaluate,
        ):

            return queue_worker.run_once(
                'api-test-worker'
            )

    def test_async_submission_and_replay(self):

        with patch(
            'event.grading.evaluate'
        ) as evaluator:

            response = self.submit()

            replay = self.submit()

        evaluator.assert_not_called()

        self.assertEqual(response.status_code, 202)
        self.assertEqual(replay.status_code, 202)

        data = response.json()

        self.assertEqual(data['status'], 'PENDING')
        self.assertTrue(data['queued'])
        self.assertFalse(data['terminal'])

        self.assertEqual(
            replay.json()['id'],
            data['id'],
        )

        self.assertTrue(
            replay.json()['replay']
        )

        self.assertEqual(
            Submission.objects.count(),
            1,
        )

        self.assertEqual(
            SubmissionJob.objects.count(),
            1,
        )

    def test_duplicate_key_conflict(self):

        self.assertEqual(
            self.submit().status_code,
            202,
        )

        response = self.submit(
            source='print(0)'
        )

        self.assertEqual(response.status_code, 409)

        self.assertEqual(
            Submission.objects.count(),
            1,
        )

    @override_settings(
        BUILD_X_QUEUE_LIMIT=1
    )
    def test_queue_full(self):

        self.assertEqual(
            self.submit().status_code,
            202,
        )

        self.client.force_login(self.other_user)

        response = self.submit(
            key='another-user'
        )

        self.assertEqual(
            response.status_code,
            429,
        )

    def test_status_requires_owner(self):

        response = self.submit()

        poll_url = response.json()['poll_url']

        self.assertEqual(
            self.client.get(poll_url).status_code,
            200,
        )

        self.client.force_login(self.other_user)

        self.assertEqual(
            self.client.get(poll_url).status_code,
            404,
        )

        self.client.logout()

        self.assertEqual(
            self.client.get(poll_url).status_code,
            401,
        )

    def test_poll_until_completed(self):

        response = self.submit()

        self.assertEqual(response.status_code, 202)

        poll_url = response.json()['poll_url']

        pending = self.client.get(
            poll_url
        ).json()

        self.assertFalse(pending['terminal'])

        self.complete()

        final = self.client.get(
            poll_url
        )

        self.assertEqual(final.status_code, 200)

        data = final.json()

        self.assertTrue(data['terminal'])

        self.assertEqual(
            data['status'],
            'ACCEPTED',
        )

        self.assertEqual(data['score'], 30)
        self.assertEqual(data['passed'], 2)

        self.assertEqual(
            len(data['samples']),
            1,
        )

        self.assertNotIn(
            b'PRIVATE-OUTPUT',
            final.content,
        )

        self.assertNotIn(
            b'2468',
            final.content,
        )

        self.assertTrue(
            LeaderboardEntry.objects.filter(
                contest=self.contest,
                user=self.user,
                total_score=30,
            ).exists()
        )

        replay = self.submit()

        self.assertEqual(replay.status_code, 200)
        self.assertTrue(replay.json()['terminal'])

    def test_finish_waits_for_pending_job(self):

        self.submit()

        response = self.client.post(
            self.finish_url
        )

        self.assertEqual(response.status_code, 409)

        self.assertFalse(
            ContestCompletion.objects.exists()
        )

        self.complete()

        response = self.client.post(
            self.finish_url
        )

        self.assertEqual(response.status_code, 200)

        self.assertTrue(
            response.json()['completed']
        )

    def test_run_remains_synchronous(self):

        with patch(
            'event.grading.evaluate',
            side_effect=self.evaluate,
        ):

            response = self.client.post(
                self.run_url,
                {
                    'language': 'python',
                    'source_code': self.source,
                },
                content_type='application/json',
            )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.json()['status'],
            'ACCEPTED',
        )

        self.assertFalse(
            Submission.objects.exists()
        )

        self.assertFalse(
            SubmissionJob.objects.exists()
        )

    def test_run_busy_while_queued(self):

        self.submit()

        with patch(
            'event.grading.evaluate'
        ) as evaluator:

            response = self.client.post(
                self.run_url,
                {
                    'language': 'python',
                    'source_code': self.source,
                },
                content_type='application/json',
            )

        evaluator.assert_not_called()

        self.assertEqual(response.status_code, 429)

    @override_settings(
        BUILD_X_ASYNC_SUBMISSIONS=False
    )
    def test_synchronous_fallback(self):

        with patch(
            'event.grading.evaluate',
            side_effect=self.evaluate,
        ):

            response = self.submit()

        self.assertEqual(response.status_code, 201)

        self.assertEqual(
            response.json()['score'],
            30,
        )

        self.assertEqual(
            Submission.objects.count(),
            1,
        )

        self.assertFalse(
            SubmissionJob.objects.exists()
        )

    def test_eligibility_rechecked(self):

        with patch(
            'event.arena.eligible',
            side_effect=[True, False],
        ):

            response = self.submit()

        self.assertEqual(response.status_code, 403)

        self.assertFalse(
            SubmissionJob.objects.exists()
        )

    def test_poll_after_contest_closes(self):

        response = self.submit()

        poll_url = response.json()['poll_url']

        self.contest.end_time = (
            timezone.now() - timedelta(seconds=1)
        )

        self.contest.save()

        self.assertEqual(
            self.client.get(poll_url).status_code,
            200,
        )

        self.assertEqual(
            self.submit(key='late').status_code,
            403,
        )

    def test_system_error_status(self):

        response = self.submit()

        poll_url = response.json()['poll_url']

        job = queue_service.claim_next_job(
            'failed-worker'
        )

        queue_recovery.fail_job(
            job.pk,
            job.claim_token,
            'Infrastructure unavailable.',
            retryable=False,
        )

        final = self.client.get(poll_url).json()

        self.assertEqual(
            final['status'],
            'SYSTEM_ERROR',
        )

        self.assertTrue(final['terminal'])

        self.assertEqual(final['score'], 0)

        self.assertFalse(
            LeaderboardEntry.objects.exists()
        )
    def test_active_endpoint_empty(self):

        response = self.client.get(
            '/api/submissions/active/'
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertIsNone(
            response.json()['submission']
        )

    def test_active_endpoint_returns_owned_job(self):

        submitted = self.submit().json()

        response = self.client.get(
            '/api/submissions/active/'
        )

        data = response.json()['submission']

        self.assertEqual(
            data['id'],
            submitted['id'],
        )

        self.assertEqual(
            data['problem_id'],
            self.problem.pk,
        )

        self.assertEqual(
            data['contest_id'],
            self.contest.pk,
        )

        self.assertFalse(data['terminal'])

        self.client.force_login(
            self.other_user
        )

        response = self.client.get(
            '/api/submissions/active/'
        )

        self.assertIsNone(
            response.json()['submission']
        )

        self.client.logout()

        response = self.client.get(
            '/api/submissions/active/'
        )

        self.assertEqual(
            response.status_code,
            401,
        )

    def test_completed_job_not_active(self):

        self.submit()

        self.complete()

        response = self.client.get(
            '/api/submissions/active/'
        )

        self.assertIsNone(
            response.json()['submission']
        )

    def test_retrying_job_is_active(self):

        submitted = self.submit().json()

        job = queue_service.claim_next_job(
            'retry-test-worker'
        )

        queue_recovery.fail_job(
            job.pk,
            job.claim_token,
            'Temporary judge error.',
            retryable=True,
        )

        response = self.client.get(
            '/api/submissions/active/'
        )

        data = response.json()['submission']

        self.assertEqual(
            data['id'],
            submitted['id'],
        )

        self.assertEqual(
            data['status'],
            'PENDING',
        )

        self.assertEqual(
            data['retry_count'],
            1,
        )

        self.assertFalse(data['terminal'])