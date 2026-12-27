"""Build-X language codes, display labels and default Judge0 CE IDs."""
# Keep the original model choices for historical submissions and migrations.
_HISTORY = {
    'python': ('Python 3', 71),
    'cpp': ('C++', 54),
    'c': ('C', 50),
    'java': ('Java', 62),
    'csharp': ('C#', 51),
    'javascript': ('JavaScript', 63),
    'typescript': ('TypeScript', 74),
    'go': ('Go', 60),
    'rust': ('Rust', 73),
    'kotlin': ('Kotlin', 78),
    'ruby': ('Ruby', 72),
    'php': ('PHP', 68),
    'swift': ('Swift', 83),
    'scala': ('Scala', 81),
    'bash': ('Bash', 46),
    'perl': ('Perl', 85),
    'lua': ('Lua', 64),
    'haskell': ('Haskell', 61),
    'r': ('R', 80),
    'pascal': ('Pascal', 67),
    'fortran': ('Fortran', 59),
    'ocaml': ('OCaml', 65),
    'elixir': ('Elixir', 57),
    'd': ('D', 56),
}
CHOICES = tuple((key, label) for key, (label, _) in _HISTORY.items())
CATALOG = {k: v for k, v in _HISTORY.items() if k != 'kotlin'}
ACTIVE_CHOICES = tuple((k, label) for k, label in CHOICES if k in CATALOG)
ALL_CODES = ','.join(CATALOG)
