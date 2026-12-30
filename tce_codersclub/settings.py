"""
Django settings for tce_codersclub project.

Modernized for Django 4.2+ / Python 3.11+.
"""

import os
from pathlib import Path
from dotenv import load_dotenv
from machina import MACHINA_MAIN_STATIC_DIR, MACHINA_MAIN_TEMPLATE_DIR

# Build paths inside the project: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# Load environment variables from .env file if present
load_dotenv(BASE_DIR / '.env')

MACHINA_BASE_TEMPLATE_NAME = 'forum_base.html'

# Security settings
SECRET_KEY = os.environ.get(
    'SECRET_KEY',
    'django-insecure-tce-codersclub-dev-modernized-key-2026'
)

DEBUG = os.environ.get('DEBUG', 'True').lower() in ('true', '1', 'yes')

ALLOWED_HOSTS_ENV = os.environ.get('ALLOWED_HOSTS', '127.0.0.1,localhost,testserver')
ALLOWED_HOSTS = [h.strip() for h in ALLOWED_HOSTS_ENV.split(',') if h.strip()]

LOGIN_URL = '/sign-in/'
LOGIN_REDIRECT_URL = '/dashboard/'
LOGOUT_REDIRECT_URL = '/'

# Application definition
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'crispy_forms',
    'crispy_bootstrap5',
    'import_export',
    'ckeditor',
    'registration.apps.RegistrationConfig',
    'event',
    # Machina dependencies
    'mptt',
    'haystack',
    'widget_tweaks',
    # Machina apps
    'machina',
    'machina.apps.forum',
    'machina.apps.forum_conversation',
    'machina.apps.forum_conversation.forum_attachments',
    'machina.apps.forum_conversation.forum_polls',
    'machina.apps.forum_feeds',
    'machina.apps.forum_moderation',
    'machina.apps.forum_search',
    'machina.apps.forum_tracking',
    'machina.apps.forum_member',
    'machina.apps.forum_permission',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'machina.apps.forum_permission.middleware.ForumPermissionMiddleware',
]

ROOT_URLCONF = 'tce_codersclub.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [
            BASE_DIR / 'registration' / 'templates',
            MACHINA_MAIN_TEMPLATE_DIR,
        ],
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                # Machina
                'machina.core.context_processors.metadata',
            ],
            'loaders': [
                'django.template.loaders.filesystem.Loader',
                'django.template.loaders.app_directories.Loader',
            ]
        },
    },
]

WSGI_APPLICATION = 'tce_codersclub.wsgi.application'

# Database
# Default to SQLite for local development; supports DATABASE_URL if configured
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': BASE_DIR / 'db.sqlite3',
    }
}

# Optional PostgreSQL configuration if DATABASE_URL is set
if os.environ.get('DATABASE_URL'):
    import urllib.parse
    url = urllib.parse.urlparse(os.environ['DATABASE_URL'])
    DATABASES['default'] = {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': url.path[1:],
        'USER': url.username,
        'PASSWORD': url.password,
        'HOST': url.hostname,
        'PORT': url.port or 5432,
    }

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
        'OPTIONS': {'min_length': 8},
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

AUTHENTICATION_BACKENDS = (
    'tce_codersclub.backends.CaseInsensitiveModelBackend',
    'django.contrib.auth.backends.ModelBackend',
)

# Internationalization
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Asia/Kolkata'
USE_I18N = True
USE_TZ = True

# Cross-platform cache configuration
CACHE_DIR = BASE_DIR / 'cache'
os.makedirs(CACHE_DIR, exist_ok=True)

CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
    },
    'machina_attachments': {
        'BACKEND': 'django.core.cache.backends.filebased.FileBasedCache',
        'LOCATION': str(CACHE_DIR),
    },
}

HAYSTACK_CONNECTIONS = {
    'default': {
        'ENGINE': 'haystack.backends.simple_backend.SimpleEngine',
    },
}

MACHINA_FORUM_NAME = "Algo Geeks Club"

# Static files (CSS, JavaScript, Images)
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = (
    MACHINA_MAIN_STATIC_DIR,
)

# Media files
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'
os.makedirs(MEDIA_ROOT, exist_ok=True)

# Crispy Forms
CRISPY_ALLOWED_TEMPLATE_PACKS = "bootstrap5"
CRISPY_TEMPLATE_PACK = 'bootstrap5'

# Email settings
EMAIL_BACKEND = os.environ.get(
    'EMAIL_BACKEND',
    'django.core.mail.backends.console.EmailBackend' if DEBUG else 'django.core.mail.backends.smtp.EmailBackend'
)
EMAIL_HOST = os.environ.get('EMAIL_HOST', 'smtp.gmail.com')
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', '587'))
EMAIL_USE_TLS = os.environ.get('EMAIL_USE_TLS', 'True').lower() in ('true', '1')
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '')
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', 'Algo Geeks Club <noreply@student.tce.edu>')

# College email domain validation (comma-separated domains)
COLLEGE_EMAIL_DOMAINS = [
    d.strip().lower() for d in os.environ.get('COLLEGE_EMAIL_DOMAINS', 'student.tce.edu,tce.edu').split(',') if d.strip()
]

# Contest problem test case limits and on-disk storage directory
PROBLEMS_ROOT = Path(os.environ.get('PROBLEMS_ROOT', str(BASE_DIR / 'problems')))
MAX_TEST_CASES_PER_PROBLEM = int(os.environ.get('MAX_TEST_CASES_PER_PROBLEM', '10'))
MAX_PUBLIC_TEST_CASES_PER_PROBLEM = int(os.environ.get('MAX_PUBLIC_TEST_CASES_PER_PROBLEM', '3'))
MAX_HIDDEN_TEST_CASES_PER_PROBLEM = int(os.environ.get('MAX_HIDDEN_TEST_CASES_PER_PROBLEM', '7'))

# Default primary key field type
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Optional isolated Judge0 deployment for internal contests
JUDGE_URL = os.getenv('JUDGE_URL', '')
JUDGE_TOKEN = os.getenv('JUDGE_TOKEN', '')
from event.languages import CATALOG
JUDGE_LANGUAGES = {key: int(os.getenv('JUDGE_' + key.upper(), default))
                   for key, (_, default) in CATALOG.items()}

# Private default. Never fall back to sending code or hidden tests to a public provider.
BUILD_X_PYTHON_ENGINE = os.getenv('BUILD_X_PYTHON_ENGINE', 'local').strip().lower()
BUILD_X_LOCAL_COMPILERS = (
    os.getenv('BUILD_X_LOCAL_COMPILERS') == '1'
    if 'BUILD_X_LOCAL_COMPILERS' in os.environ
    else None
)
BUILD_X_TRUST_JUDGE = os.getenv('BUILD_X_TRUST_JUDGE', '0') == '1'
BUILD_X_SLOTS = max(1, min(16, int(os.getenv('BUILD_X_SLOTS', '2'))))
# Persistent submission queue configuration

BUILD_X_ASYNC_SUBMISSIONS = (
    os.getenv('BUILD_X_ASYNC_SUBMISSIONS', '0') == '1'
)

BUILD_X_QUEUE_LIMIT = max(
    1,
    int(os.getenv('BUILD_X_QUEUE_LIMIT', '200'))
)

BUILD_X_QUEUE_USER_LIMIT = max(
    1,
    int(os.getenv('BUILD_X_QUEUE_USER_LIMIT', '1'))
)

BUILD_X_QUEUE_MAX_ATTEMPTS = max(
    1,
    int(os.getenv('BUILD_X_QUEUE_MAX_ATTEMPTS', '3'))
)

BUILD_X_QUEUE_POLL_SECONDS = max(
    0.5,
    float(os.getenv('BUILD_X_QUEUE_POLL_SECONDS', '2'))
)
BUILD_X_QUEUE_LEASE_SECONDS = max(
    1800,
    int(os.getenv('BUILD_X_QUEUE_LEASE_SECONDS', '1800'))
)