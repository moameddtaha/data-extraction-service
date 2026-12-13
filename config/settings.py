"""Django settings for the Data Extraction Service.

All environment-specific values are read from environment variables (or a local
``.env`` file). See ``.env.example`` for the full list.
"""

from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env(
    DEBUG=(bool, False),
    ALLOWED_HOSTS=(list, ["localhost", "127.0.0.1"]),
    CSRF_TRUSTED_ORIGINS=(list, []),
    SERVICE_API_KEY=(str, ""),
    EXTRACTION_RUN_MODE=(str, "thread"),
    EXTRACTION_MAX_WORKERS=(int, 4),
    EXTRACTION_DEFAULT_PROVIDER=(str, "hubspot"),
    EXTRACTION_VALIDATE_TOKEN_ON_START=(bool, True),
    EXTRACTION_PAGE_SIZE=(int, 100),
    EXTRACTION_MAX_RETRIES=(int, 5),
    EXTRACTION_BACKOFF_SECONDS=(float, 1.0),
    EXTRACTION_REQUEST_TIMEOUT=(float, 15.0),
    HUBSPOT_API_BASE_URL=(str, "https://api.hubapi.com"),
    MOCK_PROVIDER_RECORD_COUNT=(int, 250),
    THROTTLE_ANON_RATE=(str, "120/min"),
    THROTTLE_SCAN_START_RATE=(str, "10/min"),
    LOG_LEVEL=(str, "INFO"),
)

environ.Env.read_env(BASE_DIR / ".env", overwrite=False)

SECRET_KEY = env("DJANGO_SECRET_KEY")
DEBUG = env("DEBUG")
ALLOWED_HOSTS = env("ALLOWED_HOSTS")
CSRF_TRUSTED_ORIGINS = env("CSRF_TRUSTED_ORIGINS")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "django_filters",
    "drf_spectacular",
    "extraction",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# Database: SQLite by default, any DATABASE_URL (e.g. PostgreSQL) in production.
DATABASES = {"default": env.db("DATABASE_URL", default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}")}
if DATABASES["default"]["ENGINE"] == "django.db.backends.sqlite3":
    # Background workers write concurrently; wait for locks instead of failing fast.
    DATABASES["default"].setdefault("OPTIONS", {})["timeout"] = 20

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Security headers that are safe to enable everywhere; HTTPS-only flags in production.
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# --- Django REST framework -------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": ["extraction.permissions.HasServiceAPIKey"],
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_PAGINATION_CLASS": "extraction.pagination.StandardLimitOffsetPagination",
    "PAGE_SIZE": 50,
    "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.AnonRateThrottle"],
    "DEFAULT_THROTTLE_RATES": {
        "anon": env("THROTTLE_ANON_RATE"),
        "scan_start": env("THROTTLE_SCAN_START_RATE"),
    },
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "EXCEPTION_HANDLER": "extraction.exceptions.api_exception_handler",
    "UNAUTHENTICATED_USER": None,
}
if DEBUG:
    REST_FRAMEWORK["DEFAULT_RENDERER_CLASSES"].append(
        "rest_framework.renderers.BrowsableAPIRenderer"
    )

SPECTACULAR_SETTINGS = {
    "TITLE": "Data Extraction Service API",
    "DESCRIPTION": (
        "Asynchronous service that extracts contact records (email, first name, last name, "
        "provider ID) from a third-party provider. Start a scan, poll its status, page through "
        "the results, then cancel or remove the job."
    ),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "APPEND_COMPONENTS": {
        "securitySchemes": {
            "ApiKeyAuth": {"type": "apiKey", "in": "header", "name": "X-API-Key"},
        }
    },
    "SECURITY": [{"ApiKeyAuth": []}],
}

# --- Extraction service ----------------------------------------------------
# Optional shared secret protecting this API. Empty disables the check (local dev).
SERVICE_API_KEY = env("SERVICE_API_KEY")

EXTRACTION = {
    # "thread": background thread pool (default); "sync": run inline (tests/debugging).
    "RUN_MODE": env("EXTRACTION_RUN_MODE"),
    "MAX_WORKERS": env("EXTRACTION_MAX_WORKERS"),
    "DEFAULT_PROVIDER": env("EXTRACTION_DEFAULT_PROVIDER"),
    "VALIDATE_TOKEN_ON_START": env("EXTRACTION_VALIDATE_TOKEN_ON_START"),
    "PAGE_SIZE": env("EXTRACTION_PAGE_SIZE"),
    "MAX_RETRIES": env("EXTRACTION_MAX_RETRIES"),
    "BACKOFF_SECONDS": env("EXTRACTION_BACKOFF_SECONDS"),
    "REQUEST_TIMEOUT": env("EXTRACTION_REQUEST_TIMEOUT"),
    "PROVIDERS": {
        "hubspot": "extraction.providers.hubspot.HubSpotProvider",
        "mock": "extraction.providers.mock.MockProvider",
    },
    "HUBSPOT_API_BASE_URL": env("HUBSPOT_API_BASE_URL"),
    "MOCK_PROVIDER_RECORD_COUNT": env("MOCK_PROVIDER_RECORD_COUNT"),
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "standard"},
    },
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL")},
    "loggers": {
        "django.db.backends": {"level": "WARNING"},
    },
}
