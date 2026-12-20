"""
Views for Registration, Events, Contests, Feedback, and Certificates.
Modernized with pypdf, robust PDF generation, and security checks.
"""

import os
import io
import csv
from datetime import datetime
from io import BytesIO

from django.shortcuts import render, redirect, get_object_or_404
from django.http import HttpResponse, HttpResponseRedirect, Http404
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.models import User, Group
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.messages.views import SuccessMessageMixin
from django.views.generic import CreateView
from django.conf import settings
from django.utils import timezone
from django.template.defaultfilters import date as date_filter

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from pypdf import PdfReader, PdfWriter

from event.models import Contest, Event
from .models import Registration, Certification
from .forms import SignUpForm, ContestRegistrationForm, eventRegistrationUpdateForm, contestRegistrationUpdateForm


def home(request):
    """Homepage view."""
    return render(request, 'registration/home.html')


def sign_up(request):
    """Student registration view with department & batch grouping."""
    if request.user.is_authenticated:
        return redirect('dashboard')

    if request.method == 'POST':
        form = SignUpForm(request.POST)
        if form.is_valid():
            user = form.save()
            department = form.cleaned_data.get('department', '').strip()
            batch = form.cleaned_data.get('batch', '').strip()
            if department and batch:
                group_name = f"{department} ({batch})"
                new_group, _ = Group.objects.get_or_create(name=group_name)
                new_group.user_set.add(user)

            # Auto-login newly registered user
            login(request, user, backend='tce_codersclub.backends.CaseInsensitiveModelBackend')
            messages.success(request, f'Welcome {user.first_name or user.username}! Your account has been created successfully.')
            return redirect('dashboard')
    else:
        form = SignUpForm()

    return render(request, 'sign_up.html', {'form': form, 'title': 'Student Sign Up'})


def user_sign_out(request):
    """Safe logout view supporting both GET and POST requests."""
    logout(request)
    messages.info(request, 'You have been signed out successfully.')
    return redirect('home')


@login_required
def student_dashboard(request):
    """Personalized student dashboard."""
    username = request.user.username
    user_email = request.user.email.lower()

    # Match registrations by user FK, or email, or Reg_No in username
    user_registrations = Registration.objects.filter(
        models_q_filter(request.user)
    ).order_by('-id')

    # Contests and Events
    upcoming_contests = Contest.objects.filter(Contest_State=True).order_by('Contest_Date')
    upcoming_events = Event.objects.filter(Event_State=True).order_by('Event_Date')

    # Registered event names and contest IDs for quick status badge
    registered_event_names = set(user_registrations.values_list('Event_Name', flat=True))
    registered_contest_ids = set(
        user_registrations.exclude(contest__isnull=True).values_list('contest_id', flat=True)
    )

    # Eligible certificates (Attendance is True)
    eligible_certs = user_registrations.filter(Attendance=True)

    # Need feedback (Attendance True, but feedback is blank)
    pending_feedback = eligible_certs.filter(Feedback__isnull=True) | eligible_certs.filter(Feedback__exact='')

    context = {
        'title': 'Student Dashboard',
        'registrations': user_registrations,
        'upcoming_contests': upcoming_contests,
        'upcoming_events': upcoming_events,
        'registered_event_names': registered_event_names,
        'registered_contest_ids': registered_contest_ids,
        'eligible_certs': eligible_certs,
        'pending_feedback': pending_feedback,
    }
    if request.user.is_staff:
        context.update({
            'managed_contests_count': Contest.objects.count(),
            'active_contests_count': Contest.objects.filter(Contest_State=True).count(),
            'total_contest_registrations': Registration.objects.filter(contest__isnull=False).count(),
        })
    return render(request, 'registration/dashboard.html', context)


def models_q_filter(user):
    from django.db.models import Q
    reg_no = extract_reg_no(user.username)
    q = Q(Email_id__iexact=user.email)
    if reg_no:
        q |= Q(Reg_No__iexact=reg_no)
    return q


def extract_reg_no(username):
    """Helper to extract registration number from username format like Subash_19C105."""
    parts = username.split('_')
    if len(parts) >= 2:
        return parts[-1].strip().upper()
    return username.strip().upper()


class EventRegistration(CreateView):
    model = Registration
    template_name = 'registration/Registration.html'
    fields = ['Name', 'Reg_No', 'Email_id', 'Phone_No', 'Department', 'Event_Name']
    success_url = '/dashboard/'

    def get_initial(self):
        initial = super().get_initial()
        if self.request.user.is_authenticated:
            u = self.request.user
            initial['Name'] = f"{u.first_name} {u.last_name}".strip() or u.username
            initial['Email_id'] = u.email
            initial['Reg_No'] = extract_reg_no(u.username)
        return initial

    def form_valid(self, form):
        reg_no = form.cleaned_data.get('Reg_No', '').strip().upper()
        event_name = form.cleaned_data.get('Event_Name')
        # Check duplicate
        if Registration.objects.filter(Reg_No__iexact=reg_no, Event_Name=event_name).exists():
            messages.warning(self.request, f'You are already registered for {event_name}!')
            return redirect('dashboard' if self.request.user.is_authenticated else 'home')

        # Auto-assign unique Certificate_No placeholder
        form.instance.Reg_No = reg_no
        form.instance.Certificate_No = generate_unique_cert_no(reg_no, event_name)
        messages.success(self.request, f'Thank you for registering for {event_name}!')
        return super().form_valid(form)


class ContestRegistration(CreateView):
    model = Registration
    form_class = ContestRegistrationForm
    template_name = 'registration/Registration.html'
    success_url = '/dashboard/'

    def get_initial(self):
        initial = super().get_initial()
        if self.request.user.is_authenticated:
            u = self.request.user
            initial['Name'] = f"{u.first_name} {u.last_name}".strip() or u.username
            initial['Email_id'] = u.email
            initial['Reg_No'] = extract_reg_no(u.username)
        contest_id = self.request.GET.get('contest')
        if contest_id and contest_id.isdigit():
            contest = Contest.objects.filter(pk=int(contest_id), Contest_State=True).first()
            if contest:
                initial['contest'] = contest
                initial['Event_Name'] = contest.Contest_Name
        return initial

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        contest_id = self.request.GET.get('contest')
        if contest_id and contest_id.isdigit():
            context['selected_contest'] = Contest.objects.filter(pk=int(contest_id)).first()
        return context

    def form_valid(self, form):
        from django.db.models import Q

        reg_no = (form.cleaned_data.get('Reg_No') or '').strip().upper()
        contest = form.cleaned_data.get('contest')
        event_name = (form.cleaned_data.get('Event_Name') or '').strip()

        dup_filter = Q(Event_Name__iexact=event_name)
        if contest:
            dup_filter |= Q(contest=contest)

        if Registration.objects.filter(Reg_No__iexact=reg_no).filter(dup_filter).exists():
            messages.warning(self.request, f'You are already registered for {event_name}!')
            return redirect('dashboard' if self.request.user.is_authenticated else 'home')

        form.instance.Reg_No = reg_no
        form.instance.contest = contest
        form.instance.Event_Name = event_name
        if contest:
            form.instance.contest_link = contest.Contest_Link or ''
        form.instance.Certificate_No = generate_unique_cert_no(reg_no, event_name)
        messages.success(self.request, f'Thank you for registering for {event_name}! Good luck on the contest.')
        return super().form_valid(form)


def generate_unique_cert_no(reg_no, event_name):
    import hashlib
    seed = f"{reg_no}:{event_name}:{datetime.now().year}"
    h = hashlib.sha256(seed.encode('utf-8')).hexdigest()[:6].upper()
    return f"TCE-CC-{datetime.now().year}-{h}"


def event_feedback(request):
    form = eventRegistrationUpdateForm()
    if request.method == 'POST':
        data = request.POST
        reg_no = data.get('Reg_No', '').strip().upper()
        event_name = data.get('Event_Name')
        reg_obj = Registration.objects.filter(Reg_No__iexact=reg_no, Event_Name=event_name).first()
        if reg_obj:
            reg_obj.Feedback = data.get('Feedback', '')
            reg_obj.Suggestions = data.get('Suggestions', '')
            reg_obj.save()
            messages.success(request, 'Thanks for your feedback! Once certificates are approved, you can download yours from the dashboard.')
            return redirect('dashboard' if request.user.is_authenticated else 'home')
        else:
            messages.warning(request, 'No active registration found with these details. Kindly register first!')
    return render(request, 'registration/feedback.html', {'form': form, 'title': 'Event Feedback'})


def contest_feedback(request):
    form = contestRegistrationUpdateForm()
    if request.method == 'POST':
        data = request.POST
        reg_no = data.get('Reg_No', '').strip().upper()
        event_name = data.get('Event_Name')
        reg_obj = Registration.objects.filter(Reg_No__iexact=reg_no, Event_Name=event_name).first()
        if reg_obj:
            reg_obj.Feedback = data.get('Feedback', '')
            reg_obj.Suggestions = data.get('Suggestions', '')
            problem_solved = data.get('problem_solved')
            if problem_solved:
                try:
                    reg_obj.problem_solved = int(problem_solved)
                except ValueError:
                    pass
            reg_obj.save()
            messages.success(request, 'Thanks for your feedback! Once verified, your certificate will be accessible in the dashboard.')
            return redirect('dashboard' if request.user.is_authenticated else 'home')
        else:
            messages.warning(request, 'No active registration found with these details. Kindly register first!')
    return render(request, 'registration/feedback.html', {'form': form, 'title': 'Contest Feedback'})


# --- CERTIFICATE GENERATION & VERIFICATION ---

def get_template_path(event_name):
    """Map event or contest name to preserved official PDF templates."""
    name_lower = (event_name or '').lower()
    base_media = os.path.join(settings.BASE_DIR, 'registration', 'static', 'media')

    if 'february' in name_lower:
        candidate = os.path.join(base_media, 'feb.pdf')
    elif 'march' in name_lower:
        candidate = os.path.join(base_media, 'march.pdf')
    elif 'april' in name_lower:
        candidate = os.path.join(base_media, 'april.pdf')
    elif 'may' in name_lower:
        candidate = os.path.join(base_media, 'may.pdf')
    elif 'june' in name_lower:
        candidate = os.path.join(base_media, 'june.pdf')
    else:
        candidate = os.path.join(base_media, 'participation.pdf')

    if os.path.exists(candidate):
        return candidate
    # Fallback to basedoc or participation
    fallback = os.path.join(base_media, 'participation.pdf')
    if os.path.exists(fallback):
        return fallback
    return os.path.join(base_media, 'basedoc.pdf')


def generate_certificate_pdf(reg_item):
    """
    Generate an authentic PDF participation certificate stamped on top
    of the preserved official TCE Coders Club template.
    """
    buffer = BytesIO()
    p = canvas.Canvas(buffer, pagesize=A4)

    # 1. Student Name (Centered above 300 pt)
    p.setFont("Helvetica-Bold", 24)
    p.setFillColor(HexColor(0x212B47))
    student_name = str(reg_item.Name or 'Participant')
    p.drawCentredString(297, 305, student_name)

    # 2. Registration Number (bottom left)
    p.setFont("Helvetica", 11)
    p.setFillColor(HexColor(0x444444))
    reg_no = str(reg_item.Reg_No or '')
    p.drawString(115, 25, f"Reg: {reg_no}")

    # 3. Certificate Number / Verification ID (bottom right)
    cert_no = reg_item.Certificate_No or generate_unique_cert_no(reg_no, reg_item.Event_Name)
    p.drawRightString(500, 25, f"Cert ID: {cert_no}")

    # 4. Event / Contest Name
    event_title = str(reg_item.Event_Name or 'Coding Contest')
    try:
        pdfmetrics.registerFont(TTFont('Vera', 'VeraBI.ttf'))
        font_name = 'Vera'
    except Exception:
        font_name = 'Helvetica-Bold'

    p.setFont(font_name, 13)
    p.drawString(250, 230, event_title)

    # 5. Date
    event_date_str = timezone.now().strftime('%d-%b-%Y')
    contest = Contest.objects.filter(Contest_Name=reg_item.Event_Name).first()
    if contest and contest.Contest_Date:
        event_date_str = date_filter(contest.Contest_Date, 'd-M-Y')
    else:
        evt = Event.objects.filter(Event_Name=reg_item.Event_Name).first()
        if evt and evt.Event_Date:
            event_date_str = date_filter(evt.Event_Date, 'd-M-Y')

    p.drawString(500, 230, event_date_str)

    p.showPage()
    p.save()

    buffer.seek(0)
    overlay_reader = PdfReader(buffer)

    template_file = get_template_path(reg_item.Event_Name)
    if not os.path.exists(template_file):
        raise FileNotFoundError(f"Certificate template not found: {template_file}")

    with open(template_file, 'rb') as f:
        template_reader = PdfReader(f)
        writer = PdfWriter()
        template_page = template_reader.pages[0]
        template_page.merge_page(overlay_reader.pages[0])
        writer.add_page(template_page)

        out_buffer = BytesIO()
        writer.write(out_buffer)
        out_buffer.seek(0)
        return out_buffer.getvalue()


class CertificationCreateView(SuccessMessageMixin, CreateView):
    """Search & download certificate by Reg_No and Event_Name."""
    model = Certification
    template_name = 'registration/Certification.html'
    fields = ['Reg_No', 'Event_Name']
    success_url = '/certificate/'

    def form_valid(self, form):
        reg_no = form.instance.Reg_No.strip().upper()
        event_name = form.instance.Event_Name
        reg_item = Registration.objects.filter(Reg_No__iexact=reg_no, Event_Name=event_name).first()

        if reg_item and reg_item.Attendance:
            if not reg_item.Certificate_No:
                reg_item.Certificate_No = generate_unique_cert_no(reg_no, event_name)
                reg_item.save()

            # Record in Certification history
            Certification.objects.get_or_create(
                Certificate_No=reg_item.Certificate_No,
                defaults={
                    'Name': reg_item.Name,
                    'Reg_No': reg_item.Reg_No,
                    'Email_id': reg_item.Email_id,
                    'Event_Name': reg_item.Event_Name,
                    'Feedback': reg_item.Feedback,
                    'Suggestions': reg_item.Suggestions,
                }
            )

            try:
                pdf_bytes = generate_certificate_pdf(reg_item)
                filename = f"{reg_item.Name}_{reg_item.Reg_No}_{reg_item.Event_Name}.pdf".replace(" ", "_")
                response = HttpResponse(pdf_bytes, content_type='application/pdf')
                response['Content-Disposition'] = f'attachment; filename="{filename}"'
                return response
            except Exception as e:
                messages.error(self.request, f"Error generating certificate: {str(e)}")
                return super().form_valid(form)

        messages.warning(self.request, 'Your certificate is not available or attendance has not been verified yet. Kindly contact the contest coordinator.')
        return super().form_valid(form)


@login_required
def download_certificate_by_id(request, pk):
    """Download certificate safely with authorization check."""
    reg_item = get_object_or_404(Registration, pk=pk)

    # Authorization check
    is_owner = (
        request.user.is_staff or
        request.user.email.lower() == (reg_item.Email_id or '').lower() or
        extract_reg_no(request.user.username) == (reg_item.Reg_No or '').upper()
    )
    if not is_owner:
        messages.error(request, "You are not authorized to download this certificate.")
        return redirect('dashboard')

    if not reg_item.Attendance:
        messages.warning(request, "Attendance has not been marked for this event yet.")
        return redirect('dashboard')

    if not reg_item.Certificate_No:
        reg_item.Certificate_No = generate_unique_cert_no(reg_item.Reg_No, reg_item.Event_Name)
        reg_item.save()

    try:
        pdf_bytes = generate_certificate_pdf(reg_item)
        filename = f"{reg_item.Name}_{reg_item.Reg_No}_{reg_item.Event_Name}.pdf".replace(" ", "_")
        response = HttpResponse(pdf_bytes, content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response
    except Exception as e:
        messages.error(request, f"Could not generate certificate: {e}")
        return redirect('dashboard')


def verify_certificate(request, cert_no):
    """Public certificate verification page."""
    cert = Certification.objects.filter(Certificate_No__iexact=cert_no.strip()).first()
    reg = None
    if not cert:
        reg = Registration.objects.filter(Certificate_No__iexact=cert_no.strip(), Attendance=True).first()

    if not cert and not reg:
        return render(request, 'registration/verify_certificate.html', {
            'title': 'Certificate Verification',
            'verified': False,
            'cert_no': cert_no,
        })

    name = cert.Name if cert else reg.Name
    event_name = cert.Event_Name if cert else reg.Event_Name
    department = reg.Department if reg else "TCE"
    reg_no = cert.Reg_No if cert else reg.Reg_No

    # Mask registration number for privacy (e.g. 19C***)
    masked_reg = reg_no[:3] + '***' if reg_no and len(reg_no) > 3 else '***'

    return render(request, 'registration/verify_certificate.html', {
        'title': 'Certificate Verified',
        'verified': True,
        'cert_no': cert_no.upper(),
        'recipient_name': name,
        'event_name': event_name,
        'department': department,
        'masked_reg': masked_reg,
    })


def verify_certificate_search(request):
    """Search certificate verification by ID."""
    cert_no = request.GET.get('cert_no', '').strip()
    if cert_no:
        return redirect('verify_certificate', cert_no=cert_no)
    return render(request, 'registration/verify_certificate.html', {'title': 'Verify Certificate', 'search_mode': True})


def _sanitize_csv_cell(val):
    """Neutralize spreadsheet formula prefixes (=, +, -, @) in exported CSV cells."""
    s = str(val or '')
    if s and s[0] in ('=', '+', '-', '@'):
        return "'" + s
    return s


def build_registrations_csv_response(queryset, filename):
    """Stream registration records as a formula-safe CSV download."""
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    writer = csv.writer(response)
    writer.writerow([
        'Certificate_No', 'Name', 'Reg_No', 'Department', 'Email_id',
        'Phone_No', 'Hacker_Rank_Username', 'Event_Name', 'Attendance',
        'Problems_Solved', 'Feedback', 'Suggestions'
    ])

    for r in queryset:
        writer.writerow([
            _sanitize_csv_cell(r.Certificate_No),
            _sanitize_csv_cell(r.Name),
            _sanitize_csv_cell(r.Reg_No),
            _sanitize_csv_cell(r.Department),
            _sanitize_csv_cell(r.Email_id),
            _sanitize_csv_cell(r.Phone_No),
            _sanitize_csv_cell(r.Hacker_Rank_Username),
            _sanitize_csv_cell(r.Event_Name),
            'Yes' if r.Attendance else 'No',
            r.problem_solved if r.problem_solved is not None else '',
            _sanitize_csv_cell(r.Feedback),
            _sanitize_csv_cell(r.Suggestions),
        ])

    return response


@staff_member_required
def export_registrations_csv(request):
    """Export registrations to sanitized CSV for organizers."""
    event_name = request.GET.get('event_name', '')
    queryset = Registration.objects.all()
    if event_name:
        queryset = queryset.filter(Event_Name=event_name)

    filename = f"registrations_{timezone.now().strftime('%Y%m%d_%H%M%S')}.csv"
    return build_registrations_csv_response(queryset, filename)


def error_404(request, exception=None):
    return render(request, 'registration/error.html', {'title': 'Page Not Found', 'status_code': 404}, status=404)


def error_500(request):
    return render(request, 'registration/error.html', {'title': 'Server Error', 'status_code': 500}, status=500)