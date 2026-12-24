from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.conf import settings
from django.utils import timezone
from event.models import Contest, Event
from .models import Registration


class EventRegistrationForm(forms.ModelForm):
    event = forms.ModelChoiceField(
        queryset=Event.objects.filter(Event_State=True).order_by('-Event_Date'),
        required=False,
        empty_label="Select an active event…",
        label="Event",
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    Event_Name = forms.CharField(
        max_length=150,
        required=False,
        label="Event Name (if not listed above)",
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'e.g., Web3 & Cloud Workshop…',
        }),
    )

    class Meta:
        model = Registration
        fields = [
            'event',
            'Name',
            'Reg_No',
            'Email_id',
            'Phone_No',
            'Department',
            'Event_Name',
        ]
        widgets = {
            'Name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Full Name…'}),
            'Reg_No': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g., 22C101…'}),
            'Email_id': forms.EmailInput(attrs={'class': 'form-control', 'placeholder': 'name@student.tce.edu…'}),
            'Phone_No': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '10-digit phone number…'}),
            'Department': forms.Select(attrs={'class': 'form-select'}),
        }

    def clean(self):
        cleaned_data = super().clean()
        event_obj = cleaned_data.get('event')
        event_name = (cleaned_data.get('Event_Name') or '').strip()

        if event_obj:
            cleaned_data['Event_Name'] = event_obj.Event_Name
        elif event_name:
            matched_event = Event.objects.filter(Event_Name__iexact=event_name).first()
            if matched_event:
                event_obj = matched_event
                cleaned_data['event'] = matched_event
                cleaned_data['Event_Name'] = matched_event.Event_Name
        else:
            raise ValidationError("Please select an event to register for.")

        if event_obj and not event_obj.Event_State:
            raise ValidationError(f"Registration for {event_obj.Event_Name} is currently closed.")

        return cleaned_data


class ContestRegistrationForm(forms.ModelForm):
    contest = forms.ModelChoiceField(
        queryset=Contest.objects.filter(Contest_State=True).order_by('-Contest_Date'),
        required=False,
        empty_label="Select an active contest…",
        label="Contest",
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    Event_Name = forms.CharField(
        max_length=150,
        required=False,
        label="Contest Name (if not listed above)",
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'e.g., Ctrl-Alt-Code…',
        }),
    )

    class Meta:
        model = Registration
        fields = [
            'contest',
            'Name',
            'Reg_No',
            'Email_id',
            'Phone_No',
            'Hacker_Rank_Username',
            'Department',
            'Event_Name',
        ]
        widgets = {
            'Name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Full Name…'}),
            'Reg_No': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g., 22C101…'}),
            'Email_id': forms.EmailInput(attrs={'class': 'form-control', 'placeholder': 'name@student.tce.edu…'}),
            'Phone_No': forms.TextInput(attrs={'class': 'form-control', 'placeholder': '10-digit phone number…'}),
            'Hacker_Rank_Username': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Optional for built-in contests…'}),
            'Department': forms.Select(attrs={'class': 'form-select'}),
        }

    def clean(self):
        cleaned_data = super().clean()
        contest = cleaned_data.get('contest')
        event_name = (cleaned_data.get('Event_Name') or '').strip()

        if contest:
            cleaned_data['Event_Name'] = contest.Contest_Name
        elif event_name:
            matched_contest = Contest.objects.filter(Contest_Name__iexact=event_name).first()
            if matched_contest:
                contest = matched_contest
                cleaned_data['contest'] = matched_contest
                cleaned_data['Event_Name'] = matched_contest.Contest_Name
        else:
            raise ValidationError("Please select a contest to register for.")

        if contest:
            now = timezone.now()
            if not contest.Contest_State:
                raise ValidationError(f"Registration for {contest.Contest_Name} is currently closed.")
            if contest.registration_deadline and now > contest.registration_deadline:
                raise ValidationError(f"The registration deadline for {contest.Contest_Name} has passed.")
            if contest.end_time and now > contest.end_time:
                raise ValidationError(f"{contest.Contest_Name} has already ended.")
            if contest.max_participants is not None and contest.registrations.count() >= contest.max_participants:
                raise ValidationError(f"{contest.Contest_Name} has reached its maximum participant capacity.")

        return cleaned_data


class eventRegistrationUpdateForm(forms.ModelForm):
    class Meta:
        model = Registration
        fields = ['Reg_No', 'Event_Name', 'Suggestions', 'Feedback']
        widgets = {
            'Reg_No': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g., 20C101'}),
            'Event_Name': forms.Select(attrs={'class': 'form-select'}),
            'Feedback': forms.Textarea(attrs={'class': 'form-control', 'rows': 4, 'placeholder': 'What did you think of the event?'}),
            'Suggestions': forms.Textarea(attrs={'class': 'form-control', 'rows': 3, 'placeholder': 'Key takeaways and suggestions for improvement'}),
        }


class contestRegistrationUpdateForm(forms.ModelForm):
    class Meta:
        model = Registration
        fields = ['Reg_No', 'Event_Name', 'problem_solved', 'Suggestions', 'Feedback']
        widgets = {
            'Reg_No': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g., 20C101'}),
            'Event_Name': forms.Select(attrs={'class': 'form-select'}),
            'problem_solved': forms.NumberInput(attrs={'class': 'form-control', 'min': 0, 'placeholder': 'Problems attempted / solved'}),
            'Feedback': forms.Textarea(attrs={'class': 'form-control', 'rows': 4, 'placeholder': 'Contest difficulty and problem feedback'}),
            'Suggestions': forms.Textarea(attrs={'class': 'form-control', 'rows': 3, 'placeholder': 'Key takeaways and suggestions for improvement'}),
        }


class SignUpForm(UserCreationForm):
    DEPT_CHOICES = (
        ('Computer Science and Engineering', 'Computer Science and Engineering'),
        ('Information Technology', 'Information Technology'),
        ('Computer Science and Business Systems', 'Computer Science and Business Systems'),
        ('Data Science', 'Data Science'),
        ('Electronics and Communication Engineering', 'Electronics and Communication Engineering'),
        ('Electrical and Electronics Engineering', 'Electrical and Electronics Engineering'),
        ('Mechanical Engineering', 'Mechanical Engineering'),
        ('Mechatronics', 'Mechatronics'),
        ('Civil Engineering', 'Civil Engineering'),
        ('Master of Computer Applications', 'Master of Computer Applications'),
    )

    BATCH_CHOICES = (
        ('2020-2024', '2020-2024'),
        ('2021-2025', '2021-2025'),
        ('2022-2026', '2022-2026'),
        ('2023-2027', '2023-2027'),
        ('2024-2028', '2024-2028'),
        ('2025-2029', '2025-2029'),
        ('2026-2030', '2026-2030'),
    )

    email = forms.EmailField(
        max_length=250,
        required=True,
        widget=forms.EmailInput(attrs={'class': 'form-control', 'placeholder': 'name@student.tce.edu'}),
        help_text='Use your official college email ID (@student.tce.edu or @tce.edu).'
    )
    first_name = forms.CharField(
        max_length=150,
        required=True,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'First Name'})
    )
    last_name = forms.CharField(
        max_length=150,
        required=True,
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Last Name'})
    )
    department = forms.ChoiceField(
        choices=DEPT_CHOICES,
        required=True,
        widget=forms.Select(attrs={'class': 'form-select'})
    )
    batch = forms.ChoiceField(
        choices=BATCH_CHOICES,
        required=True,
        widget=forms.Select(attrs={'class': 'form-select'})
    )

    class Meta:
        model = User
        fields = ('username', 'email', 'first_name', 'last_name')
        help_texts = {
            'username': 'Recommended format: Firstname_RollNumber (e.g., Subash_19C105)',
        }

    def clean_email(self):
        email = self.cleaned_data.get('email', '').strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise ValidationError("An account with this email address already exists.")

        allowed_domains = getattr(settings, 'COLLEGE_EMAIL_DOMAINS', ['student.tce.edu', 'tce.edu'])
        if allowed_domains:
            domain = email.split('@')[-1] if '@' in email else ''
            if domain not in allowed_domains:
                domains_formatted = ", ".join(f"@{d}" for d in allowed_domains)
                raise ValidationError(f"Please use a valid college email address ({domains_formatted}).")
        return email

    def clean_username(self):
        username = self.cleaned_data.get('username', '').strip()
        if User.objects.filter(username__iexact=username).exists():
            raise ValidationError("This username is already taken. Please choose another.")
        return username