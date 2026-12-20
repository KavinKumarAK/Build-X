from django.db import transaction
from django.db.models import Count, Max, Q, Sum
from django.db.models.functions import Coalesce

from registration.models import Registration
from registration.views import extract_reg_no, generate_unique_cert_no

from .models import Contest, LeaderboardEntry, Problem, Submission, get_test_case_limits


EVALUATED_EXCLUDE_STATUSES = ('PENDING', 'RUNNING', 'DISQUALIFIED')
VALID_DIFFICULTIES = {code for code, _ in Problem.DIFFICULTY_CHOICES}


def annotate_contest_metrics(queryset):
    """Annotate contest querysets with participant, attendance, and problem counts."""
    return queryset.annotate(
        participant_count=Count('registrations', distinct=True),
        attended_count=Count(
            'registrations',
            filter=Q(registrations__Attendance=True),
            distinct=True,
        ),
        problems_total=Count('problems', distinct=True),
    )


def annotate_problem_metrics(queryset):
    """Annotate problem querysets with public/hidden test-case counts and total marks."""
    return queryset.annotate(
        pub_cases=Count('test_cases', filter=Q(test_cases__is_public=True), distinct=True),
        hid_cases=Count('test_cases', filter=Q(test_cases__is_public=False), distinct=True),
        sum_marks=Coalesce(Sum('test_cases__marks'), 0),
    )


def get_contest_problems(contest, difficulty='all', search_query=''):
    """Return ordered, annotated problems for a contest with optional difficulty/search filters."""
    qs = annotate_problem_metrics(contest.problems.all()).order_by('order', 'id')
    if difficulty in VALID_DIFFICULTIES:
        qs = qs.filter(difficulty=difficulty)
    if search_query:
        qs = qs.filter(
            Q(title__icontains=search_query)
            | Q(slug__icontains=search_query)
            | Q(description__icontains=search_query)
        )
    return qs


def get_next_problem_order(contest):
    """Return the next sequential order number for a new problem inside contest."""
    max_order = contest.problems.aggregate(max_order=Max('order'))['max_order']
    return (max_order or 0) + 1


def get_problem_deletion_impact(problem):
    """Summarize dependent records affected before deleting a problem."""
    return {
        'test_case_count': problem.test_cases.count(),
        'submission_count': problem.submissions.count(),
    }


def sync_contest_registrations(contest):
    """Keep linked Registration contest name and link synchronized after contest edits."""
    return Registration.objects.filter(contest=contest).update(
        Event_Name=contest.Contest_Name,
        contest_link=contest.Contest_Link or '',
    )


def _find_matching_registration(contest, user):
    """Find a Registration record for user in contest by FK or legacy Event_Name."""
    reg_no = extract_reg_no(user.username)
    contest_q = Q(contest=contest) | Q(contest__isnull=True, Event_Name__iexact=contest.Contest_Name)
    user_q = Q(Reg_No__iexact=reg_no)
    if user.email:
        user_q |= Q(Email_id__iexact=user.email)
    return Registration.objects.filter(contest_q).filter(user_q).first()


@transaction.atomic
def recalculate_contest_leaderboard(contest, respect_freeze=False):
    """
    Recompute rank, total_score, problems_solved, and penalty seconds for a contest.
    Designed for both Django Admin actions and teammate judge/leaderboard integration.
    """
    submissions = Submission.objects.filter(contest=contest).exclude(
        status='DISQUALIFIED'
    ).select_related('user', 'problem').order_by('submitted_at', 'id')

    if respect_freeze and contest.freeze_leaderboard_at:
        submissions = submissions.filter(submitted_at__lte=contest.freeze_leaderboard_at)

    per_user = {}
    start_ref = contest.effective_start

    for sub in submissions:
        uid = sub.user_id
        bucket = per_user.setdefault(uid, {
            'user': sub.user,
            'problems': {},
            'submissions_count': 0,
            'last_submission_at': None,
        })
        bucket['submissions_count'] += 1
        bucket['last_submission_at'] = sub.submitted_at

        if sub.status in EVALUATED_EXCLUDE_STATUSES:
            continue

        prob_state = bucket['problems'].setdefault(sub.problem_id, {
            'best_score': 0,
            'solved': False,
            'first_ac_at': None,
        })
        if sub.score > prob_state['best_score']:
            prob_state['best_score'] = sub.score
        if sub.status == 'ACCEPTED':
            prob_state['solved'] = True
            if prob_state['first_ac_at'] is None:
                prob_state['first_ac_at'] = sub.submitted_at

    # Remove stale entries for users with zero remaining non-disqualified submissions
    LeaderboardEntry.objects.filter(contest=contest).exclude(user_id__in=per_user.keys()).delete()

    entries = []
    for uid, data in per_user.items():
        total_score = sum(p['best_score'] for p in data['problems'].values())
        problems_solved = sum(1 for p in data['problems'].values() if p['solved'])
        total_penalty_seconds = 0
        for p in data['problems'].values():
            if p['solved'] and p['first_ac_at'] and start_ref:
                total_penalty_seconds += max(0, int((p['first_ac_at'] - start_ref).total_seconds()))

        reg = _find_matching_registration(contest, data['user'])
        reg_no = (reg.Reg_No if reg and reg.Reg_No else extract_reg_no(data['user'].username))[:20]

        entry, _ = LeaderboardEntry.objects.update_or_create(
            contest=contest,
            user=data['user'],
            defaults={
                'reg_no': reg_no,
                'total_score': total_score,
                'problems_solved': problems_solved,
                'total_penalty_seconds': total_penalty_seconds,
                'submissions_count': data['submissions_count'],
                'last_submission_at': data['last_submission_at'],
            },
        )
        entries.append(entry)

    entries.sort(
        key=lambda e: (
            -e.total_score,
            -e.problems_solved,
            e.total_penalty_seconds,
            e.last_submission_at.timestamp() if e.last_submission_at else float('inf'),
            e.user_id,
        )
    )

    for idx, entry in enumerate(entries, start=1):
        if entry.rank != idx:
            entry.rank = idx
            entry.save(update_fields=['rank'])

    return len(entries)


@transaction.atomic
def sync_leaderboard_to_registrations(contest):
    """
    Propagate solved problem counts, attendance, and certificate IDs to Registration records.
    """
    updated = 0
    entries = LeaderboardEntry.objects.filter(contest=contest).select_related('user')
    for entry in entries:
        reg = _find_matching_registration(contest, entry.user)
        if not reg:
            continue
        changed_fields = []
        if reg.contest_id is None:
            reg.contest = contest
            changed_fields.append('contest')
        if reg.problem_solved != entry.problems_solved:
            reg.problem_solved = entry.problems_solved
            changed_fields.append('problem_solved')
        if entry.submissions_count > 0 and not reg.Attendance:
            reg.Attendance = True
            changed_fields.append('Attendance')
        if reg.Attendance and not reg.Certificate_No:
            reg.Certificate_No = generate_unique_cert_no(reg.Reg_No, reg.Event_Name)
            changed_fields.append('Certificate_No')
        if changed_fields:
            reg.save(update_fields=changed_fields)
            updated += 1
    return updated
