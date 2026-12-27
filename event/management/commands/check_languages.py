"""Exercise ranked execution with synthetic public inputs. No contest data is sent."""
from types import SimpleNamespace

from django.core.management.base import BaseCommand, CommandError

from event import grading, judge
from event.languages import CATALOG

PROGRAMS = {
    'python': 'print(input())',
    'cpp': '#include <iostream>\nint main(){int n; std::cin >> n; std::cout << n;}',
    'c': '#include <stdio.h>\nint main(void){int n; scanf("%d",&n); printf("%d",n);}',
    'java': 'class Main {public static void main(String[] args){System.out.println(new java.util.Scanner(System.in).nextInt());}}',
    'csharp': 'class Program {static void Main(){System.Console.WriteLine(System.Console.ReadLine());}}',
    'javascript': 'console.log(require("fs").readFileSync(0,"utf8").trim());',
    'typescript': '// @ts-ignore\nconsole.log(require("fs").readFileSync(0,"utf8").trim());',
    'go': 'package main\nimport "fmt"\nfunc main(){var n int; fmt.Scan(&n); fmt.Println(n)}',
    'rust': 'fn main(){let mut s=String::new(); std::io::stdin().read_line(&mut s).unwrap(); println!("{}",s.trim());}',
    'ruby': 'puts gets',
    'php': '<?php echo fgets(STDIN);',
    'swift': 'print(readLine()!)',
    'scala': 'object Main extends App { println(scala.io.StdIn.readLine()) }',
    'bash': 'read n; echo "$n"',
    'perl': 'print scalar <STDIN>;',
    'lua': 'print(io.read())',
    'haskell': 'main = getLine >>= putStrLn',
    'r': 'cat(readLines("stdin", n=1))',
    'pascal': 'program Echo; var n:integer; begin readln(n); writeln(n) end.',
    'fortran': 'program echo\n integer :: n\n read(*,*) n\n print "(I0)",n\nend program echo',
    'ocaml': 'let () = print_endline (read_line ())',
    'elixir': 'IO.puts(String.trim(IO.gets("")))',
    'd': 'import std.stdio; void main(){write(readln());}',
}


class Command(BaseCommand):
    help = 'Run one synthetic stdin/stdout check per selected language using the ranked engine.'

    def add_arguments(self, parser):
        parser.add_argument('codes', nargs='*')

    def handle(self, *args, **options):
        codes = options['codes'] or list(CATALOG)
        if set(codes) - CATALOG.keys():
            raise CommandError('Choose from ' + ', '.join(CATALOG))
        problem = SimpleNamespace(pk=None, time_limit_ms=3000, memory_limit_mb=256)
        cases = [dict(id=1, input_data='42\n', expected_output='42', marks=1, is_public=True)]
        passed = 0
        for code in codes:
            engine = grading.route(code, problem, True)
            result = 'No ranked engine configured'
            if engine in ('local', 'judge0'):
                try:
                    rows, _ = grading.evaluate(engine, problem, code, PROGRAMS[code], cases)
                    result = rows[0]['verdict']
                except judge.JudgeUnavailable:
                    result = 'Judge unavailable'
            passed += result == 'ACCEPTED'
            self.stdout.write(f'{code:12} {engine:12} {result}')
        summary = f'{passed}/{len(codes)} passed'
        if passed != len(codes):
            raise CommandError(summary)
        self.stdout.write(self.style.SUCCESS(summary))
