from urllib.parse import urlparse

from django.conf import settings
from django.core.exceptions import ValidationError
from .languages import CHOICES
from django.db import models
from django.utils import timezone
from django.utils.text import slugify
from ckeditor.fields import RichTextField


def get_test_case_limits():
    """Return (total, public, hidden) configurable test-case limits per problem."""
    return (
        getattr(settings, 'MAX_TEST_CASES_PER_PROBLEM', 10),
        getattr(settings, 'MAX_PUBLIC_TEST_CASES_PER_PROBLEM', 3),
        getattr(settings, 'MAX_HIDDEN_TEST_CASES_PER_PROBLEM', 7),
    )


def get_max_test_cases_per_problem():
    """Return configurable total test-case limit per problem (defaults to 10)."""
    return get_test_case_limits()[0]


class Event(models.Model):
    MEETING_URL_DOMAINS = ('meet.google.com', 'zoom.us', 'teams.microsoft.com', 'webex.com')
    MODE_OFFLINE = 'offline'
    MODE_ONLINE = 'online'
    MODE_CHOICES = (
        (MODE_OFFLINE, 'Offline'),
        (MODE_ONLINE, 'Online'),
    )

    Event_Poster = models.URLField(blank=True, null=True, help_text="Normal cover image URL shown at the top of the event card")
    poster_image = models.ImageField(
        upload_to='event_posters/',
        blank=True,
        null=True,
        help_text="Upload an official event poster image from your device",
    )
    Event_Name = models.CharField(max_length=100)
    event_mode = models.CharField(
        max_length=12,
        choices=MODE_CHOICES,
        default=MODE_OFFLINE,
        help_text="Choose Offline (with venue) or Online (no venue required)",
    )
    Event_Description = models.TextField(blank=True, null=True)
    Event_Rich_Description = RichTextField(blank=True, null=True)
    additional_details = models.TextField(
        blank=True,
        default='',
        help_text="Speakers, prerequisites, topics covered, rules, or coordinator instructions",
    )
    venue = models.CharField(
        max_length=200,
        blank=True,
        default='',
        help_text="Event venue or hall (only for Offline events)",
    )
    Event_Link = models.URLField(
        max_length=500,
        blank=True,
        default='',
        help_text="Google Form registration URL (leave blank to use built-in portal registration)",
    )
    Event_Date = models.DateTimeField(default=timezone.now)
    end_time = models.TimeField(blank=True, null=True, help_text="Optional end time for the event")
    Event_State = models.BooleanField(default=True, help_text="True if open/upcoming, False if closed")

    class Meta:
        ordering = ('-Event_Date',)

    def __str__(self):
        return self.Event_Name

    @staticmethod
    def is_meeting_link(url):
        """Return True when a URL points to a video-meeting service rather than a registration form."""
        raw = (url or '').strip()
        if not raw:
            return False
        host = urlparse(raw).netloc.lower().split(':')[0]
        return any(host == domain or host.endswith(f'.{domain}') for domain in Event.MEETING_URL_DOMAINS)

    def clean(self):
        super().clean()
        if self.event_mode == self.MODE_ONLINE:
            self.venue = ''
        if self.Event_Link and self.is_meeting_link(self.Event_Link):
            raise ValidationError({
                'Event_Link': (
                    "Enter a Google Form registration link (e.g., forms.gle or docs.google.com/forms), "
                    "not a meeting link such as Google Meet."
                )
            })

    @property
    def is_online(self):
        """Return True when the event runs online rather than at an offline venue."""
        return self.event_mode == self.MODE_ONLINE

    @property
    def cover_image_url(self):
        """Return the normal cover image URL shown at the top of the event card."""
        return (self.Event_Poster or '').strip()

    @property
    def poster_url(self):
        """Return the uploaded event poster URL for the dedicated Poster button/viewer."""
        if self.poster_image:
            return self.poster_image.url
        return ''

    @property
    def registration_gform_url(self):
        """Return valid Google Form registration URL (ignoring legacy meeting links)."""
        link = (self.Event_Link or '').strip()
        if not link or self.is_meeting_link(link):
            return ''
        return link

    @property
    def formatted_time_range(self):
        """Return human-readable start time or start-to-end time range in local timezone."""
        if not self.Event_Date or not hasattr(self.Event_Date, 'strftime'):
            return ''
        local_dt = timezone.localtime(self.Event_Date) if timezone.is_aware(self.Event_Date) else self.Event_Date
        start_str = local_dt.strftime('%I:%M %p').lstrip('0')
        if self.end_time:
            end_str = self.end_time.strftime('%I:%M %p').lstrip('0')
            return f"{start_str} – {end_str}"
        return start_str

    @property
    def registration_count(self):
        """Return number of linked registrations for this event."""
        return self.registrations.count()


class Contest(models.Model):
    Contest_Poster = models.URLField(blank=True, null=True, help_text="Image URL for contest poster")
    Contest_Name = models.CharField(max_length=100)
    Contest_Description = models.TextField(blank=True, null=True)
    Contest_Rich_Description = RichTextField(blank=True, null=True)
    Contest_Link = models.URLField(
        max_length=200,
        blank=True,
        default='',
        help_text="External contest URL (used only when Built-in Club Coding Contest is disabled)"
    )
    Contest_Date = models.DateTimeField(default=timezone.now)
    Contest_State = models.BooleanField(default=True, help_text="True if active/upcoming, False if closed")
    start_time = models.DateTimeField(null=True, blank=True, help_text="Contest start date and time")
    end_time = models.DateTimeField(null=True, blank=True, help_text="Contest end date and time")
    registration_deadline = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Last date and time for participant registration"
    )
    is_internal = models.BooleanField(
        default=True,
        help_text="Enabled for built-in club coding contests; disable for external links only"
    )
    allow_direct_entry = models.BooleanField(
        default=True,
        help_text="Show direct contest entry link on the Ongoing Contests page for registered participants"
    )
    allowed_languages = models.CharField(
        max_length=300,
        default='python,cpp,c,java',
        help_text="Comma-separated language codes allowed for submissions (e.g., python,cpp,c,java)"
    )
    freeze_leaderboard_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Optional timestamp when public leaderboard standings freeze"
    )
    rules = models.TextField(blank=True, null=True, help_text="Contest rules, scoring guidelines, and instructions")
    max_participants = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Optional participant limit (leave blank for unlimited)"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='created_contests'
    )
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('-Contest_Date',)

    def __str__(self):
        return self.Contest_Name

    def clean(self):
        """Validate contest timing and registration deadline consistency."""
        super().clean()
        if self.is_internal:
            self.Contest_Link = ''
        errors = {}
        if self.start_time and self.end_time and self.end_time <= self.start_time:
            errors['end_time'] = "End time must be after start time."
        if self.registration_deadline and self.end_time and self.registration_deadline > self.end_time:
            errors['registration_deadline'] = "Registration deadline cannot be after the contest ends."
        if errors:
            raise ValidationError(errors)

    @property
    def effective_start(self):
        """Return scheduled start_time when set, falling back to Contest_Date."""
        return self.start_time or self.Contest_Date

    @property
    def registration_count(self):
        """Return number of linked registrations for this contest."""
        return self.registrations.count()

    @property
    def problem_count(self):
        """Return number of coding problems configured for this contest."""
        return self.problems.count()

    @property
    def is_registration_open(self):
        """Return True if contest is active, before deadline, and under participant cap."""
        if not self.Contest_State:
            return False
        now = timezone.now()
        if self.registration_deadline and now > self.registration_deadline:
            return False
        if self.end_time and now > self.end_time:
            return False
        if self.max_participants is not None and self.registrations.count() >= self.max_participants:
            return False
        return True

    @property
    def status_label(self):
        """Human-readable contest lifecycle status."""
        if not self.Contest_State:
            return "Closed"
        now = timezone.now()
        if self.end_time and now > self.end_time:
            return "Ended"
        if self.start_time and self.end_time and self.start_time <= now <= self.end_time:
            return "Ongoing"
        if self.start_time and now < self.start_time:
            return "Upcoming"
        return "Active"

    @property
    def is_ongoing(self):
        """Return True when the contest is currently live."""
        return self.status_label == "Ongoing"


class Problem(models.Model):
    """Coding problem belonging to a contest (Requirement 2)."""

    DIFFICULTY_CHOICES = (
        ('easy', 'Easy'),
        ('medium', 'Medium'),
        ('hard', 'Hard'),
    )

    contest = models.ForeignKey(Contest, on_delete=models.CASCADE, related_name='problems')
    order = models.PositiveIntegerField(default=1, help_text="Display sequence inside the contest")
    title = models.CharField(max_length=150)
    slug = models.SlugField(max_length=170, blank=True, help_text="URL slug unique within the contest")
    storage_folder = models.CharField(
        max_length=200,
        blank=True,
        editable=False,
        help_text="Directory name under PROBLEMS_ROOT containing init.yml and testcase .in/.out files",
    )
    difficulty = models.CharField(max_length=20, choices=DIFFICULTY_CHOICES, default='medium')
    description = RichTextField(help_text="Full problem statement and sample walkthrough")
    input_format = models.TextField(blank=True, help_text="Description of input structure")
    output_format = models.TextField(blank=True, help_text="Description of expected output structure")
    constraints = models.TextField(blank=True, help_text="Input bounds and complexity constraints")
    explanation = models.TextField(blank=True, help_text="Sample test case explanation or editorial notes")
    time_limit_ms = models.PositiveIntegerField(default=2000, help_text="Time limit in milliseconds for judge evaluation")
    memory_limit_mb = models.PositiveIntegerField(default=256, help_text="Memory limit in MB for judge evaluation")
    is_active = models.BooleanField(
        default=True,
        help_text="Enabled problems are active for participants in this contest",
    )
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('contest', 'order', 'id')
        constraints = [
            models.UniqueConstraint(fields=['contest', 'slug'], name='uniq_problem_slug_per_contest'),
        ]

    def __str__(self):
        return f"{self.contest.Contest_Name} — {self.order}. {self.title}"

    @classmethod
    def build_unique_slug(cls, contest, title, exclude_pk=None):
        """Generate a contest-unique slug from problem title."""
        base_slug = slugify(title)[:150] or 'problem'
        candidate = base_slug
        suffix = 2
        qs = cls.objects.filter(contest=contest)
        if exclude_pk is not None:
            qs = qs.exclude(pk=exclude_pk)
        while qs.filter(slug=candidate).exists():
            candidate = f"{base_slug}-{suffix}"
            suffix += 1
        return candidate

    @classmethod
    def build_unique_storage_folder(cls, contest, slug, exclude_pk=None):
        """Generate a disk-unique folder name under PROBLEMS_ROOT, matching <slug> when available."""
        base_folder = (slugify(slug) or 'problem')[:170]
        candidate = base_folder
        qs = cls.objects.all()
        if exclude_pk is not None:
            qs = qs.exclude(pk=exclude_pk)
        if qs.filter(storage_folder=candidate).exists():
            contest_tag = f"contest-{contest.pk}" if contest and contest.pk else "c"
            candidate = f"{base_folder[:150]}-{contest_tag}"
            suffix = 2
            while qs.filter(storage_folder=candidate).exists():
                candidate = f"{base_folder[:145]}-{contest_tag}-{suffix}"
                suffix += 1
        return candidate

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = self.build_unique_slug(self.contest, self.title, exclude_pk=self.pk)
        if self.pk:
            prev_slug = Problem.objects.filter(pk=self.pk).values_list('slug', flat=True).first()
            if not self.storage_folder or (prev_slug and prev_slug != self.slug):
                self.storage_folder = self.build_unique_storage_folder(self.contest, self.slug, exclude_pk=self.pk)
        elif not self.storage_folder:
            self.storage_folder = self.build_unique_storage_folder(self.contest, self.slug, exclude_pk=self.pk)
        super().save(*args, **kwargs)

    @property
    def total_marks(self):
        """Total marks across all test cases attached to this problem."""
        return sum(self.test_cases.values_list('marks', flat=True))

    @property
    def public_test_cases(self):
        return self.test_cases.filter(is_public=True).order_by('order', 'id')

    @property
    def hidden_test_cases(self):
        return self.test_cases.filter(is_public=False).order_by('order', 'id')

    @property
    def folder_name(self):
        """Return effective directory name inside PROBLEMS_ROOT."""
        return self.storage_folder or self.slug or f"problem-{self.pk}"


class ProblemStarterCode(models.Model):
    """Optional language-specific starter boilerplate for a problem (Requirement 4)."""

    LANGUAGE_CHOICES = CHOICES

    problem = models.ForeignKey(Problem, on_delete=models.CASCADE, related_name='starter_codes')
    language = models.CharField(max_length=20, choices=LANGUAGE_CHOICES)
    starter_code = models.TextField(blank=True, help_text="Initial boilerplate code shown in the coding editor")

    class Meta:
        ordering = ('problem', 'language')
        constraints = [
            models.UniqueConstraint(fields=['problem', 'language'], name='uniq_starter_code_per_language'),
        ]

    def __str__(self):
        return f"{self.problem.title} ({self.get_language_display()})"


class TestCase(models.Model):
    """Public or hidden test case with individual mark allocation (Requirement 3)."""

    problem = models.ForeignKey(Problem, on_delete=models.CASCADE, related_name='test_cases')
    order = models.PositiveIntegerField(default=1)
    input_data = models.TextField(blank=True, help_text="Standard input passed to participant code")
    expected_output = models.TextField(help_text="Expected standard output")
    is_public = models.BooleanField(
        default=False,
        help_text="Checked = public sample visible to participants; unchecked = hidden grading test case"
    )
    marks = models.PositiveIntegerField(default=10, help_text="Marks awarded when this test case passes")
    explanation = models.TextField(blank=True, help_text="Optional explanation for public sample cases")

    class Meta:
        ordering = ('problem', 'order', 'id')

    def __str__(self):
        visibility = "Public" if self.is_public else "Hidden"
        return f"{self.problem.title} — Case #{self.order} ({visibility}, {self.marks} pts)"

    def clean(self):
        super().clean()
        if self.marks is None or self.marks < 0:
            raise ValidationError({'marks': "Marks must be 0 or a positive integer."})
        if self.expected_output is None or not str(self.expected_output).strip():
            raise ValidationError({'expected_output': "Expected output cannot be empty."})
        if not self.problem_id:
            return
        max_total, max_public, max_hidden = get_test_case_limits()
        siblings = TestCase.objects.filter(problem_id=self.problem_id).exclude(pk=self.pk)
        if siblings.count() >= max_total:
            raise ValidationError(f"A problem can have at most {max_total} test cases.")
        if self.is_public and siblings.filter(is_public=True).count() >= max_public:
            raise ValidationError(f"A problem can have at most {max_public} public test cases.")
        if not self.is_public and siblings.filter(is_public=False).count() >= max_hidden:
            raise ValidationError(f"A problem can have at most {max_hidden} hidden test cases.")


class Submission(models.Model):
    """Code submission and judge evaluation summary (Requirements 4, 5, 7)."""

    STATUS_CHOICES = (
        ('PENDING', 'Pending'),
        ('RUNNING', 'Evaluating'),
        ('ACCEPTED', 'Accepted'),
        ('WRONG_ANSWER', 'Wrong Answer'),
        ('COMPILATION_ERROR', 'Compilation Error'),
        ('RUNTIME_ERROR', 'Runtime Error'),
        ('TIME_LIMIT_EXCEEDED', 'Time Limit Exceeded'),
        ('MEMORY_LIMIT_EXCEEDED', 'Memory Limit Exceeded'),
        ('SYSTEM_ERROR', 'System Error'),
        ('DISQUALIFIED', 'Disqualified'),
    )

    contest = models.ForeignKey(Contest, on_delete=models.CASCADE, related_name='submissions')
    problem = models.ForeignKey(Problem, on_delete=models.CASCADE, related_name='submissions')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='contest_submissions')
    language = models.CharField(max_length=20, choices=ProblemStarterCode.LANGUAGE_CHOICES, default='python')
    source_code = models.TextField()
    status = models.CharField(max_length=30, choices=STATUS_CHOICES, default='PENDING', db_index=True)
    score = models.PositiveIntegerField(default=0)
    max_score = models.PositiveIntegerField(default=0)
    execution_time_ms = models.PositiveIntegerField(null=True, blank=True)
    memory_used_kb = models.PositiveIntegerField(null=True, blank=True)
    compiler_output = models.TextField(blank=True)
    job_id = models.CharField(max_length=100, blank=True, db_index=True, help_text="Judge worker job/token ID")
    worker_name = models.CharField(max_length=80, blank=True, help_text="Judge node that processed this submission")
    attempt_count = models.PositiveIntegerField(default=0)
    submitted_at = models.DateTimeField(default=timezone.now, db_index=True)
    evaluated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ('-submitted_at', '-id')
        indexes = [
            models.Index(fields=['contest', 'user', 'status']),
            models.Index(fields=['problem', 'status']),
            models.Index(fields=['status', 'submitted_at']),
        ]

    def __str__(self):
        return f"#{self.pk} {self.user} → {self.problem.title} [{self.status}]"

    def clean(self):
        super().clean()
        if self.problem_id and self.contest_id and self.problem.contest_id != self.contest_id:
            raise ValidationError({'problem': "Selected problem does not belong to the selected contest."})

    def recalculate_score_from_results(self):
        """Recompute total awarded score and max_score from linked TestCaseResult rows."""
        results = self.test_results.select_related('test_case').all()
        self.score = sum(r.marks_awarded for r in results)
        self.max_score = self.problem.total_marks if self.problem_id else 0
        self.save(update_fields=['score', 'max_score'])
        return self.score


class SubmissionJob(models.Model):
    """Persistent background evaluation job for a submission."""

    STATE_CHOICES = (
        ('QUEUED', 'Queued'),
        ('RUNNING', 'Running'),
        ('COMPLETED', 'Completed'),
        ('FAILED', 'Failed'),
        ('CANCELLED', 'Cancelled'),
    )

    ENGINE_CHOICES = (
        ('local', 'Local Python'),
        ('judge0', 'Judge0'),
    )

    submission = models.OneToOneField(
        Submission,
        on_delete=models.CASCADE,
        related_name='evaluation_job'
    )

    engine = models.CharField(
        max_length=20,
        choices=ENGINE_CHOICES
    )

    state = models.CharField(
        max_length=20,
        choices=STATE_CHOICES,
        default='QUEUED'
    )

    queued_at = models.DateTimeField(
        default=timezone.now
    )

    claimed_at = models.DateTimeField(
        null=True,
        blank=True
    )

    lease_expires_at = models.DateTimeField(
        null=True,
        blank=True
    )

    claim_token = models.CharField(
        max_length=64,
        blank=True,
        default=''
    )

    retry_count = models.PositiveIntegerField(
        default=0
    )

    next_attempt_at = models.DateTimeField(
        default=timezone.now
    )

    problem_revision = models.DateTimeField()

    case_fingerprint = models.CharField(
        max_length=64
    )

    last_error = models.TextField(
        blank=True,
        default=''
    )

    completed_at = models.DateTimeField(
        null=True,
        blank=True
    )

    class Meta:
        ordering = ('queued_at', 'id')

        indexes = [
            models.Index(
                fields=[
                    'state',
                    'next_attempt_at',
                    'queued_at'
                ],
                name='job_queue_ready_idx'
            ),
            models.Index(
                fields=[
                    'state',
                    'lease_expires_at'
                ],
                name='job_lease_expiry_idx'
            ),
        ]

    def __str__(self):
        return (
            f"Job #{self.pk} - "
            f"Submission #{self.submission_id} "
            f"[{self.state}]"
        )

    class Meta:
        ordering = ('queued_at', 'id')

        indexes = [
            models.Index(
                fields=[
                    'state',
                    'next_attempt_at',
                    'queued_at'
                ],
                name='job_queue_ready_idx'
            ),

            models.Index(
                fields=[
                    'state',
                    'lease_expires_at'
                ],
                name='job_lease_expiry_idx'
            ),
        ]

    def __str__(self):
        return (
            f"Job #{self.pk} - "
            f"Submission #{self.submission_id} "
            f"[{self.state}]"
        )
class TestCaseResult(models.Model):
    """Per-test-case verdict recorded by the Judge Server (Requirement 5)."""

    submission = models.ForeignKey(Submission, on_delete=models.CASCADE, related_name='test_results')
    test_case = models.ForeignKey(TestCase, on_delete=models.CASCADE, related_name='evaluation_results')
    verdict = models.CharField(max_length=30, choices=Submission.STATUS_CHOICES, default='PENDING')
    marks_awarded = models.PositiveIntegerField(default=0)
    execution_time_ms = models.PositiveIntegerField(null=True, blank=True)
    memory_used_kb = models.PositiveIntegerField(null=True, blank=True)
    actual_output = models.TextField(blank=True)
    error_output = models.TextField(blank=True)

    class Meta:
        ordering = ('test_case__order', 'id')
        constraints = [
            models.UniqueConstraint(fields=['submission', 'test_case'], name='uniq_result_per_submission_testcase'),
        ]

    def __str__(self):
        return f"Submission #{self.submission_id} / Case #{self.test_case.order}: {self.verdict}"


class LeaderboardEntry(models.Model):
    """Aggregated contest standing per participant (Requirement 6)."""

    contest = models.ForeignKey(Contest, on_delete=models.CASCADE, related_name='leaderboard_entries')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='leaderboard_entries')
    reg_no = models.CharField(max_length=20, blank=True, db_index=True)
    total_score = models.PositiveIntegerField(default=0, db_index=True)
    problems_solved = models.PositiveIntegerField(default=0)
    total_penalty_seconds = models.PositiveIntegerField(default=0)
    submissions_count = models.PositiveIntegerField(default=0)
    rank = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    last_submission_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('contest', '-total_score', 'total_penalty_seconds', 'last_submission_at', 'id')
        verbose_name_plural = "Leaderboard entries"
        constraints = [
            models.UniqueConstraint(fields=['contest', 'user'], name='uniq_leaderboard_entry_per_contest_user'),
        ]
        indexes = [
            models.Index(fields=['contest', '-total_score', 'total_penalty_seconds']),
        ]

    def __str__(self):
        rank_str = f"#{self.rank}" if self.rank else "Unranked"
        return f"{self.contest.Contest_Name} | {rank_str} {self.user} ({self.total_score} pts)"


class ContestCompletion(models.Model):
    """Records when an individual participant submits and ends an internal contest."""

    contest = models.ForeignKey(Contest, on_delete=models.CASCADE, related_name='completions')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='contest_completions')
    completed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ('-completed_at',)
        constraints = [
            models.UniqueConstraint(fields=['contest', 'user'], name='uniq_contest_completion_per_user'),
        ]

    def __str__(self):
        return f"{self.contest.Contest_Name} | {self.user} completed at {self.completed_at:%Y-%m-%d %H:%M}"