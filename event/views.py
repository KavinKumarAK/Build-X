from django.shortcuts import render
from event.models import *
# Create your views here.
def home(request):
    return render(request, 'registration/home.html')

def events(request):
    events=Event.objects.filter().order_by('-Event_Date')
    return render(request,'events.html',{
        "events":events,
        'title': 'Events'
    })
def contests(request):
    contests=Contest.objects.filter().order_by('-Contest_Date')
    return render(request,'contests.html',{
        "contests":contests,
        'title': 'Contests'
    })