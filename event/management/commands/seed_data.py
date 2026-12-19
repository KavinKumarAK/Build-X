from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from django.utils import timezone
from datetime import timedelta

from event.models import Event, Contest
from machina.apps.forum.models import Forum
from machina.apps.forum_conversation.models import Topic, Post


class Command(BaseCommand):
    help = "Seeds initial TCE Coders Club contests, events, and forum categories for local development."

    def handle(self, *args, **options):
        self.stdout.write("Seeding sample data for TCE Coders Club...")

        # 1. Contests
        contests_data = [
            {
                'name': 'February Coding Contest',
                'desc': 'Monthly algorithmic coding contest featuring problems on Dynamic Programming, Trees, and Graph theory.',
                'link': 'https://www.hackerrank.com/february-coding-contest',
                'date': timezone.now() + timedelta(days=5),
                'state': True,
                'poster': 'https://images.unsplash.com/photo-1517694712202-14dd9538aa97?auto=format&fit=crop&w=600&q=80',
            },
            {
                'name': 'March Coding Contest',
                'desc': 'Speed and precision coding challenge focused on Greedy algorithms and String processing.',
                'link': 'https://www.hackerrank.com/march-coding-contest',
                'date': timezone.now() + timedelta(days=25),
                'state': True,
                'poster': 'https://images.unsplash.com/photo-1515879218367-8466d910aaa4?auto=format&fit=crop&w=600&q=80',
            },
            {
                'name': 'Ctrl-Alt-Code',
                'desc': 'Flagship annual hackathon and algorithmic showdown hosted by Department of CSE, TCE.',
                'link': 'https://www.hackerrank.com/ctrl-alt-code',
                'date': timezone.now() + timedelta(days=45),
                'state': True,
                'poster': 'https://images.unsplash.com/photo-1504384308090-c894fdcc538d?auto=format&fit=crop&w=600&q=80',
            },
        ]

        for c_data in contests_data:
            contest, created = Contest.objects.get_or_create(
                Contest_Name=c_data['name'],
                defaults={
                    'Contest_Description': c_data['desc'],
                    'Contest_Rich_Description': f"<p>{c_data['desc']}</p>",
                    'Contest_Link': c_data['link'],
                    'Contest_Date': c_data['date'],
                    'Contest_State': c_data['state'],
                    'Contest_Poster': c_data['poster'],
                }
            )
            if created:
                self.stdout.write(f"  + Created contest: {contest.Contest_Name}")

        # 2. Events
        events_data = [
            {
                'name': 'Competitive Programming Bootcamp',
                'desc': 'Intensive 2-day hands-on workshop on Advanced Data Structures and Graph Algorithms led by CSE Alumni.',
                'link': 'https://meet.google.com/tce-coder-meet',
                'date': timezone.now() + timedelta(days=8),
                'state': True,
                'poster': 'https://images.unsplash.com/photo-1531482615713-2afd69097998?auto=format&fit=crop&w=600&q=80',
            },
            {
                'name': 'Full-Stack Web Development with Django',
                'desc': 'Hands-on training session on modern web architectures, REST APIs, and database design.',
                'link': 'https://meet.google.com/tce-web-workshop',
                'date': timezone.now() + timedelta(days=18),
                'state': True,
                'poster': 'https://images.unsplash.com/photo-1498050108023-c5249f4df085?auto=format&fit=crop&w=600&q=80',
            },
        ]

        for e_data in events_data:
            event, created = Event.objects.get_or_create(
                Event_Name=e_data['name'],
                defaults={
                    'Event_Description': e_data['desc'],
                    'Event_Rich_Description': f"<p>{e_data['desc']}</p>",
                    'Event_Link': e_data['link'],
                    'Event_Date': e_data['date'],
                    'Event_State': e_data['state'],
                    'Event_Poster': e_data['poster'],
                }
            )
            if created:
                self.stdout.write(f"  + Created event: {event.Event_Name}")

        # 3. Create default superuser if none exists
        if not User.objects.filter(is_superuser=True).exists():
            admin_user = User.objects.create_superuser(
                username='admin',
                email='admin@student.tce.edu',
                password='adminpassword123'
            )
            self.stdout.write(f"  + Created default administrator: admin / adminpassword123")

        # 4. Machina Forum Categories
        category, created = Forum.objects.get_or_create(
            name='TCE Coding Community',
            type=Forum.FORUM_CAT,
        )
        if created:
            self.stdout.write(f"  + Created forum category: {category.name}")

        subforum, sf_created = Forum.objects.get_or_create(
            name='DSA & Problem Discussions',
            type=Forum.FORUM_POST,
            defaults={'parent': category, 'description': 'Discuss monthly contests, HackerRank solutions, and interview problems.'}
        )
        if sf_created:
            self.stdout.write(f"  + Created forum: {subforum.name}")

        self.stdout.write(self.style.SUCCESS("Sample data seeding completed successfully!"))
