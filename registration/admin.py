from django.contrib import admin
from django.utils.html import format_html
from django.urls import reverse
from import_export.admin import ImportExportModelAdmin
from .models import Registration, Certification
from .views import generate_unique_cert_no


@admin.action(description="Mark selected registrations as Attended")
def mark_attended(modeladmin, request, queryset):
    updated = queryset.update(Attendance=True)
    modeladmin.message_user(request, f"{updated} registrations successfully marked as attended.")


@admin.action(description="Assign Certificate IDs to attended students")
def assign_cert_ids(modeladmin, request, queryset):
    count = 0
    for reg in queryset.filter(Attendance=True):
        if not reg.Certificate_No:
            reg.Certificate_No = generate_unique_cert_no(reg.Reg_No, reg.Event_Name)
            reg.save(update_fields=['Certificate_No'])
            count += 1
    modeladmin.message_user(request, f"Generated and assigned certificate IDs for {count} registrations.")


class RegistrationsAdmin(ImportExportModelAdmin):
    list_display = (
        'Certificate_No', 'Name', 'Reg_No', 'Department',
        'contest', 'Event_Name', 'Attendance', 'problem_solved', 'certificate_link'
    )
    list_filter = ('contest', 'Event_Name', 'Attendance', 'Department')
    search_fields = ('Name', 'Reg_No', 'Email_id', 'Certificate_No', 'Hacker_Rank_Username', 'contest__Contest_Name')
    list_select_related = ('contest',)
    autocomplete_fields = ('contest',)
    list_per_page = 50
    actions = [mark_attended, assign_cert_ids]
    list_editable = ('Attendance',)

    def certificate_link(self, obj):
        if obj.Attendance and obj.Certificate_No:
            url = reverse('verify_certificate', args=[obj.Certificate_No])
            return format_html('<a href="{}" target="_blank" class="button">Verify</a>', url)
        return "-"
    certificate_link.short_description = "Verification"


class CertificationsAdmin(ImportExportModelAdmin):
    list_display = ('Certificate_No', 'Name', 'Reg_No', 'Event_Name', 'Email_id')
    search_fields = ('Certificate_No', 'Name', 'Reg_No', 'Email_id', 'Event_Name')
    list_filter = ('Event_Name',)


admin.site.register(Registration, RegistrationsAdmin)
admin.site.register(Certification, CertificationsAdmin)
