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


def _assign_achievement_rank_bulk(modeladmin, request, queryset, rank):
    """Mark selected registrations attended and award Gold/Silver/Bronze certificate rank."""
    updated = 0
    for reg in queryset:
        changed = []
        if not reg.Attendance:
            reg.Attendance = True
            changed.append('Attendance')
        if not reg.Certificate_No:
            reg.Certificate_No = generate_unique_cert_no(reg.Reg_No, reg.Event_Name)
            changed.append('Certificate_No')
        if reg.achievement_rank != rank:
            reg.achievement_rank = rank
            changed.append('achievement_rank')
        if not reg.achievement_certificate_no:
            reg.achievement_certificate_no = generate_unique_cert_no(
                reg.Reg_No, reg.Event_Name, prefix='TCE-ACH'
            )
            changed.append('achievement_certificate_no')
        if changed:
            reg.save(update_fields=changed)
            updated += 1
    label = Registration.ACHIEVEMENT_RANK_LABELS.get(rank, str(rank))
    modeladmin.message_user(request, f"Assigned {label} achievement award to {updated} registration(s).")


@admin.action(description="Award 1st Place Achievement Certificate (Gold)")
def award_1st_place(modeladmin, request, queryset):
    _assign_achievement_rank_bulk(modeladmin, request, queryset, 1)


@admin.action(description="Award 2nd Place Achievement Certificate (Silver)")
def award_2nd_place(modeladmin, request, queryset):
    _assign_achievement_rank_bulk(modeladmin, request, queryset, 2)


@admin.action(description="Award 3rd Place Achievement Certificate (Bronze)")
def award_3rd_place(modeladmin, request, queryset):
    _assign_achievement_rank_bulk(modeladmin, request, queryset, 3)


@admin.action(description="Clear Achievement Rank")
def clear_achievement_rank(modeladmin, request, queryset):
    updated = queryset.exclude(achievement_rank__isnull=True).update(
        achievement_rank=None, achievement_certificate_no=None
    )
    modeladmin.message_user(request, f"Cleared achievement rank for {updated} registration(s).")


class RegistrationsAdmin(ImportExportModelAdmin):
    list_display = (
        'Certificate_No', 'Name', 'Reg_No', 'Department',
        'contest', 'Event_Name', 'Attendance', 'achievement_rank',
        'achievement_certificate_no', 'problem_solved', 'certificate_link'
    )
    list_filter = ('contest', 'Event_Name', 'Attendance', 'achievement_rank', 'Department')
    search_fields = (
        'Name', 'Reg_No', 'Email_id', 'Certificate_No',
        'achievement_certificate_no', 'Hacker_Rank_Username', 'contest__Contest_Name',
    )
    list_select_related = ('contest',)
    autocomplete_fields = ('contest',)
    list_per_page = 50
    actions = [mark_attended, assign_cert_ids, award_1st_place, award_2nd_place, award_3rd_place, clear_achievement_rank]
    list_editable = ('Attendance', 'achievement_rank')

    def save_model(self, request, obj, form, change):
        if obj.achievement_rank:
            obj.Attendance = True
            if not obj.Certificate_No:
                obj.Certificate_No = generate_unique_cert_no(obj.Reg_No, obj.Event_Name)
            if not obj.achievement_certificate_no:
                obj.achievement_certificate_no = generate_unique_cert_no(
                    obj.Reg_No, obj.Event_Name, prefix='TCE-ACH'
                )
        super().save_model(request, obj, form, change)

    def certificate_link(self, obj):
        if obj.Attendance and obj.has_achievement and obj.achievement_certificate_no:
            ach_url = reverse('verify_certificate', args=[obj.achievement_certificate_no])
            return format_html('<a href="{}" target="_blank" class="button">Achievement</a>', ach_url)
        if obj.Attendance and obj.Certificate_No:
            url = reverse('verify_certificate', args=[obj.Certificate_No])
            return format_html('<a href="{}" target="_blank" class="button">Verify</a>', url)
        return "-"
    certificate_link.short_description = "Verification"


class CertificationsAdmin(ImportExportModelAdmin):
    list_display = ('Certificate_No', 'certificate_type', 'achievement_rank', 'Name', 'Reg_No', 'Event_Name', 'Email_id')
    search_fields = ('Certificate_No', 'Name', 'Reg_No', 'Email_id', 'Event_Name')
    list_filter = ('certificate_type', 'achievement_rank', 'Event_Name')


admin.site.register(Registration, RegistrationsAdmin)
admin.site.register(Certification, CertificationsAdmin)
