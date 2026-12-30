"""
Views for Registration, Events, Contests, Feedback, and Certificates.
Modernized with pypdf, robust PDF generation, and security checks.
"""

import os
import io
import csv
from datetime import datetime
from io import BytesIO
from django.views.decorators.cache import never_cache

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
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from pypdf import PdfReader, PdfWriter

from event.models import Contest, Event
from .models import Registration, Certification
from .forms import (
    SignUpForm,
    EventRegistrationForm,
    ContestRegistrationForm,
    eventRegistrationUpdateForm,
    contestRegistrationUpdateForm,
)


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
@never_cache
def student_dashboard(request):
    """Personalized student and coordinator dashboard."""

    from event.dashboard import (
        staff_dashboard_context,
        student_coding_context,
    )

    user_registrations = Registration.objects.filter(
        models_q_filter(request.user)
    ).order_by('-id')

    upcoming_contests = Contest.objects.filter(
        Contest_State=True
    ).order_by('Contest_Date')

    upcoming_events = Event.objects.filter(
        Event_State=True
    ).order_by('Event_Date')

    registered_event_names = set(
        user_registrations.values_list(
            'Event_Name', flat=True
        )
    )

    registered_contest_ids = set(
        user_registrations.exclude(
            contest__isnull=True
        ).values_list('contest_id', flat=True)
    )

    eligible_certs = user_registrations.filter(
        Attendance=True
    )

    pending_feedback = (
        eligible_certs.filter(Feedback__isnull=True)
        | eligible_certs.filter(Feedback__exact='')
    )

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

            'active_contests_count': Contest.objects.filter(
                Contest_State=True
            ).count(),

            'total_contest_registrations': Registration.objects.filter(
                contest__isnull=False
            ).count(),

            'managed_events_count': Event.objects.count(),

            'active_events_count': Event.objects.filter(
                Event_State=True
            ).count(),

            'total_event_registrations': Registration.objects.filter(
                event__isnull=False
            ).count(),

            'coding_staff': staff_dashboard_context(),
        })

    else:
        context['coding_student'] = student_coding_context(
            request.user
        )

    return render(
        request,
        'registration/dashboard.html',
        context
    )


def models_q_filter(user):
    from django.db.models import Q

    reg_no = extract_reg_no(user.username)
    email = (user.email or '').strip()

    query = Q(pk__in=[])

    if email:
        query |= Q(Email_id__iexact=email)

    if reg_no:
        query |= Q(Reg_No__iexact=reg_no)

    return query


def extract_reg_no(username):
    """Helper to extract registration number from username format like Subash_19C105."""
    parts = username.split('_')
    if len(parts) >= 2:
        return parts[-1].strip().upper()
    return username.strip().upper()


class EventRegistration(CreateView):
    model = Registration
    form_class = EventRegistrationForm
    template_name = 'registration/Registration.html'
    success_url = '/dashboard/'

    def get_initial(self):
        initial = super().get_initial()
        if self.request.user.is_authenticated:
            u = self.request.user
            initial['Name'] = f"{u.first_name} {u.last_name}".strip() or u.username
            initial['Email_id'] = u.email
            initial['Reg_No'] = extract_reg_no(u.username)
        event_id = self.request.GET.get('event')
        if event_id and event_id.isdigit():
            event_obj = Event.objects.filter(pk=int(event_id), Event_State=True).first()
            if event_obj:
                initial['event'] = event_obj
                initial['Event_Name'] = event_obj.Event_Name
        return initial

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        event_id = self.request.GET.get('event')
        if event_id and event_id.isdigit():
            context['selected_event'] = Event.objects.filter(pk=int(event_id)).first()
        return context

    def form_valid(self, form):
        from django.db.models import Q

        reg_no = (form.cleaned_data.get('Reg_No') or '').strip().upper()
        event_obj = form.cleaned_data.get('event')
        event_name = (form.cleaned_data.get('Event_Name') or '').strip()

        dup_filter = Q(Event_Name__iexact=event_name, contest__isnull=True)
        if event_obj:
            dup_filter |= Q(event=event_obj)

        if Registration.objects.filter(Reg_No__iexact=reg_no).filter(dup_filter).exists():
            messages.warning(self.request, f'You are already registered for {event_name}!')
            return redirect('dashboard' if self.request.user.is_authenticated else 'home')

        form.instance.Reg_No = reg_no
        form.instance.event = event_obj
        form.instance.Event_Name = event_name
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


def generate_unique_cert_no(reg_no, event_name, prefix='TCE-CC'):
    import hashlib
    if prefix == 'TCE-CC':
        seed = f"{reg_no}:{event_name}:{datetime.now().year}"
    else:
        seed = f"{prefix}:{reg_no}:{event_name}:{datetime.now().year}"
    h = hashlib.sha256(seed.encode('utf-8')).hexdigest()[:6].upper()
    return f"{prefix}-{datetime.now().year}-{h}"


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

ACHIEVEMENT_MEDAL_FILES = {
    1: 'medal_1st.png',
    2: 'medal_2nd.png',
    3: 'medal_3rd.png',
}


def get_template_path(event_name=None, cert_type='participation'):
    """Return the unified Algo Geeks Club certificate PDF template path."""
    base_media = os.path.join(settings.BASE_DIR, 'registration', 'static', 'media')
    if cert_type == 'achievement':
        achievement = os.path.join(base_media, 'achievement.pdf')
        if os.path.exists(achievement):
            return achievement
    participation = os.path.join(base_media, 'participation.pdf')
    if os.path.exists(participation):
        return participation
    return os.path.join(base_media, 'basedoc.pdf')


def get_achievement_medal_path(rank):
    """Return the PNG medal path corresponding to rank 1, 2, or 3."""
    filename = ACHIEVEMENT_MEDAL_FILES.get(rank)
    if not filename:
        return None
    return os.path.join(settings.BASE_DIR, 'registration', 'static', 'media', 'medals', filename)


def _draw_fitted_centered_text(pdf_canvas, text, center_x, y, max_width, font_name, base_size, min_size=9.5):
    """Draw centered text scaled down in 0.5 pt increments until it fits within max_width."""
    font_size = float(base_size)
    while font_size > min_size and pdfmetrics.stringWidth(text, font_name, font_size) > max_width:
        font_size -= 0.5
    pdf_canvas.setFont(font_name, font_size)
    pdf_canvas.drawCentredString(center_x, y, text)


def _resolve_certificate_date(reg_item):
    """Return formatted DD-Mon-YYYY contest or event date for a certificate."""
    contest = getattr(reg_item, 'contest', None) or Contest.objects.filter(
        Contest_Name=reg_item.Event_Name
    ).first()
    target_dt = None
    if contest:
        target_dt = getattr(contest, 'effective_start', None) or contest.Contest_Date
    if target_dt is None:
        evt = getattr(reg_item, 'event', None) or Event.objects.filter(
            Event_Name=reg_item.Event_Name
        ).first()
        if evt and evt.Event_Date:
            target_dt = evt.Event_Date
    if target_dt is None:
        target_dt = timezone.now()
    if isinstance(target_dt, datetime) and timezone.is_aware(target_dt):
        target_dt = timezone.localtime(target_dt)
    return target_dt.strftime('%d-%b-%Y')


def _resolve_certificate_name_font():
    """Return (font_name, base_size) for the stylized recipient name with cross-platform fallback."""
    candidates = (
        (
            'CertMonotypeCorsiva',
            os.path.join(settings.BASE_DIR, 'registration', 'static', 'fonts', 'MonotypeCorsiva.ttf'),
            38.0,
        ),
        ('CertMonotypeCorsiva', r'C:\Windows\Fonts\MTCORSVA.TTF', 38.0),
        ('CertLucidaCalligraphy', r'C:\Windows\Fonts\LCALLIG.TTF', 30.0),
        ('CertGabriola', r'C:\Windows\Fonts\Gabriola.ttf', 40.0),
    )
    registered = set(pdfmetrics.getRegisteredFontNames())
    for font_name, font_path, base_size in candidates:
        if font_name in registered:
            return font_name, base_size
        if os.path.exists(font_path):
            try:
                pdfmetrics.registerFont(TTFont(font_name, font_path))
                return font_name, base_size
            except Exception:
                continue
    return 'Times-BoldItalic', 32.0


def generate_certificate_pdf(reg_item, cert_type='participation'):
    """
    Generate an authentic PDF Participation or Achievement certificate stamped
    onto the Algo Geeks Club landscape template with aligned typography.
    """
    is_achievement = cert_type == 'achievement'
    if is_achievement and not getattr(reg_item, 'has_achievement', False):
        raise ValueError("Achievement rank (1st, 2nd, or 3rd Place) is required to generate an Achievement certificate.")

    template_file = get_template_path(reg_item.Event_Name, cert_type=cert_type)
    if not os.path.exists(template_file):
        raise FileNotFoundError(f"Certificate template not found: {template_file}")

    with open(template_file, 'rb') as f:
        template_reader = PdfReader(f)
        writer = PdfWriter()
        template_page = template_reader.pages[0]
        page_width = float(template_page.mediabox.right)
        page_height = float(template_page.mediabox.top)

        buffer = BytesIO()
        p = canvas.Canvas(buffer, pagesize=(page_width, page_height))

        # 1. Student Name in a stylized calligraphic font and distinct crimson tone over gold line (y=299.0)
        name_font, name_base_size = _resolve_certificate_name_font()
        p.setFillColor(HexColor(0x7C041B))
        student_name = str(reg_item.Name or 'Participant')
        _draw_fitted_centered_text(p, student_name, 420.43, 311.0, 405.0, name_font, name_base_size, min_size=15.0)

        event_title = str(reg_item.Event_Name or 'Coding Contest')
        event_date_str = _resolve_certificate_date(reg_item)
        reg_no = str(reg_item.Reg_No or '')

        if is_achievement:
            # 2a. Winner place ("1st Place" / "2nd Place" / "3rd Place") in deep club navy
            p.setFillColor(HexColor(0x202A47))
            _draw_fitted_centered_text(
                p, reg_item.achievement_rank_label, 230.71, 262.0, 90.0, 'Times-Bold', 17.0, min_size=10.0
            )

            # 2b. Contest / Event Name in black
            p.setFillColor(HexColor(0x111111))
            _draw_fitted_centered_text(p, event_title, 440.96, 262.0, 198.0, 'Times-Bold', 17.0, min_size=10.0)

            # 2c. Date in black
            _draw_fitted_centered_text(p, event_date_str, 680.48, 262.0, 122.0, 'Times-Bold', 17.0, min_size=10.0)

            # 2d. Rank-specific Gold (1st), Silver (2nd), or Bronze (3rd) medal stamp
            medal_path = get_achievement_medal_path(reg_item.achievement_rank)
            if not medal_path or not os.path.exists(medal_path):
                raise FileNotFoundError(f"Achievement medal asset not found for rank {reg_item.achievement_rank}: {medal_path}")
            from PIL import Image as PILImage
            with PILImage.open(medal_path) as medal_img:
                mw, mh = medal_img.size
            medal_h = 98.0
            medal_w = medal_h * (mw / mh) if mh else 88.0
            p.drawImage(
                medal_path,
                420.15 - medal_w / 2.0,
                65.0,
                width=medal_w,
                height=medal_h,
                mask='auto',
            )

            cert_no = reg_item.achievement_certificate_no or generate_unique_cert_no(
                reg_no, reg_item.Event_Name, prefix='TCE-ACH'
            )
        else:
            # 2. Contest / Event Name in black aligned to "has participated in the" baseline (y=262.0)
            p.setFillColor(HexColor(0x111111))
            _draw_fitted_centered_text(p, event_title, 348.56, 262.0, 198.0, 'Times-Bold', 17.0, min_size=10.0)

            # 3. Date in matching black aligned to "held on" baseline (y=262.0) over gold underline
            _draw_fitted_centered_text(p, event_date_str, 592.57, 262.0, 120.0, 'Times-Bold', 17.0, min_size=10.0)

            cert_no = reg_item.Certificate_No or generate_unique_cert_no(reg_no, reg_item.Event_Name)

        # 4. Certificate ID & Reg No aligned to "E-Certificate No :" (12pt baseline y=24.96)
        cert_label = f"{cert_no}  (Reg: {reg_no})" if reg_no else cert_no
        p.setFillColor(HexColor(0x202A47))
        p.setFont('Times-Bold', 12.0)
        p.drawString(114.0, 24.96, cert_label)

        p.showPage()
        p.save()

        buffer.seek(0)
        overlay_reader = PdfReader(buffer)

        writer.add_page(template_page)
        writer.pages[0].merge_page(overlay_reader.pages[0])

        out_buffer = BytesIO()
        writer.write(out_buffer)
        out_buffer.seek(0)
        return out_buffer.getvalue()


def _ensure_certificate_record(reg_item, cert_type='participation'):
    """Ensure Certificate_No / achievement_certificate_no and Certification history row exist."""
    if cert_type == 'achievement':
        if not reg_item.achievement_certificate_no:
            reg_item.achievement_certificate_no = generate_unique_cert_no(
                reg_item.Reg_No, reg_item.Event_Name, prefix='TCE-ACH'
            )
            reg_item.save(update_fields=['achievement_certificate_no'])
        cert_no = reg_item.achievement_certificate_no
        defaults = {
            'Name': reg_item.Name,
            'Reg_No': reg_item.Reg_No,
            'Email_id': reg_item.Email_id,
            'Event_Name': reg_item.Event_Name,
            'Feedback': reg_item.Feedback,
            'Suggestions': reg_item.Suggestions,
            'certificate_type': 'achievement',
            'achievement_rank': reg_item.achievement_rank,
        }
    else:
        if not reg_item.Certificate_No:
            reg_item.Certificate_No = generate_unique_cert_no(reg_item.Reg_No, reg_item.Event_Name)
            reg_item.save(update_fields=['Certificate_No'])
        cert_no = reg_item.Certificate_No
        defaults = {
            'Name': reg_item.Name,
            'Reg_No': reg_item.Reg_No,
            'Email_id': reg_item.Email_id,
            'Event_Name': reg_item.Event_Name,
            'Feedback': reg_item.Feedback,
            'Suggestions': reg_item.Suggestions,
            'certificate_type': 'participation',
        }

    Certification.objects.get_or_create(Certificate_No=cert_no, defaults=defaults)
    return cert_no


def _build_certificate_pdf_response(reg_item, cert_type='participation'):
    """Create a downloadable HTTP PDF response for Participation or Achievement certificate."""
    _ensure_certificate_record(reg_item, cert_type=cert_type)
    pdf_bytes = generate_certificate_pdf(reg_item, cert_type=cert_type)
    suffix = f"_{reg_item.achievement_rank_label.replace(' ', '_')}_Achievement" if cert_type == 'achievement' else ''
    filename = f"{reg_item.Name}_{reg_item.Reg_No}_{reg_item.Event_Name}{suffix}.pdf".replace(" ", "_")
    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


class CertificationCreateView(SuccessMessageMixin, CreateView):
    """Search & download Participation or Winner Achievement certificate by Reg_No and Event_Name."""
    model = Certification
    template_name = 'registration/Certification.html'
    fields = ['Reg_No', 'Event_Name']
    success_url = '/certificate/'

    def form_valid(self, form):
        reg_no = (form.instance.Reg_No or '').strip().upper()
        event_name = (form.instance.Event_Name or '').strip()
        requested_type = (self.request.POST.get('certificate_type') or '').strip().lower()

        qs = Registration.objects.filter(Reg_No__iexact=reg_no, Event_Name__iexact=event_name)
        reg_item = qs.filter(Attendance=True).order_by('-achievement_rank', '-id').first() or qs.first()

        if not reg_item or not reg_item.Attendance:
            messages.warning(
                self.request,
                'Your certificate is not available or attendance has not been verified yet. Kindly contact the contest coordinator.',
            )
            return redirect('certificate')

        if requested_type == 'achievement' and not reg_item.has_achievement:
            messages.warning(
                self.request,
                'No winner Achievement rank (1st, 2nd, or 3rd Place) is assigned for this registration yet.',
            )
            return redirect('certificate')

        # Winners automatically receive their Achievement certificate (not a Participation certificate)
        cert_type = 'achievement' if reg_item.has_achievement else 'participation'

        try:
            return _build_certificate_pdf_response(reg_item, cert_type=cert_type)
        except Exception as e:
            messages.error(self.request, f"Error generating certificate: {str(e)}")
            return redirect('certificate')


@login_required
def download_certificate_by_id(request, pk):
    """Download Winner Achievement or Participation certificate safely with authorization check."""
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

    requested_type = request.GET.get('type', '').strip().lower()
    if requested_type == 'achievement' and not reg_item.has_achievement:
        messages.warning(request, "An Achievement rank (1st, 2nd, or 3rd Place) has not been assigned for this entry.")
        return redirect('dashboard')

    # Winners receive Achievement certificates only (not duplicate Participation certificates)
    cert_type = 'achievement' if reg_item.has_achievement else 'participation'

    try:
        return _build_certificate_pdf_response(reg_item, cert_type=cert_type)
    except Exception as e:
        messages.error(request, f"Could not generate certificate: {e}")
        return redirect('dashboard')


def verify_certificate(request, cert_no):
    """Public certificate verification page."""
    from django.db.models import Q

    lookup = cert_no.strip()
    cert = Certification.objects.filter(Certificate_No__iexact=lookup).first()
    reg = Registration.objects.filter(
        Q(Certificate_No__iexact=lookup) | Q(achievement_certificate_no__iexact=lookup),
        Attendance=True,
    ).first()

    if not cert and not reg:
        return render(request, 'registration/verify_certificate.html', {
            'title': 'Certificate Verification',
            'verified': False,
            'cert_no': cert_no,
        })

    is_achievement = bool(
        (reg and reg.achievement_certificate_no and reg.achievement_certificate_no.upper() == lookup.upper())
        or (cert and cert.certificate_type == 'achievement')
    )
    rank_label = ''
    if is_achievement:
        if reg and reg.has_achievement:
            rank_label = reg.achievement_rank_label
        elif cert and cert.achievement_rank_label:
            rank_label = cert.achievement_rank_label

    name = cert.Name if cert else reg.Name
    event_name = cert.Event_Name if cert else reg.Event_Name
    department = reg.Department if reg else "TCE"
    reg_no = cert.Reg_No if cert else reg.Reg_No

    # Mask registration number for privacy (e.g. 19C***)
    masked_reg = reg_no[:3] + '***' if reg_no and len(reg_no) > 3 else '***'

    return render(request, 'registration/verify_certificate.html', {
        'title': 'Certificate Verified',
        'verified': True,
        'cert_no': lookup.upper(),
        'recipient_name': name,
        'event_name': event_name,
        'department': department,
        'masked_reg': masked_reg,
        'is_achievement': is_achievement,
        'achievement_rank_label': rank_label,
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