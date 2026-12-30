
"""Routing, admission control and atomic persistence for contest attempts."""

from contextlib import contextmanager, ExitStack
import os
from pathlib import Path
from filelock import FileLock, Timeout
from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from . import judge, local_judge, services, wandbox
from .models import Contest, Problem, Submission, TestCaseResult
from .testcase_storage import normalize_io_text


class ChangedCases(Exception):
    pass


def execution_cases(problem, submit):
    # Check the disk configuration against the database
    # before revealing a sample.
    disk = services.get_execution_test_cases(problem, 'submit')
    rows = list(problem.test_cases.order_by('order', 'pk'))

    if len(rows) != len(disk):
        raise ChangedCases

    for row, case in zip(rows, disk):
        if (
            row.pk,
            row.order,
            row.is_public,
            row.marks,
            normalize_io_text(row.input_data),
            normalize_io_text(row.expected_output)
        ) != (
            case['id'],
            case['case'],
            case['is_public'],
            case['marks'],
            case['input_data'],
            case['expected_output']
        ):
            raise ChangedCases

    return disk if submit else [
        c for c in disk if c['is_public']
    ]


def _local_compilers_enabled():
    override = getattr(settings, 'BUILD_X_LOCAL_COMPILERS', None)
    if override is not None:
        return bool(override)
    env = os.getenv('BUILD_X_LOCAL_COMPILERS', '').strip()
    if env:
        return env == '1'
    return bool(settings.DEBUG)


def route(language, problem, submit):

    if (
        language == 'python'
        and settings.BUILD_X_PYTHON_ENGINE == 'local'
    ):
        return 'local'

    if (
        not submit
        and language in wandbox.COMPILERS
        and wandbox.enabled()
    ):
        return 'wandbox'

    if (
        settings.BUILD_X_TRUST_JUDGE
        and settings.JUDGE_URL
        and settings.JUDGE_LANGUAGES.get(language, 0) > 0
    ):
        return 'judge0'

    if (
        _local_compilers_enabled()
        and local_judge.has_compiler(language)
    ):
        return 'local'

    if (
        submit
        and language in wandbox.COMPILERS
        and wandbox.demo_enabled(problem)
    ):
        return 'preview'

    return 'unavailable'


def lock(name, seconds=0):

    folder = Path(settings.CACHE_DIR) / 'grading'

    folder.mkdir(parents=True, exist_ok=True)

    return FileLock(
        folder / f'{name}.lock',
        timeout=seconds
    )


@contextmanager
def reserve_slot():
    """Reserve a shared judge execution slot."""

    with ExitStack() as stack:

        for index in range(settings.BUILD_X_SLOTS):

            try:
                stack.enter_context(
                    lock(f'slot-{index}')
                )
                break

            except Timeout:
                continue

        else:
            raise Timeout(
                'All evaluation slots are busy'
            )

        yield


@contextmanager
def reserve(uid):
    """Reserve a user lock and an execution slot."""

    with lock(f'user-{uid}'), reserve_slot():
        yield


def evaluate(engine, problem, language, source, cases):

    if engine == 'local':
        if language == 'python':
            return local_judge.evaluate(
                problem, source, cases
            )
        return local_judge.evaluate_language(
            problem, language, source, cases
        )

    if engine in ('wandbox', 'preview'):
        return wandbox.evaluate(
            language, source, cases
        )

    if engine == 'judge0':
        return judge.evaluate(
            problem, language, source, cases
        )

    raise judge.JudgeUnavailable


def peak(results, key):

    return max(
        (
            r[key]
            for r in results
            if r.get(key) is not None
        ),
        default=None
    )


def save_attempt(
    user,
    problem,
    language,
    source,
    received,
    engine,
    cases,
    results,
    status,
    compiler,
    key
):
    # The database stays free while the judge runs.
    # SQLite has one writer.

    with ExitStack() as stack:

        if connection.vendor == 'sqlite':
            stack.enter_context(
                lock('sqlite-writer', 15)
            )

        stack.enter_context(transaction.atomic())

        contest = Contest.objects.select_for_update().get(
            pk=problem.contest_id
        )

        current = Problem.objects.select_for_update().get(
            pk=problem.pk,
            contest=contest,
            is_active=True
        )

        if (
            current.updated_at != problem.updated_at
            or execution_cases(current, True) != cases
        ):
            raise ChangedCases

        if key and Submission.objects.filter(
            user=user,
            job_id=key
        ).exists():
            raise ChangedCases

        sub = Submission.objects.create(
            user=user,
            contest=contest,
            problem=current,
            language=language,
            source_code=source,
            status=status,
            submitted_at=received,
            evaluated_at=timezone.now(),
            compiler_output=compiler,
            score=sum(
                r['marks_awarded']
                for r in results
            ),
            max_score=sum(
                c['marks']
                for c in cases
            ),
            job_id=key,
            attempt_count=1,
            worker_name=(
                'python-wasi'
                if engine == 'local' and language == 'python'
                else {
                    'local': f'local-{language}',
                    'preview': 'wandbox-demo',
                    'judge0': 'judge0'
                }[engine]
            ),
            execution_time_ms=peak(
                results, 'execution_time_ms'
            ),
            memory_used_kb=peak(
                results, 'memory_used_kb'
            )
        )

        TestCaseResult.objects.bulk_create([
            TestCaseResult(
                submission=sub,
                **r
            )
            for r in results
        ])

        services.recalculate_contest_leaderboard(
            contest
        )

        return sub


VERDICT_PRIORITY = (
    'COMPILATION_ERROR',
    'MEMORY_LIMIT_EXCEEDED',
    'TIME_LIMIT_EXCEEDED',
    'RUNTIME_ERROR',
    'WRONG_ANSWER',
    'ACCEPTED',
)


def overall_verdict(results):
    """Determine the overall verdict using priority rules."""

    statuses = {
        result['verdict']
        for result in results
    }

    if (
        not statuses
        or not statuses.issubset(VERDICT_PRIORITY)
    ):
        raise judge.JudgeUnavailable(
            'Invalid evaluation results.'
        )

    return next(
        status
        for status in VERDICT_PRIORITY
        if status in statuses
    )
