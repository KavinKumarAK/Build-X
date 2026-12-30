import csv
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import ValidationError
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.views.decorators.cache import never_cache

from event.forms import (
    ContestManageForm,
    EventManageForm,
    EventParticipantCSVUploadForm,
    ProblemConfigureForm,
    ProblemImportForm,
    ProblemManageForm,
    TestCaseCSVUploadForm,
    TestCaseManageForm,
)
from event.models import Contest, ContestCompletion, Event, Problem, TestCase, get_test_case_limits
from event.services import (
    VALID_DIFFICULTIES,
    annotate_contest_metrics,
    annotate_event_metrics,
    bulk_import_event_participants,
    bulk_import_problem_test_cases,
    create_problem_test_case,
    delete_problem_test_case,
    get_contest_problems,
    get_importable_problems_for_contest,
    get_next_problem_order,
    get_next_test_case_order,
    get_problem_deletion_impact,
    get_problem_sample_cases,
    import_problem_to_contest,
    set_registration_achievement_rank,
    sync_contest_registrations,
    sync_event_registrations,
    update_problem_starter_codes,
    update_problem_test_case,
)
from event.testcase_storage import rebuild_problem_directory_staged, sync_problem_directory_if_needed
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
            messages.error(request, "Admin or Club Coordinator permissions are required to manage events and contests.")
            return redirect('dashboard')
        return view_func(request, *args, **kwargs)
    return _wrapped


def _contest_registrations_queryset(contest):
    """Return registrations linked to contest either via FK or matching legacy Event_Name."""
    return Registration.objects.filter(
        Q(contest=contest) | Q(contest__isnull=True, event__isnull=True, Event_Name__iexact=contest.Contest_Name)
    ).order_by('-id')


def _event_registrations_queryset(event):
    """Return registrations linked to event either via FK or matching legacy Event_Name."""
    return Registration.objects.filter(
        Q(event=event) | Q(event__isnull=True, contest__isnull=True, Event_Name__iexact=event.Event_Name)
    ).order_by('-id')


def _filter_participants_queryset(base_qs, request):
    """Apply search and attendance filtering cleanly across contest and event participant lists."""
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
    return {
        'participants': participants,
        'search_query': search_query,
        'attendance_filter': attendance_filter,
        'total_registered': total_registered,
        'attended_count': attended_count,
        'pending_count': total_registered - attended_count,
    }


def _toggle_registration_attendance(reg, fk_attr, parent_obj):
    """Toggle Attendance, ensure FK link, and populate Certificate_No when attended."""
    reg.Attendance = not reg.Attendance
    if getattr(reg, f'{fk_attr}_id') is None:
        setattr(reg, fk_attr, parent_obj)
    if reg.Attendance and not reg.Certificate_No:
        reg.Certificate_No = generate_unique_cert_no(reg.Reg_No, reg.Event_Name)
    reg.save()
    return "Attended" if reg.Attendance else "Pending"


def _update_registration_achievement_from_post(request, reg, fk_attr, parent_obj):
    """Parse rank from POST ('', '1', '2', '3'), persist update, and flash status message."""
    raw = request.POST.get('achievement_rank', '').strip()
    if not raw:
        rank = None
    elif raw in ('1', '2', '3'):
        rank = int(raw)
    else:
        messages.error(request, "Invalid achievement rank selected. Choose 1st, 2nd, 3rd Place, or None.")
        return

    changed_fields = []
    if getattr(reg, f'{fk_attr}_id') is None:
        setattr(reg, fk_attr, parent_obj)
        changed_fields.append(fk_attr)
    changed_fields.extend(set_registration_achievement_rank(reg, rank))
    if changed_fields:
        reg.save(update_fields=list(dict.fromkeys(changed_fields)))

    if rank:
        messages.success(
            request,
            f"Assigned {Registration.ACHIEVEMENT_RANK_LABELS[rank]} Achievement certificate to {reg.Name} ({reg.Reg_No}).",
        )
    else:
        messages.info(request, f"Cleared Achievement winner rank for {reg.Name} ({reg.Reg_No}).")


def _get_contest_and_problem(contest_id, problem_id):
    """Fetch a contest and a problem strictly scoped to that contest."""
    contest = get_object_or_404(Contest, pk=contest_id)
    problem = get_object_or_404(Problem, pk=problem_id, contest=contest)
    return contest, problem


def home(request):
    return render(request, 'registration/home.html')


def events(request):
    events_qs = Event.objects.all().order_by('-Event_Date')
    registered_event_ids = set()
    registered_event_names = set()
    if request.user.is_authenticated:
        user_regs = Registration.objects.filter(models_q_filter(request.user))
        registered_event_ids = set(
            user_regs.exclude(event__isnull=True).values_list('event_id', flat=True)
        )
        registered_event_names = set(
            user_regs.filter(contest__isnull=True).values_list('Event_Name', flat=True)
        )

    return render(request, 'events.html', {
        'events': events_qs,
        'title': 'Events',
        'registered_event_ids': registered_event_ids,
        'registered_event_names': registered_event_names,
    })
@never_cache
def contests(request):
    """Display contests and participant-specific entry availability."""

    from django.db.models import BooleanField, Exists, OuterRef, Q, Value
    from django.utils import timezone

    from .arena import live

    now = timezone.now()

    contests_qs = Contest.objects.annotate(
        reg_count=Count('registrations', distinct=True)
    ).order_by('-Contest_Date')

    registered_contest_ids = set()
    registered_event_names = set()
    finished_contest_ids = set()

    if request.user.is_authenticated:

        user_regs = Registration.objects.filter(
            models_q_filter(request.user)
        )

        registered_event_names = set(
            user_regs.values_list(
                'Event_Name', flat=True
            )
        )

        matching_registrations = user_regs.filter(
            Q(contest_id=OuterRef('pk'))
            | Q(
                contest__isnull=True,
                Event_Name__iexact=OuterRef('Contest_Name')
            )
        )

        contests_qs = contests_qs.annotate(
            participant_registered=Exists(
                matching_registrations
            )
        )

        finished_contest_ids = set(
            ContestCompletion.objects.filter(
                user=request.user
            ).values_list(
                'contest_id', flat=True
            )
        )

    else:

        contests_qs = contests_qs.annotate(
            participant_registered=Value(
                False,
                output_field=BooleanField()
            )
        )

    contests_list = list(contests_qs)

    direct_entry_contest_ids = set()
    live_contest_ids = set()

    for contest in contests_list:

        contest.entry_live = live(contest, now)

        contest.participant_finished = (
            contest.pk in finished_contest_ids
        )

        if contest.participant_registered:
            registered_contest_ids.add(contest.pk)

        if not contest.Contest_State:
            contest.entry_status = 'Closed'

        elif contest.end_time and now >= contest.end_time:
            contest.entry_status = 'Ended'

        elif now < contest.effective_start:
            contest.entry_status = 'Upcoming'

        elif contest.entry_live:
            contest.entry_status = 'Ongoing'

        else:
            contest.entry_status = 'Active'

        if contest.entry_live:
            live_contest_ids.add(contest.pk)

        contest.direct_entry_available = bool(
            request.user.is_authenticated
            and contest.is_internal
            and contest.allow_direct_entry
            and contest.entry_live
            and contest.participant_registered
            and not contest.participant_finished
        )

        if contest.direct_entry_available:
            direct_entry_contest_ids.add(contest.pk)

    return render(request, 'contests.html', {
        'contests': contests_list,
        'title': 'Contests',
        'registered_contest_ids': registered_contest_ids,
        'registered_event_names': registered_event_names,
        'finished_contest_ids': finished_contest_ids,
        'direct_entry_contest_ids': direct_entry_contest_ids,
        'live_contest_ids': live_contest_ids,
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

    contest_problems = list(get_contest_problems(contest))
    importable_qs = get_importable_problems_for_contest(contest)
    import_form = ProblemImportForm(contest=contest, queryset=importable_qs)

    return render(request, 'manage/contest_form.html', {
        'title': f'Edit {contest.Contest_Name}',
        'form': form,
        'contest': contest,
        'is_edit': True,
        'contest_problems': contest_problems,
        'import_form': import_form,
        'importable_count': importable_qs.count(),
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
    ctx = _filter_participants_queryset(_contest_registrations_queryset(contest), request)
    ctx.update({
        'title': f'Participants — {contest.Contest_Name}',
        'contest': contest,
    })
    return render(request, 'manage/contest_participants.html', ctx)


@require_POST
@coordinator_required
def toggle_participant_attendance(request, pk, reg_id):
    """Toggle attendance for a participant registration and ensure a Certificate ID exists."""
    contest = get_object_or_404(Contest, pk=pk)
    reg = get_object_or_404(_contest_registrations_queryset(contest), pk=reg_id)
    status_word = _toggle_registration_attendance(reg, 'contest', contest)
    messages.success(request, f"Marked {reg.Name} ({reg.Reg_No}) as {status_word}.")
    return redirect('contest_participants', pk=contest.pk)


@require_POST
@coordinator_required
def set_contest_participant_achievement(request, pk, reg_id):
    """Assign or clear 1st/2nd/3rd Place winner Achievement rank for a contest participant."""
    contest = get_object_or_404(Contest, pk=pk)
    reg = get_object_or_404(_contest_registrations_queryset(contest), pk=reg_id)
    _update_registration_achievement_from_post(request, reg, 'contest', contest)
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
def manage_events(request):
    """Coordinator dashboard listing club events (distinct from coding contests)."""
    status_filter = request.GET.get('status', 'all').strip().lower()
    search_query = request.GET.get('q', '').strip()

    events_qs = annotate_event_metrics(Event.objects.all()).order_by('-Event_Date')
    if status_filter == 'active':
        events_qs = events_qs.filter(Event_State=True)
    elif status_filter == 'closed':
        events_qs = events_qs.filter(Event_State=False)
    else:
        status_filter = 'all'

    if search_query:
        events_qs = events_qs.filter(
            Q(Event_Name__icontains=search_query)
            | Q(Event_Description__icontains=search_query)
            | Q(venue__icontains=search_query)
            | Q(additional_details__icontains=search_query)
        )

    return render(request, 'manage/event_list.html', {
        'title': 'Manage Events',
        'events': events_qs,
        'status_filter': status_filter,
        'search_query': search_query,
        'total_count': Event.objects.count(),
        'active_count': Event.objects.filter(Event_State=True).count(),
        'total_registrations': Registration.objects.filter(event__isnull=False).count(),
    })


@coordinator_required
def event_create(request):
    """Create a new club event."""
    if request.method == 'POST':
        form = EventManageForm(request.POST, request.FILES)
        if form.is_valid():
            event_obj = form.save()
            messages.success(request, f'Event "{event_obj.Event_Name}" created successfully.')
            return redirect('manage_events')
    else:
        form = EventManageForm(initial={'Event_State': True})

    return render(request, 'manage/event_form.html', {
        'title': 'Create Event',
        'form': form,
        'is_edit': False,
    })


@coordinator_required
def event_edit(request, pk):
    """Edit an existing club event and keep linked registrations synced."""
    event_obj = get_object_or_404(Event, pk=pk)
    old_poster_name = event_obj.poster_image.name if event_obj.poster_image else ''
    old_storage = event_obj.poster_image.storage if event_obj.poster_image else None

    if request.method == 'POST':
        form = EventManageForm(request.POST, request.FILES, instance=event_obj)
        if form.is_valid():
            updated_event = form.save()
            new_poster_name = updated_event.poster_image.name if updated_event.poster_image else ''
            if old_poster_name and old_poster_name != new_poster_name and old_storage:
                if old_storage.exists(old_poster_name):
                    old_storage.delete(old_poster_name)
            sync_event_registrations(updated_event)
            messages.success(request, f'Event "{updated_event.Event_Name}" updated successfully.')
            return redirect('manage_events')
    else:
        form = EventManageForm(instance=event_obj)

    return render(request, 'manage/event_form.html', {
        'title': f'Edit {event_obj.Event_Name}',
        'form': form,
        'event_obj': event_obj,
        'is_edit': True,
    })


@coordinator_required
def event_delete(request, pk):
    """Confirm and delete a club event while preserving historical registration records."""
    event_obj = get_object_or_404(Event, pk=pk)
    linked_registrations_count = _event_registrations_queryset(event_obj).count()

    if request.method == 'POST':
        name = event_obj.Event_Name
        poster_name = event_obj.poster_image.name if event_obj.poster_image else ''
        poster_storage = event_obj.poster_image.storage if event_obj.poster_image else None
        event_obj.delete()
        if poster_name and poster_storage and poster_storage.exists(poster_name):
            poster_storage.delete(poster_name)
        messages.success(request, f'Event "{name}" has been deleted.')
        return redirect('manage_events')

    return render(request, 'manage/event_confirm_delete.html', {
        'title': f'Delete {event_obj.Event_Name}',
        'event_obj': event_obj,
        'linked_registrations_count': linked_registrations_count,
    })


@coordinator_required
def event_participants(request, pk):
    """Display, filter, and bulk-import participant registrations for a specific club event."""
    event_obj = get_object_or_404(Event, pk=pk)

    if request.method == 'POST':
        csv_form = EventParticipantCSVUploadForm(request.POST, request.FILES)
        if csv_form.is_valid():
            try:
                summary = bulk_import_event_participants(
                    event_obj,
                    csv_form.cleaned_data['csv_file'],
                    mark_attended=csv_form.cleaned_data.get('mark_attended', False),
                )
                parts = [f"Imported {summary['created']} participant(s)"]
                if summary['skipped_duplicates']:
                    parts.append(f"skipped {summary['skipped_duplicates']} duplicate(s)")
                messages.success(request, '; '.join(parts) + '.')
                if summary['skipped_invalid']:
                    rows_hint = ', '.join(summary['invalid_examples'])
                    messages.warning(
                        request,
                        f"Skipped {summary['skipped_invalid']} row(s) missing Name or Reg No (e.g., row {rows_hint}).",
                    )
                return redirect('event_participants', pk=event_obj.pk)
            except ValidationError as exc:
                for msg in exc.messages:
                    csv_form.add_error(None, msg)
    else:
        csv_form = EventParticipantCSVUploadForm()

    ctx = _filter_participants_queryset(_event_registrations_queryset(event_obj), request)
    ctx.update({
        'title': f'Participants — {event_obj.Event_Name}',
        'event_obj': event_obj,
        'csv_form': csv_form,
    })
    return render(request, 'manage/event_participants.html', ctx)


@coordinator_required
def download_event_participants_csv_sample(request, pk):
    """Provide a downloadable sample CSV matching Google Forms / Event Participants import."""
    event_obj = get_object_or_404(Event, pk=pk)
    safe_slug = ''.join(ch if ch.isalnum() else '_' for ch in event_obj.Event_Name.lower()).strip('_') or 'event'
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="{safe_slug}_sample_participants.csv"'
    writer = csv.writer(response)
    writer.writerow(['Name', 'Reg_No', 'Department', 'Email_id', 'Phone_No'])
    writer.writerow(['Guru Sivanesh MK', '25C022', 'Computer Science and Engineering', 'gurusivanesh@student.tce.edu', '9876543210'])
    return response


@require_POST
@coordinator_required
def toggle_event_participant_attendance(request, pk, reg_id):
    """Toggle attendance for an event participant registration and ensure Certificate ID."""
    event_obj = get_object_or_404(Event, pk=pk)
    reg = get_object_or_404(_event_registrations_queryset(event_obj), pk=reg_id)
    status_word = _toggle_registration_attendance(reg, 'event', event_obj)
    messages.success(request, f"Marked {reg.Name} ({reg.Reg_No}) as {status_word}.")
    return redirect('event_participants', pk=event_obj.pk)


@require_POST
@coordinator_required
def set_event_participant_achievement(request, pk, reg_id):
    """Assign or clear 1st/2nd/3rd Place winner Achievement rank for an event participant."""
    event_obj = get_object_or_404(Event, pk=pk)
    reg = get_object_or_404(_event_registrations_queryset(event_obj), pk=reg_id)
    _update_registration_achievement_from_post(request, reg, 'event', event_obj)
    return redirect('event_participants', pk=event_obj.pk)


@coordinator_required
def export_event_participants_csv(request, pk):
    """Export participant registrations for a single event to sanitized CSV."""
    event_obj = get_object_or_404(Event, pk=pk)
    participants = _event_registrations_queryset(event_obj)
    safe_slug = ''.join(ch if ch.isalnum() else '_' for ch in event_obj.Event_Name.lower()).strip('_') or 'event'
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
    importable_qs = get_importable_problems_for_contest(contest)
    import_form = ProblemImportForm(contest=contest, queryset=importable_qs)

    return render(request, 'manage/problem_list.html', {
        'title': f'Problems — {contest.Contest_Name}',
        'contest': contest,
        'problems': filtered_problems,
        'all_problems': all_problems,
        'difficulty_filter': difficulty_filter,
        'search_query': search_query,
        'total_problems': len(all_problems),
        'total_test_cases': total_test_cases,
        'total_marks': total_marks,
        'max_public': max_public,
        'max_hidden': max_hidden,
        'import_form': import_form,
        'importable_count': importable_qs.count(),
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


def _attach_validation_errors(form, exc):
    """Attach Django ValidationError messages cleanly to form non-field or matching field errors."""
    if hasattr(exc, 'error_dict'):
        for field, msgs in exc.message_dict.items():
            target = field if field in form.fields else None
            for msg in msgs:
                form.add_error(target, msg)
    else:
        for msg in exc.messages:
            form.add_error(None, msg)


def _build_test_cases_context(contest, problem, form, csv_form, editing_case=None):
    """Build shared template context for Manage Test Cases and Edit Test Case views."""
    sync_problem_directory_if_needed(problem)
    test_cases = list(problem.test_cases.order_by('order', 'id'))
    max_total, max_public, max_hidden = get_test_case_limits()
    public_count = sum(1 for tc in test_cases if tc.is_public)
    hidden_count = len(test_cases) - public_count
    total_marks = sum(int(tc.marks or 0) for tc in test_cases)
    public_samples = get_problem_sample_cases(problem)

    return {
        'title': (
            f'Edit Case #{editing_case.order} — {problem.title}'
            if editing_case
            else f'Test Cases — {problem.title}'
        ),
        'contest': contest,
        'problem': problem,
        'test_cases': test_cases,
        'form': form,
        'csv_form': csv_form,
        'editing_case': editing_case,
        'next_case_number': editing_case.order if editing_case else get_next_test_case_order(problem),
        'total_cases': len(test_cases),
        'public_count': public_count,
        'hidden_count': hidden_count,
        'total_marks': total_marks,
        'max_total': max_total,
        'max_public': max_public,
        'max_hidden': max_hidden,
        'can_add_more': len(test_cases) < max_total,
        'public_samples': public_samples,
        'storage_folder': problem.folder_name,
    }


@coordinator_required
def manage_problem_test_cases(request, contest_id, problem_id):
    """Manage numbered .in/.out test cases and init.yml for a single coding problem."""
    contest, problem = _get_contest_and_problem(contest_id, problem_id)
    form = TestCaseManageForm(problem=problem)
    csv_form = TestCaseCSVUploadForm()

    if request.method == 'POST':
        action = request.POST.get('action', 'add_case').strip()
        if action == 'import_csv':
            csv_form = TestCaseCSVUploadForm(request.POST, request.FILES)
            if csv_form.is_valid():
                try:
                    imported = bulk_import_problem_test_cases(
                        problem,
                        csv_form.cleaned_data['csv_file'],
                        replace_existing=csv_form.cleaned_data['replace_existing'],
                    )
                    messages.success(
                        request,
                        f'Imported {imported} test case(s), regenerated .in/.out files and init.yml '
                        f'(Total marks: {problem.total_marks}).',
                    )
                    return redirect('manage_problem_test_cases', contest_id=contest.pk, problem_id=problem.pk)
                except ValidationError as exc:
                    _attach_validation_errors(csv_form, exc)
                except OSError as exc:
                    csv_form.add_error(None, f"Could not write test case files to disk: {exc}")
        else:
            form = TestCaseManageForm(request.POST, problem=problem)
            if form.is_valid():
                try:
                    tc = create_problem_test_case(
                        problem,
                        input_data=form.cleaned_data['input_data'],
                        expected_output=form.cleaned_data['expected_output'],
                        marks=form.cleaned_data['marks'],
                        is_public=form.cleaned_data['is_public'],
                    )
                    messages.success(
                        request,
                        f'Saved Test Case #{tc.order} ({tc.order}.in / {tc.order}.out) and updated init.yml '
                        f'(Total marks: {problem.total_marks}).',
                    )
                    return redirect('manage_problem_test_cases', contest_id=contest.pk, problem_id=problem.pk)
                except ValidationError as exc:
                    _attach_validation_errors(form, exc)
                except OSError as exc:
                    form.add_error(None, f"Could not write test case files to disk: {exc}")

    context = _build_test_cases_context(contest, problem, form=form, csv_form=csv_form)
    return render(request, 'manage/problem_test_cases.html', context)


@coordinator_required
def test_case_edit(request, contest_id, problem_id, case_id):
    """Edit an individual test case and update only its .in, .out, and init.yml entry."""
    contest, problem = _get_contest_and_problem(contest_id, problem_id)
    test_case = get_object_or_404(TestCase, pk=case_id, problem=problem)
    csv_form = TestCaseCSVUploadForm()

    if request.method == 'POST':
        form = TestCaseManageForm(request.POST, instance=test_case, problem=problem)
        if form.is_valid():
            try:
                updated = update_problem_test_case(
                    problem,
                    test_case,
                    input_data=form.cleaned_data['input_data'],
                    expected_output=form.cleaned_data['expected_output'],
                    marks=form.cleaned_data['marks'],
                    is_public=form.cleaned_data['is_public'],
                )
                messages.success(
                    request,
                    f'Updated Test Case #{updated.order} ({updated.order}.in / {updated.order}.out) '
                    f'and init.yml (Total marks: {problem.total_marks}).',
                )
                return redirect('manage_problem_test_cases', contest_id=contest.pk, problem_id=problem.pk)
            except ValidationError as exc:
                _attach_validation_errors(form, exc)
            except OSError as exc:
                form.add_error(None, f"Could not update test case files on disk: {exc}")
    else:
        form = TestCaseManageForm(instance=test_case, problem=problem)

    context = _build_test_cases_context(contest, problem, form=form, csv_form=csv_form, editing_case=test_case)
    return render(request, 'manage/problem_test_cases.html', context)


@coordinator_required
def test_case_delete(request, contest_id, problem_id, case_id):
    """Confirm and delete a test case, then safely renumber remaining files and init.yml."""
    contest, problem = _get_contest_and_problem(contest_id, problem_id)
    test_case = get_object_or_404(TestCase, pk=case_id, problem=problem)

    if request.method == 'POST':
        try:
            deleted_num, remaining_count = delete_problem_test_case(problem, test_case)
            messages.success(
                request,
                f'Deleted Test Case #{deleted_num}. Renumbered {remaining_count} remaining case(s) '
                f'via staged replacement and updated init.yml (Total marks: {problem.total_marks}).',
            )
            return redirect('manage_problem_test_cases', contest_id=contest.pk, problem_id=problem.pk)
        except OSError as exc:
            messages.error(request, f"Failed to safely renumber test case files: {exc}")
            return redirect('manage_problem_test_cases', contest_id=contest.pk, problem_id=problem.pk)

    return render(request, 'manage/testcase_confirm_delete.html', {
        'title': f'Delete Test Case #{test_case.order} — {problem.title}',
        'contest': contest,
        'problem': problem,
        'test_case': test_case,
        'total_cases': problem.test_cases.count(),
    })


@coordinator_required
def download_testcase_csv_sample(request, contest_id, problem_id):
    """Download a starter CSV template matching the bulk test case importer columns."""
    _get_contest_and_problem(contest_id, problem_id)
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = 'attachment; filename="sample_test_cases.csv"'
    writer = csv.writer(response)
    writer.writerow(['input', 'expected_output', 'marks', 'visibility'])
    writer.writerow(['5 10', '15', '1', 'public'])
    writer.writerow(['0 0', '0', '2', 'hidden'])
    writer.writerow(['-5 12', '7', '2', 'hidden'])
    return response


@coordinator_required
def problem_preview(request, contest_id, problem_id):
    """Preview problem description with auto-generated Sample Input/Output from Public .in/.out files."""
    contest, problem = _get_contest_and_problem(contest_id, problem_id)
    public_samples = get_problem_sample_cases(problem)
    all_cases = list(problem.test_cases.order_by('order', 'id'))
    hidden_count = sum(1 for tc in all_cases if not tc.is_public)

    return render(request, 'manage/problem_preview.html', {
        'title': f'Preview — {problem.title}',
        'contest': contest,
        'problem': problem,
        'public_samples': public_samples,
        'hidden_count': hidden_count,
        'total_marks': sum(int(tc.marks or 0) for tc in all_cases),
    })


@require_POST
@coordinator_required
def problem_import(request, contest_id):
    """Select and clone an existing problem (with starter codes & test cases) into this contest."""
    contest = get_object_or_404(Contest, pk=contest_id)
    importable_qs = get_importable_problems_for_contest(contest)
    form = ProblemImportForm(request.POST, contest=contest, queryset=importable_qs)
    if form.is_valid():
        source_problem = form.cleaned_data['source_problem']
        is_active = form.cleaned_data.get('is_active', True)
        cloned = import_problem_to_contest(source_problem, contest, is_active=is_active)
        messages.success(
            request,
            f'Selected and added "{cloned.title}" to {contest.Contest_Name} '
            f'({cloned.test_cases.count()} test case(s), {cloned.total_marks} marks). '
            f'Review or adjust its contest options below.',
        )
        return redirect('problem_configure', contest_id=contest.pk, problem_id=cloned.pk)

    messages.error(request, "Please select a valid problem from the list to add to this contest.")
    return redirect('manage_contest_problems', contest_id=contest.pk)


@coordinator_required
def contest_problem_configure(request, contest_id):
    """Resolve a contest problem selection (?problem=<id>) and open its Configure Options page."""
    contest = get_object_or_404(Contest, pk=contest_id)
    selected_id = request.GET.get('problem')
    if selected_id and selected_id.isdigit():
        selected = Problem.objects.filter(pk=int(selected_id), contest=contest).first()
        if selected:
            return redirect('problem_configure', contest_id=contest.pk, problem_id=selected.pk)

    first_problem = contest.problems.order_by('order', 'id').first()
    if first_problem:
        return redirect('problem_configure', contest_id=contest.pk, problem_id=first_problem.pk)

    messages.info(request, f'"{contest.Contest_Name}" has no problems yet. Add or select an existing problem first.')
    return redirect('manage_contest_problems', contest_id=contest.pk)


@coordinator_required
def problem_configure(request, contest_id, problem_id):
    """Configure contest-specific options, visibility, judge limits, and starter code for a selected problem."""
    contest, problem = _get_contest_and_problem(contest_id, problem_id)
    contest_problems = list(get_contest_problems(contest))
    importable_qs = get_importable_problems_for_contest(contest)
    import_form = ProblemImportForm(contest=contest, queryset=importable_qs)

    if request.method == 'POST':
        form = ProblemConfigureForm(request.POST, instance=problem)
        if form.is_valid():
            updated = form.save()
            update_problem_starter_codes(updated, form.get_starter_code_map())
            rebuild_problem_directory_staged(updated)
            messages.success(
                request,
                f'Saved configuration options for "{updated.title}" in {contest.Contest_Name}.',
            )
            return redirect('problem_configure', contest_id=contest.pk, problem_id=updated.pk)
    else:
        form = ProblemConfigureForm(instance=problem)

    sync_problem_directory_if_needed(problem)
    all_cases = list(problem.test_cases.order_by('order', 'id'))
    public_count = sum(1 for tc in all_cases if tc.is_public)
    hidden_count = len(all_cases) - public_count
    total_marks = sum(int(tc.marks or 0) for tc in all_cases)
    max_total, max_public, max_hidden = get_test_case_limits()

    return render(request, 'manage/problem_configure.html', {
        'title': f'Configure {problem.title} — {contest.Contest_Name}',
        'contest': contest,
        'problem': problem,
        'contest_problems': contest_problems,
        'form': form,
        'starter_fields': list(form.get_starter_fields()),
        'import_form': import_form,
        'importable_count': importable_qs.count(),
        'total_cases': len(all_cases),
        'public_count': public_count,
        'hidden_count': hidden_count,
        'total_marks': total_marks,
        'max_total': max_total,
        'max_public': max_public,
        'max_hidden': max_hidden,
        'storage_folder': problem.folder_name,
        'allowed_languages_list': [c.strip() for c in (contest.allowed_languages or '').split(',') if c.strip()],
    })