from datetime import timedelta
import secrets

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from event.models import Contest, Problem, ProblemStarterCode
from event.services import create_problem_test_case
from registration.models import Registration


class Command(BaseCommand):
    help = 'Create a local practice contest with a new non-staff participant. For DEBUG only.'

    def handle(self, *args, **kwargs):
        if not settings.DEBUG:
            raise CommandError('Use a local development database for this command.')
        token = secrets.token_hex(4).upper()
        username = 'Student_' + token
        password = secrets.token_urlsafe(12)
        now = timezone.now()
        with transaction.atomic():
            user = get_user_model().objects.create_user(username, password=password)
            contest = Contest.objects.create(
                Contest_Name='Practice round ' + token, Contest_Date=now, start_time=now,
                end_time=now+timedelta(days=7), Contest_Link='', allowed_languages='python',
                Contest_Description='Try the editor, review your submissions and compare scores.')
            Registration.objects.create(contest=contest, Event_Name=contest.Contest_Name,
                                        Name=user.username, Reg_No=token)
            problem = Problem.objects.create(contest=contest, title='Double the given number',
                difficulty='easy', description='<p>Read an integer and print twice its value.</p>',
                input_format='One integer N.', output_format='Print 2 × N.', constraints='1 ≤ N ≤ 1,000')
            ProblemStarterCode.objects.create(problem=problem, language='python',
                                              starter_code='n = int(input())\n# Print twice the number below\n')
            for n in (3, 4, 6):
                create_problem_test_case(problem, str(n), str(2*n), 1, True)
            # A fresh hidden example per demo. Never place a real contest input in source control.
            n = 10 + secrets.randbelow(990)
            create_problem_test_case(problem, str(n), str(2*n), 27, False)
        self.stdout.write(self.style.SUCCESS('Practice round created. Save these local login details.'))
        self.stdout.write(f'Username  {username}\nPassword  {password}\n')
        self.stdout.write(f'http://127.0.0.1:8000/contests/{contest.pk}/code/')
