from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from event.forms import ContestManageForm, ProblemManageForm
from event.models import Contest, Event, Problem, get_test_case_limits
from event.services import (
    VALID_DIFFICULTIES,
    annotate_contest_metrics,
    get_contest_problems,
    get_next_problem_order,
    get_problem_deletion_impact,
    sync_contest_registrations,
)
from registration.models import Registration
from registration.views import (
    build_registrations_csv_response,
    generate_unique_cert_no,
    models_q_filter,
)


def coordinator_required(view_func):
    """Restrict access to authenticated staff users (admins / club coordinators)."""
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), settings.LOGIN_URL)
        if not request.user.is_staff:
            messages.error(request, "Admin or Club Coordinator permissions are required to manage contests.")
            return redirect('dashboard')
        return view_func(request, *args, **kwargs)
    return _wrapped


def _contest_registrations_queryset(contest):
    """Return registrations linked to contest either via FK or matching legacy Event_Name."""
    return Registration.objects.filter(
        Q(contest=contest) | Q(contest__isnull=True, Event_Name__iexact=contest.Contest_Name)
    ).order_by('-id')


def _get_contest_and_problem(contest_id, problem_id):
    """Fetch a contest and a problem strictly scoped to that contest."""
    contest = get_object_or_404(Contest, pk=contest_id)
    problem = get_object_or_404(Problem, pk=problem_id, contest=contest)
    return contest, problem


def home(request):
    return render(request, 'registration/home.html')


def events(request):
    events_qs = Event.objects.all().order_by('-Event_Date')
    return render(request, 'events.html', {
        'events': events_qs,
        'title': 'Events',
    })


def contests(request):
    contests_qs = Contest.objects.annotate(
        reg_count=Count('registrations', distinct=True)
    ).order_by('-Contest_Date')
    registered_contest_ids = set()
    registered_event_names = set()
    if request.user.is_authenticated:
        user_regs = Registration.objects.filter(models_q_filter(request.user))
        registered_contest_ids = set(
            user_regs.exclude(contest__isnull=True).values_list('contest_id', flat=True)
        )
        registered_event_names = set(user_regs.values_list('Event_Name', flat=True))

    return render(request, 'contests.html', {
        'contests': contests_qs,
        'title': 'Contests',
        'registered_contest_ids': registered_contest_ids,
        'registered_event_names': registered_event_names,
    })


@coordinator_required
def manage_contests(request):
    """Coordinator dashboard listing contests with filtering and registration counts."""
    status_filter = request.GET.get('status', 'all').strip().lower()
    search_query = request.GET.get('q', '').strip()

    contests_qs = annotate_contest_metrics(
        Contest.objects.select_related('created_by')
    ).order_by('-Contest_Date')

    if status_filter == 'active':
        contests_qs = contests_qs.filter(Contest_State=True)
    elif status_filter == 'closed':
        contests_qs = contests_qs.filter(Contest_State=False)
    else:
        status_filter = 'all'

    if search_query:
        contests_qs = contests_qs.filter(
            Q(Contest_Name__icontains=search_query) | Q(Contest_Description__icontains=search_query)
        )

    return render(request, 'manage/contest_list.html', {
        'title': 'Manage Contests',
        'contests': contests_qs,
        'status_filter': status_filter,
        'search_query': search_query,
        'total_count': Contest.objects.count(),
        'active_count': Contest.objects.filter(Contest_State=True).count(),
        'total_registrations': Registration.objects.filter(contest__isnull=False).count(),
    })


@coordinator_required
def contest_create(request):
    """Create a new coding contest."""
    if request.method == 'POST':
        form = ContestManageForm(request.POST)
        if form.is_valid():
            contest = form.save(commit=False)
            contest.created_by = request.user
            contest.save()
            messages.success(request, f'Contest "{contest.Contest_Name}" created successfully.')
            return redirect('manage_contests')
    else:
        form = ContestManageForm(initial={
            'Contest_State': True,
            'is_internal': True,
            'allow_direct_entry': True,
            'allowed_languages': 'python,cpp,c,java',
        })

    return render(request, 'manage/contest_form.html', {
        'title': 'Create Contest',
        'form': form,
        'is_edit': False,
    })


@coordinator_required
def contest_edit(request, pk):
    """Edit an existing coding contest and keep linked registrations synced."""
    contest = get_object_or_404(Contest, pk=pk)
    if request.method == 'POST':
        form = ContestManageForm(request.POST, instance=contest)
        if form.is_valid():
            updated_contest = form.save()
            sync_contest_registrations(updated_contest)
            messages.success(request, f'Contest "{updated_contest.Contest_Name}" updated successfully.')
            return redirect('manage_contests')
    else:
        form = ContestManageForm(instance=contest)

    return render(request, 'manage/contest_form.html', {
        'title': f'Edit {contest.Contest_Name}',
        'form': form,
        'contest': contest,
        'is_edit': True,
    })


@coordinator_required
def contest_delete(request, pk):
    """Confirm and delete a contest while preserving historical registration records."""
    contest = get_object_or_404(Contest, pk=pk)
    linked_registrations_count = _contest_registrations_queryset(contest).count()

    if request.method == 'POST':
        name = contest.Contest_Name
        contest.delete()
        messages.success(request, f'Contest "{name}" has been deleted.')
        return redirect('manage_contests')

    return render(request, 'manage/contest_confirm_delete.html', {
        'title': f'Delete {contest.Contest_Name}',
        'contest': contest,
        'linked_registrations_count': linked_registrations_count,
    })


@coordinator_required
def contest_participants(request, pk):
    """Display and filter participant registration details for a specific contest."""
    contest = get_object_or_404(Contest, pk=pk)
    base_qs = _contest_registrations_queryset(contest)

    search_query = request.GET.get('q', '').strip()
    attendance_filter = request.GET.get('attendance', 'all').strip().lower()

    participants = base_qs
    if attendance_filter == 'attended':
        participants = participants.filter(Attendance=True)
    elif attendance_filter == 'pending':
        participants = participants.filter(Attendance=False)
    else:
        attendance_filter = 'all'

    if search_query:
        participants = participants.filter(
            Q(Name__icontains=search_query)
            | Q(Reg_No__icontains=search_query)
            | Q(Email_id__icontains=search_query)
            | Q(Department__icontains=search_query)
            | Q(Hacker_Rank_Username__icontains=search_query)
        )

    total_registered = base_qs.count()
    attended_count = base_qs.filter(Attendance=True).count()

    return render(request, 'manage/contest_participants.html', {
        'title': f'Participants — {contest.Contest_Name}',
        'contest': contest,
        'participants': participants,
        'search_query': search_query,
        'attendance_filter': attendance_filter,
        'total_registered': total_registered,
        'attended_count': attended_count,
        'pending_count': total_registered - attended_count,
    })


@require_POST
@coordinator_required
def toggle_participant_attendance(request, pk, reg_id):
    """Toggle attendance for a participant registration and ensure a Certificate ID exists."""
    contest = get_object_or_404(Contest, pk=pk)
    reg = get_object_or_404(_contest_registrations_queryset(contest), pk=reg_id)

    reg.Attendance = not reg.Attendance
    if reg.contest is None:
        reg.contest = contest
    if reg.Attendance and not reg.Certificate_No:
        reg.Certificate_No = generate_unique_cert_no(reg.Reg_No, reg.Event_Name)
    reg.save()

    status_word = "Attended" if reg.Attendance else "Pending"
    messages.success(request, f"Marked {reg.Name} ({reg.Reg_No}) as {status_word}.")
    return redirect('contest_participants', pk=contest.pk)


@coordinator_required
def export_contest_participants_csv(request, pk):
    """Export participant registrations for a single contest to sanitized CSV."""
    contest = get_object_or_404(Contest, pk=pk)
    participants = _contest_registrations_queryset(contest)
    safe_slug = ''.join(ch if ch.isalnum() else '_' for ch in contest.Contest_Name.lower()).strip('_') or 'contest'
    filename = f"{safe_slug}_participants_{timezone.now().strftime('%Y%m%d_%H%M%S')}.csv"
    return build_registrations_csv_response(participants, filename)


@coordinator_required
def manage_contest_problems(request, contest_id):
    """List and filter coding problems configured for a contest."""
    contest = get_object_or_404(Contest, pk=contest_id)
    difficulty_filter = request.GET.get('difficulty', 'all').strip().lower()
    if difficulty_filter not in VALID_DIFFICULTIES:
        difficulty_filter = 'all'
    search_query = request.GET.get('q', '').strip()

    all_problems = list(get_contest_problems(contest))
    filtered_problems = (
        get_contest_problems(contest, difficulty=difficulty_filter, search_query=search_query)
        if (difficulty_filter != 'all' or search_query)
        else all_problems
    )

    total_test_cases = sum(p.pub_cases + p.hid_cases for p in all_problems)
    total_marks = sum(p.sum_marks for p in all_problems)
    _, max_public, max_hidden = get_test_case_limits()

    return render(request, 'manage/problem_list.html', {
        'title': f'Problems — {contest.Contest_Name}',
        'contest': contest,
        'problems': filtered_problems,
        'difficulty_filter': difficulty_filter,
        'search_query': search_query,
        'total_problems': len(all_problems),
        'total_test_cases': total_test_cases,
        'total_marks': total_marks,
        'max_public': max_public,
        'max_hidden': max_hidden,
    })


@coordinator_required
def problem_create(request, contest_id):
    """Add a new coding problem under a contest."""
    contest = get_object_or_404(Contest, pk=contest_id)
    if request.method == 'POST':
        form = ProblemManageForm(request.POST, contest=contest)
        if form.is_valid():
            problem = form.save(commit=False)
            problem.contest = contest
            problem.save()
            messages.success(request, f'Problem "{problem.title}" added to {contest.Contest_Name}.')
            return redirect('manage_contest_problems', contest_id=contest.pk)
    else:
        form = ProblemManageForm(
            contest=contest,
            initial={
                'order': get_next_problem_order(contest),
                'difficulty': 'medium',
                'time_limit_ms': 2000,
                'memory_limit_mb': 256,
            },
        )

    return render(request, 'manage/problem_form.html', {
        'title': f'Add Problem — {contest.Contest_Name}',
        'contest': contest,
        'form': form,
        'is_edit': False,
    })


@coordinator_required
def problem_edit(request, contest_id, problem_id):
    """Edit an existing coding problem inside a contest."""
    contest, problem = _get_contest_and_problem(contest_id, problem_id)
    if request.method == 'POST':
        form = ProblemManageForm(request.POST, instance=problem, contest=contest)
        if form.is_valid():
            updated = form.save()
            messages.success(request, f'Problem "{updated.title}" updated successfully.')
            return redirect('manage_contest_problems', contest_id=contest.pk)
    else:
        form = ProblemManageForm(instance=problem, contest=contest)

    return render(request, 'manage/problem_form.html', {
        'title': f'Edit {problem.title}',
        'contest': contest,
        'problem': problem,
        'form': form,
        'is_edit': True,
    })


@coordinator_required
def problem_delete(request, contest_id, problem_id):
    """Confirm and delete a coding problem from a contest."""
    contest, problem = _get_contest_and_problem(contest_id, problem_id)
    impact = get_problem_deletion_impact(problem)

    if request.method == 'POST':
        title = problem.title
        problem.delete()
        messages.success(request, f'Problem "{title}" was deleted from {contest.Contest_Name}.')
        return redirect('manage_contest_problems', contest_id=contest.pk)

    return render(request, 'manage/problem_confirm_delete.html', {
        'title': f'Delete {problem.title}',
        'contest': contest,
        'problem': problem,
        'test_case_count': impact['test_case_count'],
        'submission_count': impact['submission_count'],
    })