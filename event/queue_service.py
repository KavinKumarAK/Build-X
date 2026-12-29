
"""Persistent submission queue admission and lifecycle services."""

import hashlib
import json

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone
from datetime import timedelta
from uuid import uuid4
from . import services
from .models import TestCaseResult
from . import grading
from .models import Contest, Problem, Submission, SubmissionJob


ACTIVE_JOB_STATES = ('QUEUED', 'RUNNING')


class QueueFull(Exception):
    pass


class UserQueueFull(Exception):
    pass


class IdempotencyConflict(Exception):
    pass


class QueueUnavailable(Exception):
    pass


def fingerprint_cases(cases):
    """Generate a deterministic fingerprint of execution cases."""

    payload = json.dumps(
        cases,
        sort_keys=True,
        ensure_ascii=False,
        separators=(',', ':')
    )

    return hashlib.sha256(
        payload.encode('utf-8')
    ).hexdigest()


def queue_statistics():
    """Return current queue occupancy."""

    queued = SubmissionJob.objects.filter(
        state='QUEUED'
    ).count()

    running = SubmissionJob.objects.filter(
        state='RUNNING'
    ).count()

    return {
        'queued': queued,
        'running': running,
        'outstanding': queued + running,
        'capacity': settings.BUILD_X_QUEUE_LIMIT
    }


def enqueue_submission(
    user,
    problem,
    language,
    source,
    received,
    engine,
    cases,
    key='',
    *,
    admission_check=None
):
    """
    Persist a submission and its evaluation job atomically.

    Returns:
        (submission, created)
    """

    if not settings.BUILD_X_ASYNC_SUBMISSIONS:
        raise QueueUnavailable(
            'Asynchronous submissions are disabled.'
        )

    if connection.vendor != 'sqlite':
        raise QueueUnavailable(
            'Queue admission currently supports SQLite only.'
        )

    if engine not in ('local', 'judge0'):
        raise QueueUnavailable(
            'This engine does not support queued submissions.'
        )

    with grading.lock(f'user-{user.pk}', 5):

        with grading.lock('sqlite-writer', 15):

            with transaction.atomic():

                # Handle repeated requests before checking
                # queue capacity.

                if key:

                    previous = Submission.objects.filter(
                        user=user,
                        job_id=key
                    ).first()

                    if previous is not None:

                        if (
                            previous.problem_id,
                            previous.language,
                            previous.source_code
                        ) != (
                            problem.pk,
                            language,
                            source
                        ):
                            raise IdempotencyConflict(
                                'Request ID belongs to a '
                                'different submission.'
                            )

                        return previous, False

                # Confirm that the problem and its test
                # cases have not changed.

                contest = Contest.objects.get(
                    pk=problem.contest_id
                )

                current = Problem.objects.get(
                    pk=problem.pk,
                    contest=contest,
                    is_active=True
                )

                if current.updated_at != problem.updated_at:
                    raise grading.ChangedCases
                if admission_check is not None:
                    admission_check(contest, current)
                current_cases = grading.execution_cases(
                    current, True
                )

                if not current_cases or current_cases != cases:
                    raise grading.ChangedCases

                # Count queued and running jobs.

                outstanding = SubmissionJob.objects.filter(
                    state__in=ACTIVE_JOB_STATES
                )

                if outstanding.count() >= (
                    settings.BUILD_X_QUEUE_LIMIT
                ):
                    raise QueueFull(
                        'The submission queue is full.'
                    )

                user_jobs = outstanding.filter(
                    submission__user=user
                ).count()

                if user_jobs >= (
                    settings.BUILD_X_QUEUE_USER_LIMIT
                ):
                    raise UserQueueFull(
                        'You already have an outstanding '
                        'submission.'
                    )

                # Create the submission.

                submission = Submission.objects.create(
                    contest=contest,
                    problem=current,
                    user=user,
                    language=language,
                    source_code=source,
                    status='PENDING',
                    score=0,
                    max_score=sum(
                        case['marks']
                        for case in current_cases
                    ),
                    job_id=key,
                    submitted_at=received,
                    attempt_count=0
                )

                # Create the corresponding persistent job.

                now = timezone.now()

                SubmissionJob.objects.create(
                    submission=submission,
                    engine=engine,
                    state='QUEUED',
                    queued_at=now,
                    next_attempt_at=now,
                    problem_revision=current.updated_at,
                    case_fingerprint=fingerprint_cases(
                        current_cases
                    )
                )

                return submission, True

def claim_next_job(worker_name):
    """
    Atomically claim the oldest eligible queued job.

    Returns:
        SubmissionJob or None
    """

    if not settings.BUILD_X_ASYNC_SUBMISSIONS:
        raise QueueUnavailable(
            'Asynchronous submissions are disabled.'
        )

    if connection.vendor != 'sqlite':
        raise QueueUnavailable(
            'Queue claiming currently supports SQLite only.'
        )

    if not worker_name or len(worker_name) > 80:
        raise ValueError('Invalid worker name.')

    with grading.lock('sqlite-writer', 15):

        with transaction.atomic():

            now = timezone.now()

            job = (
                SubmissionJob.objects
                .select_related('submission')
                .filter(
                    state='QUEUED',
                    next_attempt_at__lte=now,
                    submission__status='PENDING',
                    submission__attempt_count__lt=(
                        settings.BUILD_X_QUEUE_MAX_ATTEMPTS
                    )
                )
                .order_by('queued_at', 'id')
                .first()
            )

            if job is None:
                return None

            token = uuid4().hex

            job.state = 'RUNNING'
            job.claimed_at = now
            job.claim_token = token

            job.lease_expires_at = now + timedelta(
                seconds=settings.BUILD_X_QUEUE_LEASE_SECONDS
            )

            job.save(update_fields=[
                'state',
                'claimed_at',
                'claim_token',
                'lease_expires_at'
            ])

            submission = job.submission

            submission.status = 'RUNNING'
            submission.worker_name = worker_name
            submission.attempt_count += 1

            submission.save(update_fields=[
                'status',
                'worker_name',
                'attempt_count'
            ])

            return job


def owns_job(job_id, claim_token):
    """Check whether a worker still holds a valid job lease."""

    if not claim_token:
        return False

    return SubmissionJob.objects.filter(
        pk=job_id,
        state='RUNNING',
        claim_token=claim_token,
        lease_expires_at__gt=timezone.now(),
        submission__status='RUNNING'
    ).exists()

class LostJobClaim(Exception):
    """The worker no longer owns this evaluation job."""
    pass


def validate_results(cases, results):
    """Validate judge results before database persistence."""

    if not cases or len(cases) != len(results):
        raise grading.judge.JudgeUnavailable(
            'Incomplete evaluation results.'
        )

    for case, result in zip(cases, results, strict=True):

        if result['test_case_id'] != case['id']:
            raise grading.judge.JudgeUnavailable(
                'Mismatched test case result.'
            )

        verdict = result['verdict']

        if verdict not in grading.VERDICT_PRIORITY:
            raise grading.judge.JudgeUnavailable(
                'Invalid test case verdict.'
            )

        expected_marks = (
            case['marks']
            if verdict == 'ACCEPTED'
            else 0
        )

        if result['marks_awarded'] != expected_marks:
            raise grading.judge.JudgeUnavailable(
                'Invalid test case marks.'
            )


def complete_job(job_id, claim_token, cases, results, compiler):
    """
    Persist evaluation results into an existing submission.

    The caller must hold the judge execution reservation.
    """

    if not settings.BUILD_X_ASYNC_SUBMISSIONS:
        raise QueueUnavailable(
            'Asynchronous submissions are disabled.'
        )

    if connection.vendor != 'sqlite':
        raise QueueUnavailable(
            'Unsupported queue database.'
        )

    if not claim_token:
        raise LostJobClaim

    with grading.lock('sqlite-writer', 15):

        with transaction.atomic():

            now = timezone.now()

            job = (
                SubmissionJob.objects
                .select_related('submission')
                .filter(
                    pk=job_id,
                    state='RUNNING',
                    claim_token=claim_token,
                    lease_expires_at__gt=now,
                    submission__status='RUNNING'
                )
                .first()
            )

            if job is None:
                raise LostJobClaim

            submission = job.submission

            contest = Contest.objects.get(
                pk=submission.contest_id
            )

            problem = Problem.objects.get(
                pk=submission.problem_id,
                contest=contest,
                is_active=True
            )

            # Confirm the problem has not changed.

            if problem.updated_at != job.problem_revision:
                raise grading.ChangedCases

            current_cases = grading.execution_cases(
                problem, True
            )

            if current_cases != cases:
                raise grading.ChangedCases

            if fingerprint_cases(current_cases) != (
                job.case_fingerprint
            ):
                raise grading.ChangedCases

            validate_results(current_cases, results)

            status = grading.overall_verdict(results)

            # Never overwrite unexpected existing results.

            if TestCaseResult.objects.filter(
                submission=submission
            ).exists():
                raise grading.ChangedCases

            # Save individual test case results.

            rows = []

            for case, result in zip(
                current_cases, results, strict=True
            ):

                safe_result = dict(result)

                if not case['is_public']:
                    safe_result['actual_output'] = ''
                    safe_result['error_output'] = ''

                rows.append(
                    TestCaseResult(
                        submission=submission,
                        **safe_result
                    )
                )

            TestCaseResult.objects.bulk_create(rows)

            # Update the original submission.

            submission.status = status

            submission.score = sum(
                result['marks_awarded']
                for result in results
            )

            submission.max_score = sum(
                case['marks']
                for case in current_cases
            )

            submission.execution_time_ms = grading.peak(
                results, 'execution_time_ms'
            )

            submission.memory_used_kb = grading.peak(
                results, 'memory_used_kb'
            )

            # Keep compiler diagnostics generic when no
            # public test case produced a compilation error.

            public_compile_error = any(
                case['is_public']
                and result['verdict'] == 'COMPILATION_ERROR'
                for case, result in zip(
                    current_cases, results, strict=True
                )
            )

            submission.compiler_output = (
                (compiler or '')[:4096]
                if public_compile_error
                else (
                    'Compilation failed.'
                    if status == 'COMPILATION_ERROR'
                    else ''
                )
            )

            submission.evaluated_at = now

            submission.save(update_fields=[
                'status',
                'score',
                'max_score',
                'execution_time_ms',
                'memory_used_kb',
                'compiler_output',
                'evaluated_at'
            ])

            # Mark the evaluation job as completed.

            job.state = 'COMPLETED'
            job.completed_at = now
            job.claim_token = ''
            job.lease_expires_at = None
            job.last_error = ''

            job.save(update_fields=[
                'state',
                'completed_at',
                'claim_token',
                'lease_expires_at',
                'last_error'
            ])

            # Preserve existing leaderboard behaviour.

            services.recalculate_contest_leaderboard(
                contest
            )

            return submission
