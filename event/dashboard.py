"""Centralized coding contest dashboard and evaluation monitoring."""

from urllib.parse import urlencode

from django.conf import settings
from django.core.paginator import Paginator
from django.db.models import Count, F, Q
from django.db.models.functions import Coalesce
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .models import (
    Contest,
    Problem,
    Submission,
    SubmissionJob,
    TestCase,
)

from .views import coordinator_required


UNRANKED_STATUSES = (
    'PENDING',
    'RUNNING',
    'SYSTEM_ERROR',
    'DISQUALIFIED',
)


def evaluation_metrics():
    """Return aggregate evaluation and queue statistics."""

    submissions = Submission.objects.filter(
        contest__is_internal=True,
    )

    submission_counts = submissions.aggregate(
        total=Count('pk'),

        evaluated=Count(
            'pk',
            filter=~Q(status__in=UNRANKED_STATUSES),
        ),

        accepted=Count(
            'pk',
            filter=Q(status='ACCEPTED'),
        ),

        pending=Count(
            'pk',
            filter=Q(status='PENDING'),
        ),

        running=Count(
            'pk',
            filter=Q(status='RUNNING'),
        ),

        system_errors=Count(
            'pk',
            filter=Q(status='SYSTEM_ERROR'),
        ),
    )

    queue_counts = SubmissionJob.objects.aggregate(
        queued=Count(
            'pk',
            filter=Q(state='QUEUED'),
        ),

        running=Count(
            'pk',
            filter=Q(state='RUNNING'),
        ),

        completed=Count(
            'pk',
            filter=Q(state='COMPLETED'),
        ),

        failed=Count(
            'pk',
            filter=Q(state='FAILED'),
        ),

        cancelled=Count(
            'pk',
            filter=Q(state='CANCELLED'),
        ),
    )

    queue_counts['outstanding'] = (
        queue_counts['queued']
        + queue_counts['running']
    )

    queue_counts['capacity'] = (
        settings.BUILD_X_QUEUE_LIMIT
    )

    queue_counts['enabled'] = (
        settings.BUILD_X_ASYNC_SUBMISSIONS
    )

    return {
        'submissions': submission_counts,
        'queue': queue_counts,
    }


def staff_dashboard_context():
    """Build the coordinator coding dashboard."""

    now = timezone.now()

    contests = Contest.objects.filter(
        is_internal=True,
    )

    live_contests = (
        contests.annotate(
            effective_start_value=Coalesce(
                'start_time',
                'Contest_Date',
            )
        )
        .filter(
            Contest_State=True,
            effective_start_value__lte=now,
        )
        .filter(
            Q(end_time__isnull=True)
            | Q(end_time__gt=now)
        )
    )

    problems = Problem.objects.filter(
        contest__is_internal=True,
    )

    test_cases = TestCase.objects.filter(
        problem__contest__is_internal=True,
    )

    case_counts = test_cases.aggregate(
        total=Count('pk'),

        public=Count(
            'pk',
            filter=Q(is_public=True),
        ),

        hidden=Count(
            'pk',
            filter=Q(is_public=False),
        ),
    )

    overview = {
        'contests': contests.count(),
        'live_contests': live_contests.count(),
        'problems': problems.count(),
        'test_cases': case_counts['total'],
        'public_cases': case_counts['public'],
        'hidden_cases': case_counts['hidden'],
    }

    recent_contests = list(
        contests.order_by(
            '-Contest_Date',
            '-pk',
        )[:8]
    )

    contest_ids = [
        contest.pk
        for contest in recent_contests
    ]

    # Aggregate each relationship separately.
    # This avoids multiplying rows through large joins.

    problem_counts = dict(
        Problem.objects.filter(
            contest_id__in=contest_ids,
        )
        .values('contest_id')
        .annotate(total=Count('pk'))
        .values_list('contest_id', 'total')
    )

    testcase_counts = dict(
        TestCase.objects.filter(
            problem__contest_id__in=contest_ids,
        )
        .values('problem__contest_id')
        .annotate(total=Count('pk'))
        .values_list(
            'problem__contest_id',
            'total',
        )
    )

    submission_counts = dict(
        Submission.objects.filter(
            contest_id__in=contest_ids,
        )
        .values('contest_id')
        .annotate(total=Count('pk'))
        .values_list('contest_id', 'total')
    )

    contest_rows = [
        {
            'contest': contest,

            'problem_count': problem_counts.get(
                contest.pk,
                0,
            ),

            'testcase_count': testcase_counts.get(
                contest.pk,
                0,
            ),

            'submission_count': submission_counts.get(
                contest.pk,
                0,
            ),
        }

        for contest in recent_contests
    ]

    recent_problems = list(
        problems.values(
            'id',
            'title',
            'contest_id',
            'is_active',
            contest_name=F('contest__Contest_Name'),
        )
        .annotate(
            testcase_count=Count('test_cases')
        )
        .order_by('-id')[:8]
    )

    metrics = evaluation_metrics()

    return {
        'overview': overview,
        'submissions': metrics['submissions'],
        'queue': metrics['queue'],
        'contest_rows': contest_rows,
        'recent_problems': recent_problems,
    }


def student_coding_context(user):
    """Return coding activity belonging only to this student."""

    submissions = Submission.objects.filter(
        user=user,
        contest__is_internal=True,
    )

    stats = submissions.aggregate(
        total=Count('pk'),

        accepted=Count(
            'pk',
            filter=Q(status='ACCEPTED'),
        ),

        pending=Count(
            'pk',
            filter=Q(
                status__in=('PENDING', 'RUNNING')
            ),
        ),

        contests=Count(
            'contest_id',
            distinct=True,
        ),
    )

    recent = list(
        submissions.values(
            'id',
            'contest_id',
            'status',
            'score',
            'max_score',
            'submitted_at',
            contest_name=F('contest__Contest_Name'),
            problem_title=F('problem__title'),
        )
        .order_by(
            '-submitted_at',
            '-id',
        )[:6]
    )

    labels = dict(Submission.STATUS_CHOICES)

    for row in recent:
        row['status_label'] = labels.get(
            row['status'],
            row['status'],
        )

    return {
        'stats': stats,
        'recent': recent,
    }


@coordinator_required
@require_GET
@never_cache
def evaluation_dashboard(request):
    """Read-only coordinator submission evaluation monitor."""

    contest_filter = request.GET.get(
        'contest',
        '',
    ).strip()

    status_filter = request.GET.get(
        'status',
        '',
    ).strip()

    search = request.GET.get(
        'q',
        '',
    ).strip()[:100]

    labels = dict(Submission.STATUS_CHOICES)

    submissions = Submission.objects.filter(
        contest__is_internal=True,
    )

    if (
        contest_filter.isdecimal()
        and len(contest_filter) <= 18
    ):
        submissions = submissions.filter(
            contest_id=int(contest_filter),
        )
    else:
        contest_filter = ''

    if status_filter in labels:
        submissions = submissions.filter(
            status=status_filter,
        )
    else:
        status_filter = ''

    if search:
        submissions = submissions.filter(
            Q(user__username__icontains=search)
            | Q(problem__title__icontains=search)
            | Q(contest__Contest_Name__icontains=search)
        )

    # Fetch metadata only.
    # Source code, hidden inputs and judge outputs
    # are deliberately excluded.

    submissions = submissions.values(
        'id',
        'contest_id',
        'status',
        'language',
        'score',
        'max_score',
        'submitted_at',
        'attempt_count',

        participant=F('user__username'),

        contest_name=F(
            'contest__Contest_Name'
        ),

        problem_title=F('problem__title'),

        job_state=F(
            'evaluation_job__state'
        ),

        retry_count=F(
            'evaluation_job__retry_count'
        ),
    ).order_by(
        '-submitted_at',
        '-id',
    )

    paginator = Paginator(
        submissions,
        25,
    )

    page_obj = paginator.get_page(
        request.GET.get('page', 1)
    )

    rows = list(page_obj.object_list)

    for row in rows:
        row['status_label'] = labels.get(
            row['status'],
            row['status'],
        )

    querystring = urlencode({
        'contest': contest_filter,
        'status': status_filter,
        'q': search,
    })

    return render(
        request,
        'manage/evaluation_dashboard.html',
        {
            'title': 'Submission Evaluation',

            'metrics': evaluation_metrics(),

            'contests': Contest.objects.filter(
                is_internal=True,
            ).order_by('Contest_Name'),

            'status_choices': (
                Submission.STATUS_CHOICES
            ),

            'contest_filter': contest_filter,
            'status_filter': status_filter,
            'search': search,
            'rows': rows,
            'page_obj': page_obj,
            'querystring': querystring,
        }
    )