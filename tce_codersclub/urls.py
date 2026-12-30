"""
tce_codersclub URL Configuration
"""
from django.contrib import admin
from django.conf import settings
from django.conf.urls.static import static
from django.contrib.auth import views as auth_views
from django.urls import path, include
from machina import urls as machina_urls

from event import views as event_views
from event import dashboard as dashboard_views
from registration import views as registration_views

admin.site.site_header = 'Algo Geeks Club Dashboard'
admin.site.index_title = 'Admin'
admin.site.site_title = 'Algo Geeks Club'

urlpatterns = [
    path("", include("event.arena")),
    path(
        'manage/evaluations/',
        dashboard_views.evaluation_dashboard,
        name='evaluation_dashboard',
    ),
    # Core pages
    path('', event_views.home, name='home'),
    path('events/', event_views.events, name='events'),
    path('contests/', event_views.contests, name='contests'),
    path('manage/events/', event_views.manage_events, name='manage_events'),
    path('manage/events/create/', event_views.event_create, name='event_create'),
    path('manage/events/<int:pk>/edit/', event_views.event_edit, name='event_edit'),
    path('manage/events/<int:pk>/delete/', event_views.event_delete, name='event_delete'),
    path('manage/events/<int:pk>/participants/', event_views.event_participants, name='event_participants'),
    path(
        'manage/events/<int:pk>/participants/<int:reg_id>/toggle-attendance/',
        event_views.toggle_event_participant_attendance,
        name='toggle_event_participant_attendance',
    ),
    path(
        'manage/events/<int:pk>/participants/<int:reg_id>/achievement/',
        event_views.set_event_participant_achievement,
        name='set_event_participant_achievement',
    ),
    path(
        'manage/events/<int:pk>/participants/export/',
        event_views.export_event_participants_csv,
        name='export_event_participants_csv',
    ),
    path(
        'manage/events/<int:pk>/participants/csv-sample/',
        event_views.download_event_participants_csv_sample,
        name='download_event_participants_csv_sample',
    ),
    path('manage/contests/', event_views.manage_contests, name='manage_contests'),
    path('manage/contests/create/', event_views.contest_create, name='contest_create'),
    path('manage/contests/<int:pk>/edit/', event_views.contest_edit, name='contest_edit'),
    path('manage/contests/<int:pk>/delete/', event_views.contest_delete, name='contest_delete'),
    path('manage/contests/<int:pk>/participants/', event_views.contest_participants, name='contest_participants'),
    path(
        'manage/contests/<int:pk>/participants/<int:reg_id>/toggle-attendance/',
        event_views.toggle_participant_attendance,
        name='toggle_participant_attendance',
    ),
    path(
        'manage/contests/<int:pk>/participants/<int:reg_id>/achievement/',
        event_views.set_contest_participant_achievement,
        name='set_contest_participant_achievement',
    ),
    path(
        'manage/contests/<int:pk>/participants/export/',
        event_views.export_contest_participants_csv,
        name='export_contest_participants_csv',
    ),
    path(
        'manage/contests/<int:contest_id>/problems/',
        event_views.manage_contest_problems,
        name='manage_contest_problems',
    ),
    path(
        'manage/contests/<int:contest_id>/problems/add/',
        event_views.problem_create,
        name='problem_create',
    ),
    path(
        'manage/contests/<int:contest_id>/problems/import/',
        event_views.problem_import,
        name='problem_import',
    ),
    path(
        'manage/contests/<int:contest_id>/problems/configure/',
        event_views.contest_problem_configure,
        name='contest_problem_configure',
    ),
    path(
        'manage/contests/<int:contest_id>/problems/<int:problem_id>/configure/',
        event_views.problem_configure,
        name='problem_configure',
    ),
    path(
        'manage/contests/<int:contest_id>/problems/<int:problem_id>/edit/',
        event_views.problem_edit,
        name='problem_edit',
    ),
    path(
        'manage/contests/<int:contest_id>/problems/<int:problem_id>/delete/',
        event_views.problem_delete,
        name='problem_delete',
    ),
    path(
        'manage/contests/<int:contest_id>/problems/<int:problem_id>/preview/',
        event_views.problem_preview,
        name='problem_preview',
    ),
    path(
        'manage/contests/<int:contest_id>/problems/<int:problem_id>/test-cases/',
        event_views.manage_problem_test_cases,
        name='manage_problem_test_cases',
    ),
    path(
        'manage/contests/<int:contest_id>/problems/<int:problem_id>/test-cases/csv-sample/',
        event_views.download_testcase_csv_sample,
        name='download_testcase_csv_sample',
    ),
    path(
        'manage/contests/<int:contest_id>/problems/<int:problem_id>/test-cases/<int:case_id>/edit/',
        event_views.test_case_edit,
        name='test_case_edit',
    ),
    path(
        'manage/contests/<int:contest_id>/problems/<int:problem_id>/test-cases/<int:case_id>/delete/',
        event_views.test_case_delete,
        name='test_case_delete',
    ),
    path('admin/', admin.site.urls),

    # Student Dashboard
    path('dashboard/', registration_views.student_dashboard, name='dashboard'),

    # Registrations
    path('registration/event/', registration_views.EventRegistration.as_view(extra_context={'title': 'Event Registration'}), name='Event_Registration'),
    path('registration/contest/', registration_views.ContestRegistration.as_view(extra_context={'title': 'Contest Registration'}), name='Contest_Registration'),

    # Feedback
    path('feedback/event/', registration_views.event_feedback, name='event_feedback'),
    path('feedback/contest/', registration_views.contest_feedback, name='contest_feedback'),

    # Certificates
    path('certificate/', registration_views.CertificationCreateView.as_view(extra_context={'title': 'Certificate'}), name='certificate'),
    path('certificate/download/<int:pk>/', registration_views.download_certificate_by_id, name='download_certificate_by_id'),
    path('certificate/verify/<str:cert_no>/', registration_views.verify_certificate, name='verify_certificate'),
    path('certificate/verify/', registration_views.verify_certificate_search, name='verify_certificate_search'),

    # Organizer Exports
    path('organizer/export/registrations/', registration_views.export_registrations_csv, name='export_registrations_csv'),

    # Forum (django-machina)
    path('forum/', include(machina_urls), name='forum'),

    # Authentication
    path('sign-in/', auth_views.LoginView.as_view(template_name="sign_in.html"), name='signin'),
    path('accounts/login/', auth_views.LoginView.as_view(template_name="sign_in.html"), name='login'),
    path('sign-out/', registration_views.user_sign_out, name='signout'),
    path('sign-up/', registration_views.sign_up, name='signup'),

    # Password Reset
    path('password-reset/',
         auth_views.PasswordResetView.as_view(template_name='password_reset.html'),
         name='password_reset'),
    path('password-reset/done/',
         auth_views.PasswordResetDoneView.as_view(template_name='password_reset_done.html'),
         name='password_reset_done'),
    path('password-reset-confirm/<uidb64>/<token>/',
         auth_views.PasswordResetConfirmView.as_view(template_name='password_reset_confirm.html'),
         name='password_reset_confirm'),
    path('password-reset-complete/',
         auth_views.PasswordResetCompleteView.as_view(template_name='password_reset_complete.html'),
         name='password_reset_complete'),
]

# Static & Media routing
if settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
else:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

handler400 = 'registration.views.error_404'
handler403 = 'registration.views.error_404'
handler404 = 'registration.views.error_404'
handler500 = 'registration.views.error_500'
