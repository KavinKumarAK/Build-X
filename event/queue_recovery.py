"""Retry and recovery services for persistent submission jobs."""

from datetime import timedelta

from django.conf import settings
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from . import grading, queue_service
from .models import SubmissionJob


def check_available():
    if not settings.BUILD_X_ASYNC_SUBMISSIONS:
        raise queue_service.QueueUnavailable(
            'Asynchronous submissions are disabled.'
        )

    if connection.vendor != 'sqlite':
        raise queue_service.QueueUnavailable(
            'Queue recovery currently supports SQLite only.'
        )


def retry_delay(attempt_count):
    """Calculate a bounded exponential retry delay."""

    exponent = min(max(attempt_count - 1, 0), 4)

    seconds = min(60, 5 * (2 ** exponent))

    return timedelta(seconds=seconds)


def _clear_claim(job):
    job.claim_token = ''
    job.claimed_at = None
    job.lease_expires_at = None


def _transition_failure(job, now, reason, retryable):
    """
    Retry or permanently fail a job.

    The caller must hold the SQLite writer lock
    and an atomic database transaction.
    """

    submission = job.submission

    can_retry = (
        retryable
        and submission.attempt_count
        < settings.BUILD_X_QUEUE_MAX_ATTEMPTS
    )

    _clear_claim(job)

    job.last_error = reason

    if can_retry:
        job.state = 'QUEUED'
        job.retry_count += 1

        job.next_attempt_at = (
            now + retry_delay(submission.attempt_count)
        )

        job.completed_at = None

        submission.status = 'PENDING'
        submission.evaluated_at = None

    else:
        job.state = 'FAILED'
        job.completed_at = now
        job.next_attempt_at = now

        submission.status = 'SYSTEM_ERROR'
        submission.evaluated_at = now

    submission.score = 0
    submission.worker_name = ''
    submission.execution_time_ms = None
    submission.memory_used_kb = None
    submission.compiler_output = ''

    submission.save(update_fields=[
        'status',
        'score',
        'worker_name',
        'execution_time_ms',
        'memory_used_kb',
        'compiler_output',
        'evaluated_at',
    ])

    job.save(update_fields=[
        'state',
        'retry_count',
        'next_attempt_at',
        'completed_at',
        'last_error',
        'claim_token',
        'claimed_at',
        'lease_expires_at',
    ])

    return job.state


def _cancel_job(job, now):
    """Cancel a job without changing its submission verdict."""

    _clear_claim(job)

    job.state = 'CANCELLED'
    job.completed_at = now

    job.last_error = (
        'Submission is no longer eligible for evaluation.'
    )

    job.save(update_fields=[
        'state',
        'completed_at',
        'last_error',
        'claim_token',
        'claimed_at',
        'lease_expires_at',
    ])


def fail_job(job_id, claim_token, reason, retryable=True):
    """Handle a failure belonging to a valid worker claim."""

    check_available()

    if not claim_token:
        raise queue_service.LostJobClaim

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
                    submission__status='RUNNING',
                )
                .first()
            )

            if job is None:
                raise queue_service.LostJobClaim

            return _transition_failure(
                job,
                now,
                reason,
                retryable,
            )


def recover_queue():
    """
    Recover expired jobs and clean inconsistent queue states.

    Returns recovery statistics.
    """

    check_available()

    statistics = {
        'retried': 0,
        'failed': 0,
        'cancelled': 0,
    }

    with grading.lock('sqlite-writer', 15):

        with transaction.atomic():

            now = timezone.now()

            invalid_queued = (
                Q(state='QUEUED')
                & (
                    ~Q(submission__status='PENDING')
                    | Q(
                        submission__attempt_count__gte=(
                            settings.BUILD_X_QUEUE_MAX_ATTEMPTS
                        )
                    )
                )
            )

            invalid_running = (
                Q(state='RUNNING')
                & (
                    ~Q(submission__status='RUNNING')
                    | Q(lease_expires_at__lte=now)
                    | Q(lease_expires_at__isnull=True)
                )
            )

            jobs = list(
                SubmissionJob.objects
                .select_related('submission')
                .filter(invalid_queued | invalid_running)
                .order_by('id')
            )

            for job in jobs:

                submission = job.submission

                if submission.status not in (
                    'PENDING',
                    'RUNNING',
                ):
                    _cancel_job(job, now)

                    statistics['cancelled'] += 1

                    continue

                expected_status = (
                    'PENDING'
                    if job.state == 'QUEUED'
                    else 'RUNNING'
                )

                if submission.status != expected_status:
                    _transition_failure(
                        job,
                        now,
                        'Inconsistent submission queue state.',
                        retryable=False,
                    )

                    statistics['failed'] += 1

                    continue

                if job.state == 'QUEUED':
                    _transition_failure(
                        job,
                        now,
                        'Maximum evaluation attempts reached.',
                        retryable=False,
                    )

                    statistics['failed'] += 1

                    continue

                state = _transition_failure(
                    job,
                    now,
                    'Worker lease expired.',
                    retryable=True,
                )

                if state == 'QUEUED':
                    statistics['retried'] += 1
                else:
                    statistics['failed'] += 1

    return statistics