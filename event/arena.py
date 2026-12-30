from contextlib import ExitStack
import json
from django.contrib import messages
from django.contrib.auth.decorators import login_required
import re
from django.core.paginator import Paginator
from django.db import OperationalError, connection, transaction
from django.views.decorators.cache import never_cache
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.utils import timezone
from django.views.decorators.http import require_POST, require_GET
from . import grading, judge, services, wandbox
from .languages import ACTIVE_CHOICES
from .models import Contest, ContestCompletion, Problem, Submission
from django.conf import settings
from . import queue_service
from .models import SubmissionJob

def live(contest, now):
    return (contest.Contest_State and contest.effective_start <= now
            and (not contest.end_time or now < contest.end_time))


def finished(user, contest):
    return bool(user and user.is_authenticated and ContestCompletion.objects.filter(contest=contest, user=user).exists())


def languages(contest):
    allowed = {s.strip().lower() for s in contest.allowed_languages.split(',')}
    return {k: v for k, v in ACTIVE_CHOICES if k in allowed}


def eligible(user, contest, now):
    return (contest.is_internal and live(contest, now)
            and not finished(user, contest)
            and services._find_matching_registration(contest, user) is not None)


@login_required
@never_cache
def editor(request, cid):
    contest = get_object_or_404(Contest, pk=cid, is_internal=True)
    completion = ContestCompletion.objects.filter(contest=contest, user=request.user).first()
    if completion is not None:
        user_summary = services.contest_scores(contest).get(request.user.pk) or {
            'total_score': 0,
            'problems_solved': 0,
        }
        return render(request, 'arena.html', {
            'contest': contest,
            'finished_contest': completion,
            'finished_score': user_summary['total_score'],
            'finished_solved': user_summary['problems_solved'],
            'total_problems': contest.problems.filter(is_active=True).count(),
            'just_submitted': request.GET.get('submitted') == '1',
            'auto_submitted_tab_limit': request.GET.get('reason') == 'tab_limit',
        })
    if not eligible(request.user, contest, timezone.now()):
        return render(request, 'arena.html', {'blocked': True}, status=403)
    problems = contest.problems.filter(is_active=True).order_by('order', 'pk')
    problem = problems.first()
    if request.GET.get('problem', '').isdigit():
        problem = get_object_or_404(problems, pk=request.GET['problem'])
    langs = languages(contest)
    starters = dict(problem.starter_codes.filter(language__in=langs).values_list(
        'language', 'starter_code')) if problem else {}
    try:
        samples = grading.execution_cases(problem, False) if problem else []
    except (grading.ChangedCases, OSError, ValueError):
        return render(request, 'arena.html', {'stale': True}, status=409)
    routing = {lang: [grading.route(lang, problem, action) for action in (False, True)]
               for lang in langs}
    # Prefer runnable languages without modifying the contest's stored rules.
    available = {k: label for k, label in langs.items() if routing[k] != ['unavailable', 'unavailable']}
    hidden_languages = [label for k, label in langs.items() if k not in available] if available else []
    if available:
        langs = available
        best_by_problem = {}

    def submission_rank_key(sub):

        return (
            sub.status not in
            services.EVALUATED_EXCLUDE_STATUSES,
            sub.status == 'ACCEPTED',
            sub.score,
            sub.submitted_at,
            sub.pk,
        )

    for sub in Submission.objects.filter(
        contest=contest,
        user=request.user,
    ).exclude(status='DISQUALIFIED'):

        prev = best_by_problem.get(
            sub.problem_id
        )

        if (
            prev is None
            or submission_rank_key(sub)
            > submission_rank_key(prev)
        ):

            best_by_problem[sub.problem_id] = sub

    problem_statuses = [
        {
            'id': p.pk,
            'order': p.order,
            'title': p.title,
            'submitted': p.pk in best_by_problem,
            'status': best_by_problem[p.pk].status if p.pk in best_by_problem else 'NOT_SUBMITTED',
            'status_label': best_by_problem[p.pk].get_status_display() if p.pk in best_by_problem else 'Not submitted',
            'score': best_by_problem[p.pk].score if p.pk in best_by_problem else 0,
            'max_score': (
                best_by_problem[p.pk].max_score
                if (p.pk in best_by_problem and best_by_problem[p.pk].max_score)
                else p.total_marks
            ),
        }
        for p in problems
    ]
    return render(request, 'arena.html', dict(
        contest=contest, problems=problems, problem=problem, languages=langs,
        hidden_languages=hidden_languages, problem_statuses=problem_statuses,
        starters=starters, routing=routing, samples=samples,
        use_wandbox=any(routes[0] == "wandbox" for routes in routing.values()),
        demo_submit=any(routes[1] == 'preview' for routes in routing.values())))


def error(message, status):
    return JsonResponse({'error': message}, status=status)


def summary(sub):

    pending = sub.status in (
        'PENDING',
        'RUNNING',
    )

    return dict(
        id=sub.pk,
        status=sub.status,
        score=sub.score,
        max_score=sub.max_score,
        language=sub.get_language_display(),
        submitted_at=sub.submitted_at,
        execution_time_ms=sub.execution_time_ms,
        memory_used_kb=sub.memory_used_kb,
        passed=(
            0 if pending else
            sub.test_results.filter(
                verdict='ACCEPTED'
            ).count()
        ),
        total=(
            0 if pending else
            sub.test_results.count()
        ),
    )


class QueueAdmissionDenied(Exception):
    pass


def active_queue_jobs(user):

    return SubmissionJob.objects.filter(
        submission__user=user,
        state__in=queue_service.ACTIVE_JOB_STATES,
        submission__status__in=(
            'PENDING',
            'RUNNING',
        ),
    )


def submission_status_payload(sub):

    job = getattr(
        sub,
        'evaluation_job',
        None,
    )

    terminal = sub.status not in (
        'PENDING',
        'RUNNING',
    )

    data = summary(sub)

    data.update(
        problem_id=sub.problem_id,
        contest_id=sub.contest_id,
        queued=job is not None,
        terminal=terminal,
        queue_state=job.state if job else None,
        attempt_count=sub.attempt_count,
        retry_count=job.retry_count if job else 0,
        poll_url=reverse(
            'arena_submission_status',
            args=[sub.pk],
        ),
        samples=[],
        compiler='',
    )

    if terminal and job is not None:

        public_results = (
            sub.test_results
            .filter(test_case__is_public=True)
            .select_related('test_case')
            .order_by('test_case__order', 'id')
        )

        data['samples'] = [
            {
                'case': result.test_case.order,
                'verdict': result.verdict,
                'output': result.actual_output,
                'error': result.error_output,
            }
            for result in public_results
        ]

        if sub.status == 'COMPILATION_ERROR':

            public_error = any(
                sample['verdict'] == 'COMPILATION_ERROR'
                for sample in data['samples']
            )

            data['compiler'] = (
                sub.compiler_output
                if public_error
                else 'Compilation failed.'
            )

    if sub.status == 'SYSTEM_ERROR':

        data['message'] = (
            'Evaluation failed because of a system error. '
            'No score was recorded.'
        )

    return data


def queued_response(submission, replay=False):

    submission = (
        Submission.objects
        .select_related('evaluation_job')
        .get(pk=submission.pk)
    )

    data = submission_status_payload(submission)

    data['replay'] = replay

    status_code = (
        200
        if replay and data['terminal']
        else 202
    )

    response = JsonResponse(
        data,
        status=status_code,
    )

    if not data['terminal']:

        response['Retry-After'] = '2'

        response['Location'] = data['poll_url']

    return response


def replay_submission(previous, pid, lang, source):

    if (
        previous.problem_id,
        previous.language,
        previous.source_code,
    ) != (
        pid,
        lang,
        source,
    ):

        return error(
            'This request ID belongs to a different '
            'submission.',
            409,
        )

    if getattr(previous, 'evaluation_job', None):

        return queued_response(
            previous,
            replay=True,
        )

    return JsonResponse(
        dict(
            **summary(previous),
            samples=[],
            compiler='',
            replay=True,
        )
    )


@require_GET
@never_cache
def submission_status(request, sid):

    if not request.user.is_authenticated:

        return error(
            'Sign in to continue.',
            401,
        )

    submission = (
        Submission.objects
        .select_related('evaluation_job')
        .filter(
            pk=sid,
            user=request.user,
        )
        .first()
    )

    if submission is None:

        return error(
            'Submission unavailable.',
            404,
        )

    return JsonResponse(
        submission_status_payload(submission)
    )

@require_GET
@never_cache
def active_submission(request):

    if not request.user.is_authenticated:

        return error(
            'Sign in to continue.',
            401,
        )

    submission = (
        Submission.objects
        .select_related('evaluation_job')
        .filter(
            user=request.user,
            status__in=(
                'PENDING',
                'RUNNING',
            ),
            evaluation_job__state__in=(
                queue_service.ACTIVE_JOB_STATES
            ),
        )
        .order_by('submitted_at', 'id')
        .first()
    )

    return JsonResponse({
        'submission': (
            submission_status_payload(submission)
            if submission is not None
            else None
        ),
    })
@require_POST
@never_cache
def execute(request, pid, submit=False):

    if not request.user.is_authenticated:

        return error(
            'Sign in to continue.',
            401,
        )

    problem = (
        Problem.objects
        .select_related('contest')
        .filter(
            pk=pid,
            is_active=True,
        )
        .first()
    )

    now = timezone.now()

    if problem and finished(
        request.user,
        problem.contest,
    ):

        return error(
            'You have already submitted and ended '
            'this contest.',
            403,
        )

    if not problem or not eligible(
        request.user,
        problem.contest,
        now,
    ):

        return error(
            'Registration and a live internal contest '
            'are required.',
            403,
        )

    try:

        body = json.loads(request.body)

        lang = body['language']
        source = body['source_code']

    except (ValueError, TypeError, KeyError):

        return error(
            'Expected language and source_code.',
            400,
        )

    if (
        not isinstance(lang, str)
        or lang not in languages(problem.contest)
    ):

        return error(
            'Language unavailable.',
            400,
        )

    if (
        not isinstance(source, str)
        or len(source) > 64000
        or not source.strip()
        or '\x00' in source
    ):

        return error(
            'Enter 1–64000 characters of code.',
            400,
        )

    try:

        source.encode('utf-8')

    except UnicodeError:

        return error(
            'Source must be UTF-8.',
            400,
        )

    key = (
        request.headers.get('Idempotency-Key', '')
        if submit else ''
    )

    if key and not re.fullmatch(
        r'[A-Za-z0-9_-]{1,80}',
        key,
    ):

        return error(
            'Invalid request ID.',
            400,
        )

    try:

        # Replay existing asynchronous submissions.

        if (
            submit
            and settings.BUILD_X_ASYNC_SUBMISSIONS
            and key
        ):

            previous = (
                Submission.objects
                .select_related('evaluation_job')
                .filter(
                    user=request.user,
                    job_id=key,
                )
                .first()
            )

            if previous:

                return replay_submission(
                    previous,
                    pid,
                    lang,
                    source,
                )

        engine = grading.route(
            lang,
            problem,
            submit,
        )

        if engine == 'unavailable':

            return error(
                'No trusted judge or local compiler is configured for this language.',
                503,
            )

        if engine == 'local' and not (
            40 <= problem.memory_limit_mb <= 1024
            and 1 <= problem.time_limit_ms <= 30000
        ):

            return error(
                'Local execution needs 40–1024 MB and '
                'a time limit up to 30 seconds.',
                409,
            )

        # Asynchronous submission path.

        if (
            submit
            and settings.BUILD_X_ASYNC_SUBMISSIONS
            and engine in ('local', 'judge0')
        ):

            cases = grading.execution_cases(
                problem,
                True,
            )

            if not cases:

                return error(
                    'No usable test cases for this action.',
                    409,
                )

            def admission_check(contest, current):

                if not eligible(
                    request.user,
                    contest,
                    timezone.now(),
                ):

                    raise QueueAdmissionDenied

                if lang not in languages(contest):

                    raise QueueAdmissionDenied

            submission, created = (
                queue_service.enqueue_submission(
                    user=request.user,
                    problem=problem,
                    language=lang,
                    source=source,
                    received=now,
                    engine=engine,
                    cases=cases,
                    key=key,
                    admission_check=admission_check,
                )
            )

            return queued_response(
                submission,
                replay=not created,
            )

        # Existing synchronous execution path.

        with grading.reserve(request.user.pk):

            if key:

                previous = (
                    Submission.objects
                    .select_related('evaluation_job')
                    .filter(
                        user=request.user,
                        job_id=key,
                    )
                    .first()
                )

                if previous:

                    return replay_submission(
                        previous,
                        pid,
                        lang,
                        source,
                    )

            if active_queue_jobs(
                request.user
            ).exists():

                return error(
                    'You already have an outstanding '
                    'submission. Wait for evaluation.',
                    429,
                )

            cases = grading.execution_cases(
                problem,
                submit,
            )

            preview_only = (
                engine == 'preview'
                and any(
                    not case['is_public']
                    for case in cases
                )
            )

            if preview_only:

                cases = [
                    case for case in cases
                    if case['is_public']
                ]

            if not cases:

                return error(
                    'No usable test cases for this action.',
                    409,
                )

            results, compiler = grading.evaluate(
                engine,
                problem,
                lang,
                source,
                cases,
            )

            status = grading.overall_verdict(
                results
            )

            data = dict(
                status=status,
                compiler=compiler,
                samples=[
                    dict(
                        case=case['case'],
                        verdict=result['verdict'],
                        output=result['actual_output'],
                        error=result['error_output'],
                    )
                    for case, result in zip(
                        cases,
                        results,
                        strict=True,
                    )
                    if case['is_public']
                ],
            )

            if preview_only:

                data.update(
                    preview=True,
                    score=sum(
                        result['marks_awarded']
                        for result in results
                    ),
                    max_score=sum(
                        case['marks']
                        for case in cases
                    ),
                )

            elif submit:

                submission = grading.save_attempt(
                    request.user,
                    problem,
                    lang,
                    source,
                    now,
                    engine,
                    cases,
                    results,
                    status,
                    compiler,
                    key,
                )

                data.update(
                    summary(submission)
                )

            return JsonResponse(
                data,
                status=(
                    201
                    if submit and not preview_only
                    else 200
                ),
            )

    except QueueAdmissionDenied:

        return error(
            'Contest eligibility or language rules changed.',
            403,
        )

    except (
        queue_service.QueueFull,
        queue_service.UserQueueFull,
    ) as exc:

        response = error(str(exc), 429)

        response['Retry-After'] = '2'

        return response

    except queue_service.IdempotencyConflict as exc:

        return error(str(exc), 409)

    except queue_service.QueueUnavailable as exc:

        return error(str(exc), 503)

    except grading.Timeout:

        return error(
            'An evaluation is running or the judge '
            'is busy. Please retry shortly.',
            429,
        )

    except (
        grading.ChangedCases,
        Problem.DoesNotExist,
        Contest.DoesNotExist,
        OSError,
        ValueError,
    ):

        return error(
            'Test data is unavailable or changed. '
            'Refresh or contact the organizer.',
            409,
        )

    except wandbox.SampleError as exc:

        return error(str(exc), 503)

    except judge.JudgeUnavailable:

        return error(
            'Judge unavailable. No score recorded. '
            'Please retry.',
            503,
        )

    except OperationalError:

        return error(
            'Storage is busy. Check your attempts '
            'before retrying.',
            503,
        )

@require_POST
@never_cache
@require_POST
@never_cache
def finish_contest(request, cid):

    if not request.user.is_authenticated:

        return error(
            'Sign in to continue.',
            401,
        )

    contest = Contest.objects.filter(
        pk=cid,
        is_internal=True,
    ).first()

    if not contest:

        return error(
            'Contest not found.',
            404,
        )

    reason = request.GET.get('reason', '').strip().lower()
    if not reason and request.body:
        try:
            body_data = json.loads(request.body.decode('utf-8'))
            if isinstance(body_data, dict):
                reason = str(body_data.get('reason') or '').strip().lower()
        except (ValueError, UnicodeDecodeError):
            reason = ''
    suffix = '?submitted=1&reason=tab_limit' if reason == 'tab_limit' else '?submitted=1'

    if finished(request.user, contest):

        return JsonResponse({
            'completed': True,
            'redirect_url': (
                reverse('arena', args=[contest.pk])
                + suffix
            ),
        })

    try:

        with ExitStack() as stack:

            stack.enter_context(
                grading.lock(
                    f'user-{request.user.pk}'
                )
            )

            if connection.vendor == 'sqlite':

                stack.enter_context(
                    grading.lock(
                        'sqlite-writer',
                        15,
                    )
                )

            stack.enter_context(
                transaction.atomic()
            )

            contest.refresh_from_db()

            completion = (
                ContestCompletion.objects
                .filter(
                    contest=contest,
                    user=request.user,
                )
                .first()
            )

            if completion is None:

                if not eligible(
                    request.user,
                    contest,
                    timezone.now(),
                ):

                    return error(
                        'Registration and a live internal '
                        'contest are required.',
                        403,
                    )

                if active_queue_jobs(
                    request.user
                ).filter(
                    submission__contest=contest
                ).exists():

                    return error(
                        'Wait for your outstanding '
                        'submission to finish evaluating.',
                        409,
                    )

                completion, _ = (
                    ContestCompletion.objects
                    .get_or_create(
                        contest=contest,
                        user=request.user,
                    )
                )

    except grading.Timeout:

        return error(
            'Evaluation or storage is busy. '
            'Please retry shortly.',
            429,
        )

    except OperationalError:

        return error(
            'Storage is busy. Please retry shortly.',
            503,
        )

    return JsonResponse({
        'completed': True,
        'completed_at': (
            completion.completed_at.isoformat()
        ),
        'redirect_url': (
            reverse('arena', args=[contest.pk])
            + suffix
        ),
    })

@login_required
@never_cache
def history(request, cid):
    contest = get_object_or_404(Contest, pk=cid, is_internal=True)
    attempts = Submission.objects.filter(contest=contest, user=request.user).select_related('problem')
    page = Paginator(attempts, 15).get_page(request.GET.get('page'))
    is_finished = finished(request.user, contest)
    return render(request, 'history.html', dict(
        contest=contest,
        page=page,
        finished=is_finished,
        live=live(contest, timezone.now()) and not is_finished,
    ))


@require_GET
@never_cache
def attempt_detail(request, sid):
    if not request.user.is_authenticated:
        return error('Sign in to continue.', 401)
    sub = Submission.objects.filter(user=request.user, pk=sid).first()
    if sub is None:
        return error('Submission unavailable.', 404)
    return JsonResponse(dict(**summary(sub), source_code=sub.source_code, compiler=sub.compiler_output,
                             tests=[dict(number=i, verdict=r.verdict, points=r.marks_awarded)
                                    for i, r in enumerate(sub.test_results.all(), 1)]))


@login_required
def boards(request):
    if not request.user.is_staff:
        messages.warning(request, 'Leaderboard standings are restricted to club administrators.')
        return redirect('dashboard')
    now = timezone.now()
    contests = [c for c in Contest.objects.filter(is_internal=True).order_by('-Contest_Date')
                if c.effective_start <= now]
    return render(request, 'boards.html', {'contests': contests})



@require_GET
@never_cache
def rankings(request, cid=None):
    if not request.user.is_authenticated:
        return error('Sign in to continue.', 401)

    if not request.user.is_staff:
        return error(
            'Leaderboard standings are available to administrators only.',
            403
        )

    now = timezone.now()
    contests = Contest.objects.filter(is_internal=True)

    if cid is not None:
        contests = contests.filter(pk=cid)

    totals, frozen = {}, []
    found = False

    for contest in contests:
        if contest.effective_start > now:
            continue

        found = True

        freeze = bool(
            live(contest, now)
            and contest.freeze_leaderboard_at
            and contest.freeze_leaderboard_at <= now
        )

        if freeze:
            frozen.append(contest.pk)

        for uid, item in services.contest_scores(contest, freeze).items():
            row = totals.setdefault(
                uid,
                dict(
                    name=item['user'].username,
                    score=0,
                    solved=0,
                    penalty=0,
                    last=item['last_submission_at'],
                    me=uid == request.user.pk
                )
            )

            row['score'] += item['total_score']
            row['solved'] += item['problems_solved']
            row['penalty'] += item['total_penalty_seconds']
            row['last'] = max(
                row['last'],
                item['last_submission_at']
            )

    if cid is not None and not found:
        return error('Contest unavailable.', 404)

    # Calculate rankings before search and pagination.
    ids = sorted(
        totals,
        key=lambda i: (
            -totals[i]['score'],
            -totals[i]['solved'],
            totals[i]['penalty'],
            totals[i]['last'],
            i
        )
    )

    rows = [
        dict(rank=n, **totals[i])
        for n, i in enumerate(ids, 1)
    ]

    # Statistics for the entire selected leaderboard.
    total_participants = len(rows)

    statistics = {
        'total_participants': total_participants,
        'highest_score': max(
            (row['score'] for row in rows),
            default=0
        ),
        'average_score': round(
            sum(row['score'] for row in rows)
            / total_participants, 2
        ) if total_participants else 0,
        'total_solved': sum(
            row['solved'] for row in rows
        ),
    }

    # Case-insensitive participant search.
    search = request.GET.get('search', '').strip().casefold()

    if search:
        rows = [
            row for row in rows
            if search in row['name'].casefold()
        ]

    filtered_count = len(rows)

    response = {
        'frozen': frozen,
        'rows': rows,
        'statistics': statistics,
        'filtered_count': filtered_count,
    }

    # Optional pagination.
    if 'page' in request.GET or 'page_size' in request.GET:

        try:
            page_size = int(
                request.GET.get('page_size', 25)
            )
        except (ValueError, TypeError):
            page_size = 25

        page_size = max(1, min(page_size, 100))

        paginator = Paginator(rows, page_size)

        page = paginator.get_page(
            request.GET.get('page', 1)
        )

        response['rows'] = list(page.object_list)

        response['pagination'] = {
            'current_page': page.number,
            'total_pages': paginator.num_pages,
            'page_size': page_size,
            'total_results': filtered_count,
            'has_next': page.has_next(),
            'has_previous': page.has_previous(),
        }

    return JsonResponse(response)


urlpatterns = [
    path('contests/<int:cid>/code/', editor, name='arena'),
    path('contests/<int:cid>/attempts/', history, name='arena_history'),
    path('api/contests/<int:cid>/finish/', finish_contest, name='arena_finish'),
    path('api/submissions/<int:sid>/', attempt_detail, name='arena_attempt'),
    path('standings/', boards, name='boards'),
    path('api/problems/<int:pid>/runs/', execute, name='arena_run'),
    path('api/problems/<int:pid>/submissions/', execute, {'submit': True}, name='arena_submit'),
    path('api/leaderboard/', rankings, name='overall'),
    path('api/contests/<int:cid>/leaderboard/', rankings, name='standings'),
    path(
        'api/submissions/<int:sid>/status/',
        submission_status,
        name='arena_submission_status'
    ),
    path(
        'api/submissions/active/',
        active_submission,
        name='arena_active_submission'
    ),
]
