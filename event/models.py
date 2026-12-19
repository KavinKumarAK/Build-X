from django.db import models
from django.utils import timezone
from ckeditor.fields import RichTextField


class Event(models.Model):
    Event_Poster = models.URLField(blank=True, null=True, help_text="Image URL for event poster")
    Event_Name = models.CharField(max_length=100)
    Event_Description = models.TextField(blank=True, null=True)
    Event_Rich_Description = RichTextField(blank=True, null=True)
    Event_Link = models.URLField(max_length=200, help_text="Registration or joining link")
    Event_Date = models.DateTimeField(default=timezone.now)
    Event_State = models.BooleanField(default=True, help_text="True if open/upcoming, False if closed")

    class Meta:
        ordering = ('-Event_Date',)

    def __str__(self):
        return self.Event_Name


class Contest(models.Model):
    Contest_Poster = models.URLField(blank=True, null=True, help_text="Image URL for contest poster")
    Contest_Name = models.CharField(max_length=100)
    Contest_Description = models.TextField(blank=True, null=True)
    Contest_Rich_Description = RichTextField(blank=True, null=True)
    Contest_Link = models.URLField(max_length=200, default='https://www.hackerrank.com/ctrl-alt-code', help_text="HackerRank or contest URL")
    Contest_Date = models.DateTimeField(default=timezone.now)
    Contest_State = models.BooleanField(default=True, help_text="True if active/upcoming, False if closed")

    class Meta:
        ordering = ('-Contest_Date',)

    def __str__(self):
        return self.Contest_Name