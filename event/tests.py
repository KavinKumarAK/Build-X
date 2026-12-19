from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from .models import Event, Contest


class EventAndContestViewTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.event1 = Event.objects.create(
            Event_Name='Web3 and Smart Contracts Workshop',
            Event_Description='Hands-on session on Ethereum and Solidity.',
            Event_Link='https://meet.google.com/xyz-abc',
            Event_State=True
        )
        self.contest1 = Contest.objects.create(
            Contest_Name='CodeSprint September 2026',
            Contest_Description='Algorithmic contest on HackerRank.',
            Contest_Link='https://www.hackerrank.com/codesprint-sep-2026',
            Contest_State=True
        )

    def test_home_page_renders(self):
        """Verify homepage renders successfully."""
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'TCE Coders Club')
        self.assertContains(response, 'Create. Build. Innovate.')

    def test_events_view_lists_events(self):
        """Verify events page displays scheduled events."""
        response = self.client.get(reverse('events'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Web3 and Smart Contracts Workshop')
        self.assertContains(response, 'Upcoming')

    def test_contests_view_lists_contests(self):
        """Verify contests page displays scheduled contests and links."""
        response = self.client.get(reverse('contests'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'CodeSprint September 2026')
        self.assertContains(response, 'https://www.hackerrank.com/codesprint-sep-2026')

    def test_model_str_methods(self):
        """Verify models return their names for __str__."""
        self.assertEqual(str(self.event1), 'Web3 and Smart Contracts Workshop')
        self.assertEqual(str(self.contest1), 'CodeSprint September 2026')
