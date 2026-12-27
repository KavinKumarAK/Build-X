from django.core.management.base import BaseCommand, CommandError
from event.local_judge import run_case


class Command(BaseCommand):
    help = 'Warm up and verify the local Python judge. No web requests or database writes.'

    def handle(self, *args, **kwargs):
        checks = [
            ('print(int(input()) * 2)', 'OK', 2000),
            ('def broken(', 'COMPILATION_ERROR', 2000),
            ('1/0', 'RUNTIME_ERROR', 2000),
            ('while True: pass', 'TIME_LIMIT_EXCEEDED', 600),
            ('bytearray(100000000)', 'MEMORY_LIMIT_EXCEEDED', 2000),
        ]
        for source, expected, ms in checks:
            row = run_case(source, '5', ms, 64)
            if row['verdict'] != expected or (expected == 'OK' and row['output'].strip() != '10'):
                raise CommandError(f"Expected {expected}, got {row['verdict']}.")
            self.stdout.write(self.style.SUCCESS(f'PASS  {expected}'))
