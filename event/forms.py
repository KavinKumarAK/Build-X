from datetime import datetime

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.text import slugify

from .languages import ALL_CODES, ACTIVE_CHOICES
from .models import Contest, Event, Problem, TestCase, get_test_case_limits


DATETIME_INPUT_FORMATS = ['%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M']

VALID_LANGUAGE_CODES = {code for code, _ in ACTIVE_CHOICES}


def _datetime_widget():
    return forms.DateTimeInput(
        attrs={'type': 'datetime-local', 'class': 'form-control'},
        format='%Y-%m-%dT%H:%M',
    )


class ContestManageForm(forms.ModelForm):
    """Form for admins and club coordinators to create or edit contests."""

    Contest_Date = forms.DateTimeField(
        required=False,
        label="Display / Listing Date",
        widget=_datetime_widget(),
        input_formats=DATETIME_INPUT_FORMATS,
        help_text="Defaults to Start Time if left blank.",
    )
    start_time = forms.DateTimeField(
        required=False,
        label="Start Time",
        widget=_datetime_widget(),
        input_formats=DATETIME_INPUT_FORMATS,
    )
    end_time = forms.DateTimeField(
        required=False,
        label="End Time",
        widget=_datetime_widget(),
        input_formats=DATETIME_INPUT_FORMATS,
    )
    registration_deadline = forms.DateTimeField(
        required=False,
        label="Registration Deadline",
        widget=_datetime_widget(),
        input_formats=DATETIME_INPUT_FORMATS,
    )
    freeze_leaderboard_at = forms.DateTimeField(
        required=False,
        label="Freeze Leaderboard At",
        widget=_datetime_widget(),
        input_formats=DATETIME_INPUT_FORMATS,
        help_text="Optional time after which public standings stop updating.",
    )
    allowed_languages = forms.CharField(
        required=False,
        initial='python,cpp,c,java',
        label="Allowed Languages",
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'python,cpp,c,java',
        }),
        help_text="Enter all for all 23 languages, or separate codes with commas. Ranked submissions beyond local Python require a trusted judge. Available codes are " + ALL_CODES.replace(",", ", ") + ".",
    )

    class Meta:
        model = Contest
        fields = [
            'Contest_Name',
            'Contest_State',
            'is_internal',
            'allow_direct_entry',
            'Contest_Date',
            'start_time',
            'end_time',
            'registration_deadline',
            'freeze_leaderboard_at',
            'max_participants',
            'allowed_languages',
            'Contest_Link',
            'Contest_Poster',
            'Contest_Description',
            'Contest_Rich_Description',
            'rules',
        ]
        labels = {
            'Contest_Name': 'Contest Name',
            'Contest_State': 'Active / Open for Registration',
            'is_internal': 'Built-in Club Coding Contest',
            'allow_direct_entry': 'Allow Direct Contest Entry',
            'max_participants': 'Max Participants',
            'allowed_languages': 'Allowed Languages',
            'Contest_Link': 'External Contest URL',
            'Contest_Poster': 'Poster Image URL',
            'Contest_Description': 'Short Description',
            'Contest_Rich_Description': 'Detailed Overview',
            'rules': 'Contest Rules & Scoring Instructions',
        }
        widgets = {
            'Contest_Name': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'e.g., April Coding Contest…',
            }),
            'Contest_State': forms.CheckboxInput(attrs={
                'class': 'form-check-input',
                'role': 'switch',
            }),
            'is_internal': forms.CheckboxInput(attrs={
                'class': 'form-check-input',
                'role': 'switch',
            }),
            'allow_direct_entry': forms.CheckboxInput(attrs={
                'class': 'form-check-input',
                'role': 'switch',
            }),
            'max_participants': forms.NumberInput(attrs={
                'class': 'form-control',
                'min': 1,
                'placeholder': 'Leave blank for unlimited…',
            }),
            'allowed_languages': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'python,cpp,c,java',
            }),
            'Contest_Link': forms.URLInput(attrs={
                'class': 'form-control',
                'placeholder': 'https://… (only needed for external contests)',
            }),
            'Contest_Poster': forms.URLInput(attrs={
                'class': 'form-control',
                'placeholder': 'https://…',
            }),
            'Contest_Description': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 3,
                'placeholder': 'Brief summary displayed on the Contests card…',
            }),
            'rules': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 4,
                'placeholder': 'Allowed languages, tie-breaker rules, and participation guidelines…',
            }),
        }

    def clean_allowed_languages(self):
        raw = self.cleaned_data.get('allowed_languages') or ''
        codes = [c.strip().lower() for c in raw.split(',') if c.strip()]
        if not codes:
            return 'python,cpp,c,java'
        if 'kotlin' in codes:
            codes = [c for c in codes if c != 'kotlin']
            if not codes:
                raise ValidationError('Kotlin is disabled. Choose a supported language.')
        if codes == ["all"]:
            return ALL_CODES
        invalid = [c for c in codes if c not in VALID_LANGUAGE_CODES]
        if invalid:
            allowed_str = ', '.join(sorted(VALID_LANGUAGE_CODES))
            raise ValidationError(f"Unsupported language code(s): {', '.join(invalid)}. Valid options: {allowed_str}.")
        # Preserve order without duplicates
        unique_codes = list(dict.fromkeys(codes))
        return ','.join(unique_codes)

    def clean(self):
        cleaned_data = super().clean()
        start_time = cleaned_data.get('start_time')
        contest_date = cleaned_data.get('Contest_Date')
        is_internal = cleaned_data.get('is_internal')
        contest_link = (cleaned_data.get('Contest_Link') or '').strip()

        if not contest_date:
            cleaned_data['Contest_Date'] = start_time or (
                self.instance.Contest_Date if self.instance and self.instance.pk else timezone.now()
            )

        if is_internal:
            cleaned_data['Contest_Link'] = ''
        elif not contest_link:
            self.add_error(
                'Contest_Link',
                ValidationError("Provide an external contest URL when Built-in Club Coding Contest is disabled.")
            )

        return cleaned_data


class EventManageForm(forms.ModelForm):
    """Form for admins and club coordinators to create or edit club events."""

    MAX_POSTER_SIZE_BYTES = 5 * 1024 * 1024

    Event_Date = forms.DateField(
        required=False,
        label="Event Date",
        widget=forms.DateInput(attrs={'type': 'date', 'class': 'form-control'}, format='%Y-%m-%d'),
        input_formats=['%Y-%m-%d', '%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M'],
        help_text="Defaults to today if left blank.",
    )
    event_mode = forms.ChoiceField(
        choices=Event.MODE_CHOICES,
        required=False,
        initial=Event.MODE_OFFLINE,
        label="Event Mode",
        widget=forms.Select(attrs={'class': 'form-select'}),
        help_text="Choose Offline (with venue) or Online (no venue required).",
    )
    start_time = forms.TimeField(
        required=False,
        label="Start Time",
        widget=forms.TimeInput(attrs={'type': 'time', 'class': 'form-control'}, format='%H:%M'),
        input_formats=['%H:%M', '%H:%M:%S'],
        help_text="Event start time.",
    )

    class Meta:
        model = Event
        fields = [
            'Event_Name',
            'event_mode',
            'Event_State',
            'Event_Date',
            'end_time',
            'venue',
            'Event_Link',
            'Event_Poster',
            'poster_image',
            'Event_Description',
            'Event_Rich_Description',
            'additional_details',
        ]
        labels = {
            'Event_Name': 'Event Name',
            'event_mode': 'Event Mode',
            'Event_State': 'Active / Open for Registration',
            'end_time': 'End Time',
            'venue': 'Venue',
            'Event_Link': 'Google Form Registration Link',
            'Event_Poster': 'Cover Image URL',
            'poster_image': 'Event Poster (Upload from Device)',
            'Event_Description': 'Short Details',
            'Event_Rich_Description': 'Full Overview (Details Popup)',
            'additional_details': 'Additional Details (Details Popup)',
        }
        widgets = {
            'Event_Name': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'e.g., Django & Cloud Workshop…',
            }),
            'Event_State': forms.CheckboxInput(attrs={
                'class': 'form-check-input',
                'role': 'switch',
            }),
            'end_time': forms.TimeInput(
                attrs={'type': 'time', 'class': 'form-control'},
                format='%H:%M',
            ),
            'venue': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'e.g., CSE Seminar Hall, Main Auditorium…',
            }),
            'Event_Link': forms.URLInput(attrs={
                'class': 'form-control',
                'placeholder': 'https://docs.google.com/forms/… or https://forms.gle/…',
            }),
            'Event_Poster': forms.URLInput(attrs={
                'class': 'form-control',
                'placeholder': 'https://images.unsplash.com/… (normal landscape banner)',
            }),
            'poster_image': forms.ClearableFileInput(attrs={
                'class': 'form-control',
                'accept': 'image/*',
            }),
            'Event_Description': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 3,
                'placeholder': 'Short summary shown on the Events card…',
            }),
            'additional_details': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 4,
                'placeholder': 'Speakers, prerequisites, topics covered, rules, or coordinator instructions…',
            }),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['Event_Link'].required = False
        if self.instance and self.instance.pk and self.instance.Event_Date:
            local_dt = (
                timezone.localtime(self.instance.Event_Date)
                if timezone.is_aware(self.instance.Event_Date)
                else self.instance.Event_Date
            )
            self.initial.setdefault('Event_Date', local_dt.date())
            self.initial.setdefault('start_time', local_dt.time().replace(second=0, microsecond=0))
        elif not self.is_bound:
            now_local = timezone.localtime(timezone.now())
            self.initial.setdefault('Event_Date', now_local.date())
            self.initial.setdefault('start_time', now_local.time().replace(second=0, microsecond=0))

    def clean_poster_image(self):
        poster = self.cleaned_data.get('poster_image')
        if poster and hasattr(poster, 'size') and poster.size > self.MAX_POSTER_SIZE_BYTES:
            raise ValidationError("Poster image file size must be 5 MB or smaller.")
        return poster

    def clean_Event_Link(self):
        link = (self.cleaned_data.get('Event_Link') or '').strip()
        if link and Event.is_meeting_link(link):
            raise ValidationError(
                "Please enter a Google Form registration link (e.g., forms.gle or docs.google.com/forms), "
                "not a meeting link like Google Meet."
            )
        return link

    def clean_event_mode(self):
        return self.cleaned_data.get('event_mode') or Event.MODE_OFFLINE

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get('event_mode') == Event.MODE_ONLINE:
            cleaned_data['venue'] = ''
        existing_dt = None
        if self.instance and self.instance.pk and self.instance.Event_Date:
            existing_dt = (
                timezone.localtime(self.instance.Event_Date)
                if timezone.is_aware(self.instance.Event_Date)
                else self.instance.Event_Date
            )

        now_local = timezone.localtime(timezone.now())
        chosen_date = cleaned_data.get('Event_Date') or (existing_dt.date() if existing_dt else now_local.date())
        chosen_start = cleaned_data.get('start_time')
        explicit_start = chosen_start is not None
        if not chosen_start:
            chosen_start = (
                existing_dt.time().replace(second=0, microsecond=0)
                if existing_dt
                else now_local.time().replace(second=0, microsecond=0)
            )

        end_time = cleaned_data.get('end_time')
        if explicit_start and end_time and end_time <= chosen_start:
            self.add_error('end_time', "End time must be after start time.")

        cleaned_data['Event_Date'] = timezone.make_aware(
            datetime.combine(chosen_date, chosen_start),
            timezone.get_current_timezone(),
        )
        return cleaned_data


class _ProblemLimitsValidationMixin:
    """Shared validation for problem ordering, execution time, and memory limits."""

    def clean_order(self):
        order = self.cleaned_data.get('order')
        if order is None or order < 1:
            raise ValidationError("Display order must be 1 or greater.")
        return order

    def clean_time_limit_ms(self):
        limit = self.cleaned_data.get('time_limit_ms')
        if limit is None or limit < 100:
            raise ValidationError("Time limit must be at least 100 ms.")
        return limit

    def clean_memory_limit_mb(self):
        limit = self.cleaned_data.get('memory_limit_mb')
        if limit is None or limit < 16:
            raise ValidationError("Memory limit must be at least 16 MB.")
        return limit


class ProblemManageForm(_ProblemLimitsValidationMixin, forms.ModelForm):
    """Form for admins and club coordinators to add or edit coding problems."""

    def __init__(self, *args, contest=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.contest = contest or (self.instance.contest if self.instance and self.instance.contest_id else None)

    class Meta:
        model = Problem
        fields = [
            'order',
            'title',
            'slug',
            'difficulty',
            'time_limit_ms',
            'memory_limit_mb',
            'description',
            'input_format',
            'output_format',
            'constraints',
            'explanation',
        ]
        labels = {
            'order': 'Display Order',
            'title': 'Problem Title',
            'slug': 'URL Slug (Optional)',
            'difficulty': 'Difficulty',
            'time_limit_ms': 'Time Limit (ms)',
            'memory_limit_mb': 'Memory Limit (MB)',
            'description': 'Problem Statement',
            'input_format': 'Input Format',
            'output_format': 'Output Format',
            'constraints': 'Constraints',
            'explanation': 'Sample Explanation / Notes',
        }
        widgets = {
            'order': forms.NumberInput(attrs={'class': 'form-control', 'min': 1}),
            'title': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'e.g., Maximum Subarray Sum…',
            }),
            'slug': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Leave blank to auto-generate from title…',
            }),
            'difficulty': forms.Select(attrs={'class': 'form-select'}),
            'time_limit_ms': forms.NumberInput(attrs={'class': 'form-control', 'min': 100, 'step': 100}),
            'memory_limit_mb': forms.NumberInput(attrs={'class': 'form-control', 'min': 16, 'step': 16}),
            'input_format': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 3,
                'placeholder': 'Describe line-by-line standard input format…',
            }),
            'output_format': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 3,
                'placeholder': 'Describe the expected standard output format…',
            }),
            'constraints': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 3,
                'placeholder': 'e.g., 1 <= N <= 10^5, -10^9 <= A[i] <= 10^9…',
            }),
            'explanation': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 3,
                'placeholder': 'Walk through sample input/output or key edge cases…',
            }),
        }

    def clean_slug(self):
        raw_slug = (self.cleaned_data.get('slug') or '').strip()
        if not raw_slug:
            return ''
        normalized = slugify(raw_slug)
        if not normalized:
            raise ValidationError("Slug must contain letters, numbers, or hyphens.")
        if self.contest:
            qs = Problem.objects.filter(contest=self.contest, slug=normalized)
            if self.instance and self.instance.pk:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise ValidationError("Another problem in this contest already uses this slug.")
        return normalized


class _ProblemBankChoiceField(forms.ModelChoiceField):
    """Readable option labels for reusable problems from other contests."""

    def label_from_instance(self, obj):
        pub_count = getattr(obj, 'pub_cases', obj.public_test_cases.count())
        hid_count = getattr(obj, 'hid_cases', obj.hidden_test_cases.count())
        marks = getattr(obj, 'sum_marks', obj.total_marks)
        contest_name = obj.contest.Contest_Name if obj.contest_id else 'Unassigned'
        return (
            f"{obj.title} ({obj.get_difficulty_display()}) — {contest_name} "
            f"[{pub_count}P/{hid_count}H, {marks} marks]"
        )


class ProblemImportForm(forms.Form):
    """Select an existing problem from the club repository to add into a contest."""

    source_problem = _ProblemBankChoiceField(
        queryset=Problem.objects.none(),
        label="Select Existing Problem",
        empty_label="Choose an existing problem to add…",
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    is_active = forms.BooleanField(
        required=False,
        initial=True,
        label="Enable immediately in this contest",
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input', 'role': 'switch'}),
    )

    def __init__(self, *args, contest=None, queryset=None, **kwargs):
        super().__init__(*args, **kwargs)
        if queryset is not None:
            self.fields['source_problem'].queryset = queryset
        elif contest is not None:
            self.fields['source_problem'].queryset = Problem.objects.exclude(contest=contest).select_related('contest')


class ProblemConfigureForm(_ProblemLimitsValidationMixin, forms.ModelForm):
    """Configure contest placement, visibility, limits, and language starter code for a problem."""

    is_active = forms.BooleanField(
        required=False,
        label="Active in Contest",
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input', 'role': 'switch'}),
        help_text="Uncheck to keep the problem saved but hidden from contest participants.",
    )

    class Meta:
        model = Problem
        fields = ['order', 'is_active', 'difficulty', 'time_limit_ms', 'memory_limit_mb']
        labels = {
            'order': 'Display Order',
            'difficulty': 'Difficulty',
            'time_limit_ms': 'Time Limit (ms)',
            'memory_limit_mb': 'Memory Limit (MB)',
        }
        widgets = {
            'order': forms.NumberInput(attrs={'class': 'form-control', 'min': 1}),
            'difficulty': forms.Select(attrs={'class': 'form-select'}),
            'time_limit_ms': forms.NumberInput(attrs={'class': 'form-control', 'min': 100, 'step': 100}),
            'memory_limit_mb': forms.NumberInput(attrs={'class': 'form-control', 'min': 16, 'step': 16}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        existing_starters = {}
        if self.instance and self.instance.pk:
            existing_starters = {
                sc.language: sc.starter_code
                for sc in self.instance.starter_codes.all()
            }
        for lang_code, lang_label in ACTIVE_CHOICES:
            field_key = f'starter_{lang_code}'
            self.fields[field_key] = forms.CharField(
                required=False,
                strip=False,
                initial=existing_starters.get(lang_code, ''),
                label=f"{lang_label} Starter Code",
                widget=forms.Textarea(attrs={
                    'class': 'form-control font-monospace',
                    'rows': 5,
                    'spellcheck': 'false',
                    'placeholder': f'Optional {lang_label} boilerplate shown in the coding editor…',
                }),
            )

    def get_starter_fields(self):
        """Yield (lang_code, lang_label, bound_field) tuples for clean template rendering."""
        for lang_code, lang_label in ACTIVE_CHOICES:
            yield lang_code, lang_label, self[f'starter_{lang_code}']

    def get_starter_code_map(self):
        """Return normalized starter code mapping keyed by language code."""
        return {
            lang_code: self.cleaned_data.get(f'starter_{lang_code}', '')
            for lang_code, _ in ACTIVE_CHOICES
        }


class TestCaseManageForm(forms.ModelForm):
    """Form for adding or editing a single public/hidden test case with individual marks."""

    is_public = forms.TypedChoiceField(
        label="Visibility",
        choices=[(True, 'Public'), (False, 'Hidden')],
        coerce=lambda val: str(val).strip().lower() in ('true', '1', 'public', 'yes'),
        empty_value=False,
        widget=forms.Select(attrs={'class': 'form-select'}),
        help_text="Public cases appear in Sample Input/Output and Run Code; Hidden cases run only during Run Test and Submit.",
    )
    marks = forms.IntegerField(
        label="Marks",
        min_value=0,
        initial=1,
        widget=forms.NumberInput(attrs={
            'class': 'form-control',
            'min': 0,
            'step': 1,
            'placeholder': 'e.g., 2…',
        }),
        help_text="Non-negative integer marks awarded for passing this case (0 allowed for sample/sanity checks).",
    )
    input_data = forms.CharField(
        label="Input",
        required=False,
        strip=False,
        widget=forms.Textarea(attrs={
            'class': 'form-control font-monospace',
            'rows': 4,
            'spellcheck': 'false',
            'placeholder': 'Enter test input (multiline allowed)…',
        }),
    )
    expected_output = forms.CharField(
        label="Expected Output",
        required=True,
        strip=False,
        widget=forms.Textarea(attrs={
            'class': 'form-control font-monospace',
            'rows': 4,
            'spellcheck': 'false',
            'placeholder': 'Enter exact expected output…',
        }),
    )

    def __init__(self, *args, problem=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.problem = problem or (self.instance.problem if self.instance and self.instance.problem_id else None)
        if self.instance and self.instance.pk:
            self.initial['is_public'] = bool(self.instance.is_public)
        elif 'is_public' not in self.initial:
            self.initial['is_public'] = False

    class Meta:
        model = TestCase
        fields = ['input_data', 'expected_output', 'marks', 'is_public']

    def clean_expected_output(self):
        val = self.cleaned_data.get('expected_output')
        if val is None or not str(val).strip():
            raise ValidationError("Expected output is required.")
        return val

    def clean(self):
        cleaned = super().clean()
        if not self.problem:
            return cleaned
        is_public = bool(cleaned.get('is_public'))
        max_total, max_public, max_hidden = get_test_case_limits()
        siblings = TestCase.objects.filter(problem=self.problem)
        if self.instance and self.instance.pk:
            siblings = siblings.exclude(pk=self.instance.pk)
        total_after = siblings.count() + 1
        public_after = siblings.filter(is_public=True).count() + (1 if is_public else 0)
        hidden_after = siblings.filter(is_public=False).count() + (0 if is_public else 1)

        if total_after > max_total:
            raise ValidationError(f"A problem can have at most {max_total} test cases total.")
        if public_after > max_public:
            raise ValidationError(f"A problem can have at most {max_public} public test cases.")
        if hidden_after > max_hidden:
            raise ValidationError(f"A problem can have at most {max_hidden} hidden test cases.")
        return cleaned


class _CSVUploadValidationMixin:
    """Shared CSV file extension and size check for coordinator upload forms."""

    MAX_CSV_SIZE_BYTES = 2 * 1024 * 1024

    def clean_csv_file(self):
        uploaded = self.cleaned_data.get('csv_file')
        if not uploaded:
            raise ValidationError("Choose a CSV file to upload.")
        if uploaded.size > self.MAX_CSV_SIZE_BYTES:
            raise ValidationError("CSV file must be 2 MB or smaller.")
        name = (uploaded.name or '').lower()
        if not name.endswith('.csv'):
            raise ValidationError("Upload a valid .csv file.")
        return uploaded


class TestCaseCSVUploadForm(_CSVUploadValidationMixin, forms.Form):
    """Bulk CSV uploader supporting batch public/hidden test cases with individual marks."""

    csv_file = forms.FileField(
        label="CSV File",
        widget=forms.ClearableFileInput(attrs={'class': 'form-control', 'accept': '.csv,text/csv'}),
        help_text="CSV columns: input, expected_output, marks, visibility (public or hidden).",
    )
    replace_existing = forms.BooleanField(
        required=False,
        initial=False,
        label="Replace existing test cases instead of appending",
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
    )


class EventParticipantCSVUploadForm(_CSVUploadValidationMixin, forms.Form):
    """Upload Google Form or spreadsheet CSV responses into an event's participant list."""

    csv_file = forms.FileField(
        label="Google Form / Participants CSV File",
        widget=forms.ClearableFileInput(attrs={'class': 'form-control', 'accept': '.csv,text/csv'}),
        help_text="Download responses as CSV from Google Forms or Google Sheets (Name, Reg No, Department, Email, Phone).",
    )
    mark_attended = forms.BooleanField(
        required=False,
        initial=False,
        label="Mark newly imported participants as Attended (ready for certificates)",
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
    )
