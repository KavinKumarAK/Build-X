"""Tests for submission workers, retries and lease recovery."""

from datetime import timedelta
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from . import grading, queue_service
from . import queue_worker, queue_recovery

from .models import (
    Contest,
    Problem,
    SubmissionJob,
    TestCaseResult,
    LeaderboardEntry,
)

from .services import create_problem_test_case


@override_settings(
    BUILD_X_ASYNC_SUBMISSIONS=True,
    BUILD_X_PYTHON_ENGINE='local',
    BUILD_X_SLOTS=1,
    BUILD_X_QUEUE_LIMIT=200,
    BUILD_X_QUEUE_USER_LIMIT=1,
    BUILD_X_QUEUE_MAX_ATTEMPTS=3,
    BUILD_X_QUEUE_LEASE_SECONDS=1800,
)
class QueueWorkerTests(TestCase):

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

        self.now = timezone.now()

        self.user = (
            get_user_model()
            .objects.create_user(
                username='Worker_24C101'
            )
        )

        self.contest = Contest.objects.create(
            Contest_Name='Queue worker test',
            Contest_Date=self.now,
            start_time=(
                self.now - timedelta(hours=1)
            ),
            end_time=(
                self.now + timedelta(hours=1)
            ),
            Contest_Link='',
            allowed_languages='python',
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
            5,
            False,
        )

        self.problem.refresh_from_db()

        self.cases = grading.execution_cases(
            self.problem,
            True,
        )

    def enqueue(self):

        submission, created = (
            queue_service.enqueue_submission(
                user=self.user,
                problem=self.problem,
                language='python',
                source='print(int(input()) * 2)',
                received=self.now,
                engine='local',
                cases=self.cases,
                key='worker-test',
            )
        )

        self.assertTrue(created)

        return submission

    def job(self, submission):

        return SubmissionJob.objects.get(
            submission=submission
        )

    def make_ready(self, submission):

        SubmissionJob.objects.filter(
            submission=submission
        ).update(
            next_attempt_at=timezone.now()
        )

    def expire_lease(self, job):

        SubmissionJob.objects.filter(
            pk=job.pk
        ).update(
            lease_expires_at=(
                timezone.now()
                - timedelta(seconds=1)
            )
        )

    def accepted_results(self):

        return [
            {
                'test_case_id': case['id'],
                'verdict': 'ACCEPTED',
                'marks_awarded': case['marks'],
                'execution_time_ms': 10,
                'memory_used_kb': 1024,
                'actual_output': '6',
                'error_output': '',
            }

            for case in self.cases
        ]

    def test_empty_queue(self):

        self.assertIsNone(
            queue_worker.run_once('worker-1')
        )

    @override_settings(
        BUILD_X_ASYNC_SUBMISSIONS=False
    )
    def test_disabled_worker(self):

        with self.assertRaises(
            queue_service.QueueUnavailable
        ):
            queue_worker.run_once('worker-1')

    def test_busy_slot_does_not_claim(self):

        submission = self.enqueue()

        with grading.reserve_slot():

            self.assertIsNone(
                queue_worker.run_once('worker-1')
            )

        submission.refresh_from_db()

        self.assertEqual(
            submission.status,
            'PENDING',
        )

        self.assertEqual(
            submission.attempt_count,
            0,
        )

        self.assertEqual(
            self.job(submission).state,
            'QUEUED',
        )

    def test_successful_evaluation(self):

        submission = self.enqueue()

        with patch(
            'event.grading.evaluate',
            return_value=(
                self.accepted_results(),
                '',
            ),
        ):
            completed = queue_worker.run_once(
                'worker-1'
            )

        submission.refresh_from_db()

        self.assertEqual(
            completed.pk,
            submission.pk,
        )

        self.assertEqual(
            submission.status,
            'ACCEPTED',
        )

        self.assertEqual(
            submission.score,
            5,
        )

        self.assertEqual(
            submission.attempt_count,
            1,
        )

        self.assertEqual(
            self.job(submission).state,
            'COMPLETED',
        )

        self.assertEqual(
            TestCaseResult.objects.filter(
                submission=submission
            ).count(),
            1,
        )

        self.assertTrue(
            LeaderboardEntry.objects.filter(
                user=self.user,
                contest=self.contest,
                total_score=5,
            ).exists()
        )

    def test_changed_problem_not_evaluated(self):

        submission = self.enqueue()

        self.problem.title = 'Updated problem'
        self.problem.save()

        with patch(
            'event.grading.evaluate'
        ) as evaluator:

            queue_worker.run_once('worker-1')

        evaluator.assert_not_called()

        submission.refresh_from_db()

        self.assertEqual(
            submission.status,
            'SYSTEM_ERROR',
        )

        job = self.job(submission)

        self.assertEqual(job.state, 'FAILED')
        self.assertEqual(job.retry_count, 0)

    def test_judge_failure_releases_slot(self):

        submission = self.enqueue()

        before = timezone.now()

        with patch(
            'event.grading.evaluate',
            side_effect=(
                grading.judge.JudgeUnavailable
            ),
        ):
            queue_worker.run_once('worker-1')

        submission.refresh_from_db()

        job = self.job(submission)

        self.assertEqual(
            submission.status,
            'PENDING',
        )

        self.assertEqual(job.state, 'QUEUED')
        self.assertEqual(job.retry_count, 1)

        self.assertGreaterEqual(
            job.next_attempt_at,
            before + timedelta(seconds=5),
        )

        self.assertEqual(job.claim_token, '')
        self.assertIsNone(job.lease_expires_at)

        # The failed execution must release its slot.

        with grading.reserve_slot():
            pass

    def test_retry_then_success(self):

        submission = self.enqueue()

        with patch(
            'event.grading.evaluate',
            side_effect=(
                grading.judge.JudgeUnavailable
            ),
        ):
            queue_worker.run_once('worker-1')

        self.make_ready(submission)

        with patch(
            'event.grading.evaluate',
            return_value=(
                self.accepted_results(),
                '',
            ),
        ):
            queue_worker.run_once('worker-2')

        submission.refresh_from_db()

        self.assertEqual(
            submission.status,
            'ACCEPTED',
        )

        self.assertEqual(
            submission.attempt_count,
            2,
        )

        self.assertEqual(
            submission.submitted_at,
            self.now,
        )

        self.assertEqual(
            self.job(submission).state,
            'COMPLETED',
        )

        self.assertEqual(
            self.job(submission).retry_count,
            1,
        )

        self.assertEqual(
            TestCaseResult.objects.filter(
                submission=submission
            ).count(),
            1,
        )

    def test_retry_delay_prevents_early_claim(self):

        submission = self.enqueue()

        with patch(
            'event.grading.evaluate',
            side_effect=(
                grading.judge.JudgeUnavailable
            ),
        ):
            queue_worker.run_once('worker-1')

        self.assertIsNone(
            queue_service.claim_next_job(
                'worker-2'
            )
        )

        submission.refresh_from_db()

        self.assertEqual(
            submission.attempt_count,
            1,
        )

    def test_maximum_attempts(self):

        submission = self.enqueue()

        with patch(
            'event.grading.evaluate',
            side_effect=(
                grading.judge.JudgeUnavailable
            ),
        ):
            for attempt in range(3):

                self.make_ready(submission)

                queue_worker.run_once(
                    f'worker-{attempt}'
                )

        submission.refresh_from_db()

        job = self.job(submission)

        self.assertEqual(
            submission.attempt_count,
            3,
        )

        self.assertEqual(
            submission.status,
            'SYSTEM_ERROR',
        )

        self.assertEqual(job.state, 'FAILED')
        self.assertEqual(job.retry_count, 2)

        self.assertIsNotNone(
            job.completed_at
        )

        self.assertFalse(
            TestCaseResult.objects.filter(
                submission=submission
            ).exists()
        )

        self.assertFalse(
            LeaderboardEntry.objects.filter(
                user=self.user,
                contest=self.contest,
            ).exists()
        )

    def test_expired_lease_is_recovered(self):

        submission = self.enqueue()

        job = queue_service.claim_next_job(
            'crashed-worker'
        )

        self.expire_lease(job)

        statistics = (
            queue_recovery.recover_queue()
        )

        submission.refresh_from_db()
        job.refresh_from_db()

        self.assertEqual(
            statistics['retried'],
            1,
        )

        self.assertEqual(job.state, 'QUEUED')

        self.assertEqual(
            submission.status,
            'PENDING',
        )

        self.assertEqual(job.claim_token, '')
        self.assertIsNone(job.lease_expires_at)

    def test_valid_lease_is_not_recovered(self):

        submission = self.enqueue()

        job = queue_service.claim_next_job(
            'active-worker'
        )

        statistics = (
            queue_recovery.recover_queue()
        )

        job.refresh_from_db()

        self.assertEqual(
            statistics['retried'],
            0,
        )

        self.assertEqual(job.state, 'RUNNING')

        self.assertTrue(
            queue_service.owns_job(
                job.pk,
                job.claim_token,
            )
        )

    def test_stale_worker_cannot_save_results(self):

        submission = self.enqueue()

        old_job = queue_service.claim_next_job(
            'old-worker'
        )

        old_token = old_job.claim_token

        self.expire_lease(old_job)

        queue_recovery.recover_queue()

        self.make_ready(submission)

        new_job = queue_service.claim_next_job(
            'new-worker'
        )

        self.assertNotEqual(
            old_token,
            new_job.claim_token,
        )

        with self.assertRaises(
            queue_service.LostJobClaim
        ):
            queue_service.complete_job(
                old_job.pk,
                old_token,
                self.cases,
                self.accepted_results(),
                '',
            )

        with self.assertRaises(
            queue_service.LostJobClaim
        ):
            queue_recovery.fail_job(
                old_job.pk,
                old_token,
                'Outdated worker.',
            )

        self.assertTrue(
            queue_service.owns_job(
                new_job.pk,
                new_job.claim_token,
            )
        )

    def test_recovery_is_idempotent(self):

        submission = self.enqueue()

        job = queue_service.claim_next_job(
            'crashed-worker'
        )

        self.expire_lease(job)

        first = queue_recovery.recover_queue()
        second = queue_recovery.recover_queue()

        self.assertEqual(first['retried'], 1)
        self.assertEqual(second['retried'], 0)

        self.assertEqual(
            self.job(submission).retry_count,
            1,
        )

    def test_disqualified_job_is_cancelled(self):

        submission = self.enqueue()

        submission.status = 'DISQUALIFIED'

        submission.save(
            update_fields=['status']
        )

        statistics = (
            queue_recovery.recover_queue()
        )

        submission.refresh_from_db()

        self.assertEqual(
            statistics['cancelled'],
            1,
        )

        self.assertEqual(
            self.job(submission).state,
            'CANCELLED',
        )

        self.assertEqual(
            submission.status,
            'DISQUALIFIED',
        )

    def test_expired_final_attempt_fails(self):

        submission = self.enqueue()

        for attempt in range(3):

            self.make_ready(submission)

            job = queue_service.claim_next_job(
                f'worker-{attempt}'
            )

            self.expire_lease(job)

            queue_recovery.recover_queue()

        submission.refresh_from_db()

        self.assertEqual(
            submission.attempt_count,
            3,
        )

        self.assertEqual(
            submission.status,
            'SYSTEM_ERROR',
        )

        self.assertEqual(
            self.job(submission).state,
            'FAILED',
        )

    def test_retry_backoff(self):

        self.assertEqual(
            queue_recovery.retry_delay(1),
            timedelta(seconds=5),
        )

        self.assertEqual(
            queue_recovery.retry_delay(2),
            timedelta(seconds=10),
        )

        self.assertEqual(
            queue_recovery.retry_delay(3),
            timedelta(seconds=20),
        )

        self.assertEqual(
            queue_recovery.retry_delay(100),
            timedelta(seconds=60),
        )