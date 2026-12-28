from django import forms
from django.contrib import admin
from django.core.exceptions import ValidationError
from django.db.models import F
from django.urls import reverse
from django.utils.html import format_html
from import_export.admin import ImportExportModelAdmin

from registration.models import Registration

from .models import (
    Contest,
    ContestCompletion,
    Event,
    LeaderboardEntry,
    Problem,
    ProblemStarterCode,
    Submission,
    TestCase,
    TestCaseResult,
    get_max_test_cases_per_problem,
    get_test_case_limits,
)
from .services import (
    annotate_problem_metrics,
    recalculate_contest_leaderboard,
    renumber_problem_test_cases,
    sync_contest_registrations,
    sync_event_registrations,
    sync_leaderboard_to_registrations,
)
from .testcase_storage import rebuild_problem_directory_staged


class TestCaseInlineFormSet(forms.BaseInlineFormSet):
    """Enforce configurable per-problem total, public (3), and hidden (7) test-case caps."""

    def clean(self):
        super().clean()
        max_total, max_public, max_hidden = get_test_case_limits()
        public_count = 0
        hidden_count = 0
        for form in self.forms:
            if not hasattr(form, 'cleaned_data') or not form.cleaned_data:
                continue
            if form.cleaned_data.get('DELETE', False):
                continue
            if form.cleaned_data.get('is_public'):
                public_count += 1
            else:
                hidden_count += 1
        total_count = public_count + hidden_count
        errors = []
        if total_count > max_total:
            errors.append(f"A problem can have at most {max_total} test cases.")
        if public_count > max_public:
            errors.append(f"A problem can have at most {max_public} public test cases.")
        if hidden_count > max_hidden:
            errors.append(f"A problem can have at most {max_hidden} hidden test cases.")
        if errors:
            raise ValidationError(errors)


class TestCaseInline(admin.TabularInline):
    model = TestCase
    formset = TestCaseInlineFormSet
    extra = 1
    verbose_name_plural = "Test cases (up to 3 Public + 7 Hidden = 10 total)"
    fields = ('order', 'is_public', 'marks', 'input_data', 'expected_output', 'explanation')

    def get_max_num(self, request, obj=None, **kwargs):
        return get_max_test_cases_per_problem()


class ProblemStarterCodeInline(admin.TabularInline):
    model = ProblemStarterCode
    extra = 0
    fields = ('language', 'starter_code')


class ProblemInline(admin.TabularInline):
    model = Problem
    extra = 0
    fields = ('order', 'title', 'difficulty', 'is_active', 'time_limit_ms', 'memory_limit_mb')
    show_change_link = True


class ContestRegistrationInline(admin.TabularInline):
    model = Registration
    fk_name = 'contest'
    fields = ('Name', 'Reg_No', 'Department', 'Email_id', 'Attendance', 'Certificate_No')
    readonly_fields = ('Name', 'Reg_No', 'Department', 'Email_id', 'Certificate_No')
    extra = 0
    show_change_link = True


class EventRegistrationInline(admin.TabularInline):
    model = Registration
    fk_name = 'event'
    fields = ('Name', 'Reg_No', 'Department', 'Email_id', 'Attendance', 'Certificate_No')
    readonly_fields = ('Name', 'Reg_No', 'Department', 'Email_id', 'Certificate_No')
    extra = 0
    show_change_link = True


class TestCaseResultInline(admin.TabularInline):
    model = TestCaseResult
    extra = 0
    fields = ('test_case', 'verdict', 'marks_awarded', 'execution_time_ms', 'memory_used_kb', 'error_output')
    raw_id_fields = ('test_case',)


@admin.action(description="Activate / open selected contests")
def activate_contests(modeladmin, request, queryset):
    updated = queryset.update(Contest_State=True)
    modeladmin.message_user(request, f"Activated {updated} contest(s).")


@admin.action(description="Close selected contests")
def close_contests(modeladmin, request, queryset):
    updated = queryset.update(Contest_State=False)
    modeladmin.message_user(request, f"Closed {updated} contest(s).")


@admin.action(description="Recalculate leaderboards for selected contests")
def recalculate_contest_leaderboards_action(modeladmin, request, queryset):
    total_entries = 0
    for contest in queryset:
        total_entries += recalculate_contest_leaderboard(contest)
    modeladmin.message_user(
        request,
        f"Recalculated leaderboards for {queryset.count()} contest(s) ({total_entries} entry/entries).",
    )


@admin.action(description="Mark selected submissions as Pending for re-judge")
def mark_submissions_for_rejudge(modeladmin, request, queryset):
    updated = queryset.update(status='PENDING', evaluated_at=None, score=0)
    modeladmin.message_user(request, f"Queued {updated} submission(s) for re-evaluation.")


@admin.action(description="Requeue stuck Pending/Evaluating submissions")
def requeue_stuck_submissions(modeladmin, request, queryset):
    stuck = queryset.filter(status__in=('PENDING', 'RUNNING'))
    updated = stuck.update(status='PENDING', worker_name='', attempt_count=F('attempt_count') + 1)
    modeladmin.message_user(request, f"Requeued {updated} pending/evaluating submission(s).")


@admin.action(description="Recalculate submission scores from test results")
def recalculate_submission_scores_action(modeladmin, request, queryset):
    contest_ids = set()
    for submission in queryset.select_related('problem'):
        submission.recalculate_score_from_results()
        contest_ids.add(submission.contest_id)
    for contest in Contest.objects.filter(pk__in=contest_ids):
        recalculate_contest_leaderboard(contest)
    modeladmin.message_user(request, f"Recalculated scores for {queryset.count()} submission(s).")


@admin.action(description="Disqualify selected submissions")
def disqualify_submissions(modeladmin, request, queryset):
    contest_ids = list(queryset.values_list('contest_id', flat=True).distinct())
    updated = queryset.update(status='DISQUALIFIED', score=0)
    for contest in Contest.objects.filter(pk__in=contest_ids):
        recalculate_contest_leaderboard(contest)
    modeladmin.message_user(request, f"Disqualified {updated} submission(s) and updated leaderboards.")


@admin.action(description="Recalculate leaderboards for selected entries' contests")
def recalculate_selected_entries_leaderboards(modeladmin, request, queryset):
    contest_ids = queryset.values_list('contest_id', flat=True).distinct()
    contests = Contest.objects.filter(pk__in=contest_ids)
    total = sum(recalculate_contest_leaderboard(c) for c in contests)
    modeladmin.message_user(request, f"Recalculated {contests.count()} contest leaderboard(s) ({total} entries).")


@admin.action(description="Sync solved counts & attendance to Registrations")
def sync_selected_entries_to_registrations(modeladmin, request, queryset):
    contest_ids = queryset.values_list('contest_id', flat=True).distinct()
    contests = Contest.objects.filter(pk__in=contest_ids)
    updated_regs = sum(sync_leaderboard_to_registrations(c) for c in contests)
    modeladmin.message_user(request, f"Synced {updated_regs} registration record(s) from contest leaderboards.")


@admin.action(description="Activate / open selected events")
def activate_events(modeladmin, request, queryset):
    updated = queryset.update(Event_State=True)
    modeladmin.message_user(request, f"Activated {updated} event(s).")


@admin.action(description="Close selected events")
def close_events(modeladmin, request, queryset):
    updated = queryset.update(Event_State=False)
    modeladmin.message_user(request, f"Closed {updated} event(s).")


class EventAdmin(ImportExportModelAdmin):
    list_display = ('Event_Name', 'event_mode', 'Event_Date', 'end_time', 'venue', 'Event_State', 'registration_count', 'participants_link', 'Event_Link')
    list_filter = ('event_mode', 'Event_State', 'Event_Date')
    search_fields = ('Event_Name', 'venue', 'Event_Description', 'additional_details')
    list_editable = ('Event_State',)
    actions = [activate_events, close_events]
    inlines = [EventRegistrationInline]
    fieldsets = (
        (None, {
            'fields': ('Event_Name', 'event_mode', 'Event_State', 'Event_Date', 'end_time', 'venue', 'Event_Link'),
        }),
        ('Cover Image & Event Poster', {
            'fields': ('Event_Poster', 'poster_image'),
        }),
        ('Descriptions & Additional Details', {
            'fields': ('Event_Description', 'Event_Rich_Description', 'additional_details'),
        }),
    )

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        field = super().formfield_for_dbfield(db_field, request, **kwargs)
        if db_field.name == 'event_mode':
            field.label = 'Event Mode (Offline / Online)'
        elif db_field.name == 'venue':
            field.help_text = 'Enter venue hall/room for Offline events (leave blank for Online events).'
        elif db_field.name == 'Event_Link':
            field.label = 'Google Form Registration Link'
        elif db_field.name == 'Event_Poster':
            field.label = 'Cover Image URL (Normal Banner)'
        elif db_field.name == 'poster_image':
            field.label = 'Event Poster (Upload from Device)'
        return field

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if change:
            sync_event_registrations(obj)

    def participants_link(self, obj):
        url = reverse('event_participants', args=[obj.pk])
        return format_html('<a href="{}" class="button">Manage ({})</a>', url, obj.registration_count)
    participants_link.short_description = "Participants"


class ContestAdmin(ImportExportModelAdmin):
    list_display = (
        'Contest_Name',
        'Contest_State',
        'is_internal',
        'allow_direct_entry',
        'status_label_display',
        'start_time',
        'end_time',
        'problem_count',
        'registration_count',
        'participants_link',
    )
    list_filter = ('Contest_State', 'is_internal', 'allow_direct_entry', 'Contest_Date', 'start_time')
    search_fields = ('Contest_Name', 'Contest_Description', 'rules')
    list_editable = ('Contest_State', 'is_internal', 'allow_direct_entry')
    actions = [activate_contests, close_contests, recalculate_contest_leaderboards_action]
    inlines = [ProblemInline, ContestRegistrationInline]
    fieldsets = (
        ('Contest Details & Ongoing Access', {
            'fields': (
                'Contest_Name', 'Contest_State', 'is_internal',
                'allow_direct_entry', 'Contest_Link', 'Contest_Poster',
            ),
        }),
        ('Schedule, Capacity & Coding Settings', {
            'fields': (
                'Contest_Date', 'start_time', 'end_time',
                'registration_deadline', 'max_participants',
                'allowed_languages', 'freeze_leaderboard_at',
            ),
        }),
        ('Overview & Rules', {
            'fields': ('Contest_Description', 'Contest_Rich_Description', 'rules'),
        }),
        ('Audit', {
            'fields': ('created_by', 'created_at', 'updated_at'),
            'classes': ('collapse',),
        }),
    )
    readonly_fields = ('created_at', 'updated_at')

    def save_model(self, request, obj, form, change):
        if not change and obj.created_by is None:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)
        if change:
            sync_contest_registrations(obj)

    def status_label_display(self, obj):
        return obj.status_label
    status_label_display.short_description = "Lifecycle"

    def participants_link(self, obj):
        url = reverse('contest_participants', args=[obj.pk])
        return format_html('<a href="{}" class="button">Manage ({})</a>', url, obj.registration_count)
    participants_link.short_description = "Participants"


class ProblemAdmin(ImportExportModelAdmin):
    list_display = (
        'order', 'title', 'contest', 'difficulty', 'is_active',
        'time_limit_ms', 'memory_limit_mb',
        'public_case_count', 'hidden_case_count', 'total_marks_display',
        'manage_test_cases_link',
    )
    list_filter = ('contest', 'difficulty', 'is_active')
    search_fields = ('title', 'description', 'contest__Contest_Name')
    prepopulated_fields = {'slug': ('title',)}
    list_select_related = ('contest',)
    autocomplete_fields = ('contest',)
    inlines = [TestCaseInline, ProblemStarterCodeInline]
    fieldsets = (
        ('Problem Metadata', {
            'fields': ('contest', 'order', 'title', 'slug', 'difficulty', 'is_active'),
        }),
        ('Problem Statement & Formats', {
            'fields': ('description', 'input_format', 'output_format', 'constraints', 'explanation'),
        }),
        ('Judge Execution Limits', {
            'fields': ('time_limit_ms', 'memory_limit_mb'),
        }),
    )

    def get_queryset(self, request):
        return annotate_problem_metrics(super().get_queryset(request))

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        renumber_problem_test_cases(form.instance)
        rebuild_problem_directory_staged(form.instance)

    def public_case_count(self, obj):
        return obj.pub_cases
    public_case_count.short_description = "Public Cases"

    def hidden_case_count(self, obj):
        return obj.hid_cases
    hidden_case_count.short_description = "Hidden Cases"

    def total_marks_display(self, obj):
        return obj.sum_marks
    total_marks_display.short_description = "Total Marks"

    def manage_test_cases_link(self, obj):
        url = reverse('manage_problem_test_cases', args=[obj.contest_id, obj.pk])
        return format_html('<a href="{}" class="button">Manage Test Cases</a>', url)
    manage_test_cases_link.short_description = "Test Cases"


class TestCaseAdmin(ImportExportModelAdmin):
    list_display = ('problem', 'order', 'is_public', 'marks', 'input_preview')
    list_filter = ('is_public', 'problem__contest')
    search_fields = ('problem__title', 'problem__contest__Contest_Name', 'input_data', 'expected_output')
    list_editable = ('is_public', 'marks')
    list_select_related = ('problem', 'problem__contest')
    autocomplete_fields = ('problem',)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        renumber_problem_test_cases(obj.problem)
        rebuild_problem_directory_staged(obj.problem)

    def delete_model(self, request, obj):
        problem = obj.problem
        super().delete_model(request, obj)
        renumber_problem_test_cases(problem)
        rebuild_problem_directory_staged(problem)

    def delete_queryset(self, request, queryset):
        problem_ids = list(queryset.values_list('problem_id', flat=True).distinct())
        super().delete_queryset(request, queryset)
        for problem in Problem.objects.filter(pk__in=problem_ids):
            renumber_problem_test_cases(problem)
            rebuild_problem_directory_staged(problem)

    def input_preview(self, obj):
        text = (obj.input_data or '').replace('\n', ' ')
        return text[:45] + '…' if len(text) > 45 else text
    input_preview.short_description = "Input Preview"


class ProblemStarterCodeAdmin(admin.ModelAdmin):
    list_display = ('problem', 'language')
    list_filter = ('language', 'problem__contest')
    search_fields = ('problem__title', 'problem__contest__Contest_Name')
    list_select_related = ('problem', 'problem__contest')
    autocomplete_fields = ('problem',)


class SubmissionAdmin(ImportExportModelAdmin):
    list_display = (
        'id', 'user', 'contest', 'problem', 'language',
        'status', 'score', 'max_score', 'execution_time_ms',
        'memory_used_kb', 'submitted_at',
    )
    list_filter = ('status', 'language', 'contest', 'submitted_at')
    search_fields = ('user__username', 'user__email', 'problem__title', 'contest__Contest_Name', 'job_id')
    list_select_related = ('user', 'contest', 'problem')
    autocomplete_fields = ('user', 'contest', 'problem')
    list_per_page = 50
    show_full_result_count = False
    readonly_fields = ('submitted_at', 'evaluated_at', 'job_id', 'worker_name', 'attempt_count')
    inlines = [TestCaseResultInline]
    actions = [
        mark_submissions_for_rejudge,
        requeue_stuck_submissions,
        recalculate_submission_scores_action,
        disqualify_submissions,
    ]


class TestCaseResultAdmin(admin.ModelAdmin):
    list_display = ('submission', 'test_case', 'verdict', 'marks_awarded', 'execution_time_ms', 'memory_used_kb')
    list_filter = ('verdict', 'test_case__is_public', 'submission__contest')
    search_fields = ('submission__user__username', 'submission__problem__title')
    list_select_related = ('submission', 'submission__user', 'test_case', 'test_case__problem')
    raw_id_fields = ('submission', 'test_case')
    list_per_page = 50
    show_full_result_count = False


class LeaderboardEntryAdmin(ImportExportModelAdmin):
    list_display = (
        'rank', 'contest', 'user', 'reg_no',
        'total_score', 'problems_solved', 'total_penalty_seconds',
        'submissions_count', 'updated_at',
    )
    list_filter = ('contest', 'contest__Contest_State')
    search_fields = ('user__username', 'user__email', 'reg_no', 'contest__Contest_Name')
    list_select_related = ('contest', 'user')
    autocomplete_fields = ('contest', 'user')
    list_per_page = 50
    actions = [recalculate_selected_entries_leaderboards, sync_selected_entries_to_registrations]


class ContestCompletionAdmin(admin.ModelAdmin):
    list_display = ('contest', 'user', 'completed_at')
    list_filter = ('contest',)
    search_fields = ('user__username', 'user__email', 'contest__Contest_Name')
    list_select_related = ('contest', 'user')
    autocomplete_fields = ('contest', 'user')
    readonly_fields = ('completed_at',)


admin.site.register(Event, EventAdmin)
admin.site.register(Contest, ContestAdmin)
admin.site.register(ContestCompletion, ContestCompletionAdmin)
admin.site.register(Problem, ProblemAdmin)
admin.site.register(TestCase, TestCaseAdmin)
admin.site.register(ProblemStarterCode, ProblemStarterCodeAdmin)
admin.site.register(Submission, SubmissionAdmin)
admin.site.register(TestCaseResult, TestCaseResultAdmin)
admin.site.register(LeaderboardEntry, LeaderboardEntryAdmin)
 