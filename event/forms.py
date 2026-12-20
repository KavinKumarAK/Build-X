from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.text import slugify

from .models import Contest, Problem, ProblemStarterCode


DATETIME_INPUT_FORMATS = ['%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M']
VALID_LANGUAGE_CODES = {code for code, _ in ProblemStarterCode.LANGUAGE_CHOICES}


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
        help_text="Comma-separated language codes allowed for submissions (python, cpp, c, java).",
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
                'placeholder': 'https://www.hackerrank.com/…',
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

        if not is_internal and not contest_link:
            self.add_error(
                'Contest_Link',
                ValidationError("Provide an external contest URL when Built-in Club Coding Contest is disabled.")
            )

        return cleaned_data


class ProblemManageForm(forms.ModelForm):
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
