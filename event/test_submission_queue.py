
from datetime import timedelta
from tempfile import TemporaryDirectory
from unittest.mock import patch
from .models import TestCaseResult
from .queue_service import complete_job, LostJobClaim
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from registration.models import Registration

from . import grading
from .models import (
    Contest,
    Problem,
    Submission,
    SubmissionJob,
    LeaderboardEntry,
)

from .services import (
    create_problem_test_case,
    recalculate_contest_leaderboard,
)

from .queue_service import (
    enqueue_submission,
    fingerprint_cases,
    queue_statistics,
    QueueFull,
    UserQueueFull,
    IdempotencyConflict,
    QueueUnavailable,
    claim_next_job,
    owns_job,
)


@override_settings(
    BUILD_X_ASYNC_SUBMISSIONS=True,
    BUILD_X_QUEUE_LIMIT=200,
    BUILD_X_QUEUE_USER_LIMIT=1,
    BUILD_X_PYTHON_ENGINE='local'
)
class SubmissionQueueTests(TestCase):

    def setUp(self):

        root = self.enterContext(
            TemporaryDirectory()
        )

        self.enterContext(
            override_settings(
                PROBLEMS_ROOT=root,
                CACHE_DIR=root
            )
        )

        self.now = timezone.now()

        self.contest = Contest.objects.create(
            Contest_Name='Queue Test Contest',
            start_time=self.now - timedelta(hours=1),
            end_time=self.now + timedelta(hours=1)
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

        User = get_user_model()

        self.alice = User.objects.create_user(
            username='Alice_24C101'
        )

        self.bob = User.objects.create_user(
            username='Bob_24C102'
        )

        Registration.objects.create(
            contest=self.contest,
            Reg_No='24C101'
        )

        Registration.objects.create(
            contest=self.contest,
            Reg_No='24C102'
        )

    def enqueue(
        self,
        user=None,
        key='request-1',
        source='print(6)',
        engine='local'
    ):

        return enqueue_submission(
            user=user or self.alice,
            problem=self.problem,
            language='python',
            source=source,
            received=self.now,
            engine=engine,
            cases=self.cases,
            key=key
        )

    def test_create_queued_submission(self):

        submission, created = self.enqueue()

        self.assertTrue(created)
        self.assertEqual(submission.status, 'PENDING')
        self.assertEqual(submission.score, 0)
        self.assertEqual(submission.max_score, 5)

        job = submission.evaluation_job

        self.assertEqual(job.state, 'QUEUED')
        self.assertEqual(job.engine, 'local')
        self.assertEqual(job.retry_count, 0)

        self.assertEqual(
            job.case_fingerprint,
            fingerprint_cases(self.cases)
        )

    def test_idempotent_replay(self):

        first, created = self.enqueue()

        second, created = self.enqueue()

        self.assertFalse(created)
        self.assertEqual(first.pk, second.pk)

        self.assertEqual(
            Submission.objects.count(), 1
        )

        self.assertEqual(
            SubmissionJob.objects.count(), 1
        )

    def test_idempotency_conflict(self):

        self.enqueue()

        with self.assertRaises(IdempotencyConflict):

            self.enqueue(source='print(10)')

    def test_per_user_queue_limit(self):

        self.enqueue()

        with self.assertRaises(UserQueueFull):

            self.enqueue(key='request-2')

    @override_settings(BUILD_X_QUEUE_LIMIT=1)
    def test_global_queue_limit(self):

        self.enqueue()

        with self.assertRaises(QueueFull):

            self.enqueue(
                user=self.bob,
                key='request-2'
            )

    def test_different_users_can_enqueue(self):

        self.enqueue()

        self.enqueue(
            user=self.bob,
            key='request-2'
        )

        self.assertEqual(
            SubmissionJob.objects.count(), 2
        )

    def test_queue_statistics(self):

        self.enqueue()

        stats = queue_statistics()

        self.assertEqual(stats['queued'], 1)
        self.assertEqual(stats['running'], 0)
        self.assertEqual(stats['outstanding'], 1)
        self.assertEqual(stats['capacity'], 200)

    def test_pending_excluded_from_leaderboard(self):

        self.enqueue()

        recalculate_contest_leaderboard(
            self.contest
        )

        self.assertFalse(
            LeaderboardEntry.objects.filter(
                contest=self.contest
            ).exists()
        )

    def test_unsupported_engine(self):

        with self.assertRaises(QueueUnavailable):

            self.enqueue(engine='preview')

    @override_settings(
        BUILD_X_ASYNC_SUBMISSIONS=False
    )
    def test_disabled_queue(self):

        with self.assertRaises(QueueUnavailable):

            self.enqueue()

    def test_atomic_rollback(self):

        with patch(
            'event.queue_service.SubmissionJob.objects.create',
            side_effect=RuntimeError('Simulated failure')
        ):

            with self.assertRaises(RuntimeError):

                self.enqueue()

        self.assertEqual(
            Submission.objects.count(), 0
        )

        self.assertEqual(
            SubmissionJob.objects.count(), 0
        )

    def test_submission_timestamp_preserved(self):

        submission, created = self.enqueue()

        self.assertEqual(
            submission.submitted_at,
            self.now
        )

    def test_claim_queued_job(self):

        submission, _ = self.enqueue()

        job = claim_next_job('worker-1')

        self.assertIsNotNone(job)
        self.assertEqual(job.state, 'RUNNING')
        self.assertEqual(job.submission_id, submission.pk)

        submission.refresh_from_db()

        self.assertEqual(submission.status, 'RUNNING')
        self.assertEqual(submission.worker_name, 'worker-1')
        self.assertEqual(submission.attempt_count, 1)

        self.assertTrue(job.claim_token)
        self.assertIsNotNone(job.claimed_at)
        self.assertGreater(
            job.lease_expires_at,
            job.claimed_at
        )

    def test_claim_empty_queue(self):

        self.assertIsNone(
            claim_next_job('worker-1')
        )

    def test_job_cannot_be_claimed_twice(self):

        self.enqueue()

        first = claim_next_job('worker-1')
        second = claim_next_job('worker-2')

        self.assertIsNotNone(first)
        self.assertIsNone(second)

    def test_fifo_claim_order(self):

        first, _ = self.enqueue()

        second, _ = self.enqueue(
            user=self.bob,
            key='request-2'
        )

        job1 = claim_next_job('worker-1')
        job2 = claim_next_job('worker-2')

        self.assertEqual(
            job1.submission_id, first.pk
        )

        self.assertEqual(
            job2.submission_id, second.pk
        )

        self.assertNotEqual(
            job1.claim_token, job2.claim_token
        )

    def test_delayed_job_not_claimed(self):

        submission, _ = self.enqueue()

        SubmissionJob.objects.filter(
            submission=submission
        ).update(
            next_attempt_at=(
                timezone.now() + timedelta(minutes=5)
            )
        )

        self.assertIsNone(
            claim_next_job('worker-1')
        )

    def test_valid_job_ownership(self):

        self.enqueue()

        job = claim_next_job('worker-1')

        self.assertTrue(
            owns_job(job.pk, job.claim_token)
        )

    def test_invalid_claim_token(self):

        self.enqueue()

        job = claim_next_job('worker-1')

        self.assertFalse(
            owns_job(job.pk, 'invalid-token')
        )

    def test_expired_job_ownership(self):

        self.enqueue()

        job = claim_next_job('worker-1')

        SubmissionJob.objects.filter(
            pk=job.pk
        ).update(
            lease_expires_at=(
                timezone.now() - timedelta(seconds=1)
            )
        )

        self.assertFalse(
            owns_job(job.pk, job.claim_token)
        )

    def test_running_excluded_from_leaderboard(self):

        self.enqueue()

        claim_next_job('worker-1')

        recalculate_contest_leaderboard(
            self.contest
        )

        self.assertFalse(
            LeaderboardEntry.objects.filter(
                contest=self.contest
            ).exists()
        )

    def test_disqualified_job_not_claimed(self):

        submission, _ = self.enqueue()

        Submission.objects.filter(
            pk=submission.pk
        ).update(status='DISQUALIFIED')

        self.assertIsNone(
            claim_next_job('worker-1')
        )

    def test_claim_attempt_limit(self):

        submission, _ = self.enqueue()

        Submission.objects.filter(
            pk=submission.pk
        ).update(attempt_count=3)

        self.assertIsNone(
            claim_next_job('worker-1')
        )

    @override_settings(
        BUILD_X_ASYNC_SUBMISSIONS=False
    )
    def test_claim_disabled_queue(self):

        with self.assertRaises(QueueUnavailable):

            claim_next_job('worker-1')

    def mock_results(self, verdict='ACCEPTED'):

        return [
            dict(
                test_case_id=case['id'],
                verdict=verdict,
                marks_awarded=(
                    case['marks']
                    if verdict == 'ACCEPTED'
                    else 0
                ),
                execution_time_ms=10,
                memory_used_kb=128,
                actual_output='6',
                error_output=''
            )
            for case in self.cases
        ]

    def finish_job(self, job, results=None):

        with grading.reserve(job.submission.user_id):

            return complete_job(
                job.pk,
                job.claim_token,
                self.cases,
                results if results is not None
                else self.mock_results(),
                ''
            )

    def test_complete_accepted_job(self):

        submission, _ = self.enqueue()
        job = claim_next_job('worker-1')

        result = self.finish_job(job)

        self.assertEqual(result.pk, submission.pk)
        self.assertEqual(result.status, 'ACCEPTED')
        self.assertEqual(result.score, 5)
        self.assertEqual(result.max_score, 5)

        self.assertEqual(
            Submission.objects.count(), 1
        )

        self.assertEqual(
            TestCaseResult.objects.count(), 1
        )

        job.refresh_from_db()

        self.assertEqual(job.state, 'COMPLETED')
        self.assertEqual(job.claim_token, '')
        self.assertIsNone(job.lease_expires_at)

    def test_complete_wrong_answer(self):

        self.enqueue()
        job = claim_next_job('worker-1')

        result = self.finish_job(
            job,
            self.mock_results('WRONG_ANSWER')
        )

        self.assertEqual(result.status, 'WRONG_ANSWER')
        self.assertEqual(result.score, 0)

        job.refresh_from_db()

        self.assertEqual(job.state, 'COMPLETED')

    def test_completed_job_updates_leaderboard(self):

        self.enqueue()
        job = claim_next_job('worker-1')

        self.finish_job(job)

        entry = LeaderboardEntry.objects.get(
            contest=self.contest,
            user=self.alice
        )

        self.assertEqual(entry.total_score, 5)
        self.assertEqual(entry.problems_solved, 1)
        self.assertEqual(entry.submissions_count, 1)
        self.assertEqual(entry.rank, 1)

    def test_duplicate_completion_rejected(self):

        self.enqueue()
        job = claim_next_job('worker-1')

        self.finish_job(job)

        with self.assertRaises(LostJobClaim):
            self.finish_job(job)

        self.assertEqual(
            Submission.objects.count(), 1
        )

        self.assertEqual(
            TestCaseResult.objects.count(), 1
        )

    def test_invalid_completion_token(self):

        self.enqueue()
        job = claim_next_job('worker-1')

        job.claim_token = 'invalid-token'

        with self.assertRaises(LostJobClaim):
            self.finish_job(job)

        self.assertEqual(
            TestCaseResult.objects.count(), 0
        )

    def test_expired_completion_rejected(self):

        self.enqueue()
        job = claim_next_job('worker-1')

        SubmissionJob.objects.filter(
            pk=job.pk
        ).update(
            lease_expires_at=(
                timezone.now() - timedelta(seconds=1)
            )
        )

        with self.assertRaises(LostJobClaim):
            self.finish_job(job)

    def test_hidden_output_removed(self):

        self.enqueue()
        job = claim_next_job('worker-1')

        self.finish_job(job)

        result = TestCaseResult.objects.get()

        self.assertEqual(result.actual_output, '')
        self.assertEqual(result.error_output, '')

    def test_completion_preserves_timestamp(self):

        submission, _ = self.enqueue()
        original_time = submission.submitted_at

        job = claim_next_job('worker-1')

        result = self.finish_job(job)

        self.assertEqual(
            result.submitted_at, original_time
        )

    def test_completion_atomic_rollback(self):

        submission, _ = self.enqueue()
        job = claim_next_job('worker-1')

        with patch(
            'event.queue_service.services.'
            'recalculate_contest_leaderboard',
            side_effect=RuntimeError('Simulated failure')
        ):

            with self.assertRaises(RuntimeError):
                self.finish_job(job)

        submission.refresh_from_db()
        job.refresh_from_db()

        self.assertEqual(submission.status, 'RUNNING')
        self.assertEqual(job.state, 'RUNNING')

        self.assertEqual(
            TestCaseResult.objects.count(), 0
        )

    def test_incomplete_results_rejected(self):

        self.enqueue()
        job = claim_next_job('worker-1')

        with self.assertRaises(
            grading.judge.JudgeUnavailable
        ):
            self.finish_job(job, [])

    def test_invalid_marks_rejected(self):

        self.enqueue()
        job = claim_next_job('worker-1')

        results = self.mock_results()
        results[0]['marks_awarded'] = 999

        with self.assertRaises(
            grading.judge.JudgeUnavailable
        ):
            self.finish_job(job, results)

    def test_changed_problem_rejected(self):

        self.enqueue()
        job = claim_next_job('worker-1')

        Problem.objects.filter(
            pk=self.problem.pk
        ).update(
            updated_at=(
                timezone.now() + timedelta(seconds=1)
            )
        )

        with self.assertRaises(grading.ChangedCases):
            self.finish_job(job)
