from django.contrib import admin
from import_export.admin import ImportExportModelAdmin
from .models import Event, Contest


class EventAdmin(ImportExportModelAdmin):
    list_display = ('Event_Name', 'Event_Date', 'Event_State', 'Event_Link')
    list_filter = ('Event_State', 'Event_Date')
    search_fields = ('Event_Name', 'Event_Description')
    list_editable = ('Event_State',)


class ContestAdmin(ImportExportModelAdmin):
    list_display = ('Contest_Name', 'Contest_Date', 'Contest_State', 'Contest_Link')
    list_filter = ('Contest_State', 'Contest_Date')
    search_fields = ('Contest_Name', 'Contest_Description')
    list_editable = ('Contest_State',)


admin.site.register(Event, EventAdmin)
admin.site.register(Contest, ContestAdmin)
