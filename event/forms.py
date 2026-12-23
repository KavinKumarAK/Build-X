from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.text import slugify

from .models import Contest, Problem, ProblemStarterCode, TestCase, get_test_case_limits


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


class TestCaseCSVUploadForm(forms.Form):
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

    def clean_csv_file(self):
        uploaded = self.cleaned_data.get('csv_file')
        if not uploaded:
            raise ValidationError("Choose a CSV file to upload.")
        if uploaded.size > 2 * 1024 * 1024:
            raise ValidationError("CSV file must be 2 MB or smaller.")
        name = (uploaded.name or '').lower()
        if not name.endswith('.csv'):
            raise ValidationError("Upload a valid .csv file.")
        return uploaded
