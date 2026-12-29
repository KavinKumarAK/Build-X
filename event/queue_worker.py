"""Background submission evaluation worker."""

from contextlib import ExitStack

from . import grading, queue_service, queue_recovery
from .models import Contest, Problem


def _handle_failure(job, reason, retryable):
    """Handle a failure only if the worker still owns the job."""

    try:
        queue_recovery.fail_job(
            job.pk,
            job.claim_token,
            reason,
            retryable=retryable,
        )

    except queue_service.LostJobClaim:
        # Another worker may have recovered this job.
        # Never overwrite the newer worker's state.
        pass

    return None


def run_once(worker_name):
    """
    Recover expired jobs and process one available submission.

    Returns the completed Submission or None.
    """

    queue_recovery.check_available()

    # Recover abandoned jobs before claiming new work.
    queue_recovery.recover_queue()

    with ExitStack() as stack:

        # Reserve an execution slot before consuming a job.
        try:
            stack.enter_context(grading.reserve_slot())

        except grading.Timeout:
            return None

        job = queue_service.claim_next_job(worker_name)

        if job is None:
            return None

        submission = job.submission

        try:

            # Confirm that the worker still owns the job.

            if not queue_service.owns_job(
                job.pk,
                job.claim_token,
            ):
                raise queue_service.LostJobClaim

            # Retrieve the original active problem.

            problem = Problem.objects.get(
                pk=submission.problem_id,
                contest_id=submission.contest_id,
                is_active=True,
            )

            if problem.updated_at != job.problem_revision:
                raise grading.ChangedCases

            # Validate test cases before evaluation.

            cases = grading.execution_cases(
                problem,
                True,
            )

            if not cases:
                raise grading.ChangedCases

            if queue_service.fingerprint_cases(cases) != (
                job.case_fingerprint
            ):
                raise grading.ChangedCases

            # Check whether the required engine is available.

            current_engine = grading.route(
                submission.language,
                problem,
                True,
            )

            if current_engine != job.engine:
                raise grading.judge.JudgeUnavailable(
                    'Required evaluation engine unavailable.'
                )

            # Check the claim again before executing code.

            if not queue_service.owns_job(
                job.pk,
                job.claim_token,
            ):
                raise queue_service.LostJobClaim

            # Evaluate outside the database transaction.

            results, compiler = grading.evaluate(
                job.engine,
                problem,
                submission.language,
                submission.source_code,
                cases,
            )

            # Persist the final results atomically.

            return queue_service.complete_job(
                job.pk,
                job.claim_token,
                cases,
                results,
                compiler,
            )

        except queue_service.LostJobClaim:
            return None

        except (
            grading.ChangedCases,
            Problem.DoesNotExist,
            Contest.DoesNotExist,
        ):
            return _handle_failure(
                job,
                'Problem or test cases changed.',
                retryable=False,
            )

        except grading.judge.JudgeUnavailable:
            return _handle_failure(
                job,
                'Evaluation engine temporarily unavailable.',
                retryable=True,
            )

        except (OSError, ValueError):
            return _handle_failure(
                job,
                'Evaluation infrastructure error.',
                retryable=True,
            )