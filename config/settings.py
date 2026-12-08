from pathlib import Path
import json
import os
import sys
from django.core.exceptions import ImproperlyConfigured
from dotenv import dotenv_values, load_dotenv

_environment_before_project_dotenv = dict(os.environ)
load_dotenv()


def _optional_positive_int_env(name: str) -> int | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return None
    value = int(raw)
    if value <= 0:
        raise ImproperlyConfigured(f"{name} must be a positive integer when configured.")
    return value

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# Read app-scoped settings without inserting them into os.environ. This keeps
# this app's secrets/configuration separate from all other Django apps.
_social_chatbot_env_path = os.getenv(
    "SOCIAL_MEDIA_CHATBOT_ENV_FILE", ".env.social_media_chatbot"
)
if not Path(_social_chatbot_env_path).is_absolute():
    _social_chatbot_env_path = BASE_DIR / _social_chatbot_env_path
_social_chatbot_values = dotenv_values(_social_chatbot_env_path)


def _social_chatbot_env(name: str) -> str:
    # A real process environment may override the file for deployment, while
    # values from the shared root .env cannot override this app-only file.
    if name in _environment_before_project_dotenv:
        return _environment_before_project_dotenv[name]
    value = _social_chatbot_values.get(name)
    return value if isinstance(value, str) else ""


SOCIAL_MEDIA_CHATBOT_ENCRYPTION_KEY = _social_chatbot_env(
    "SOCIAL_MEDIA_CHATBOT_ENCRYPTION_KEY"
)
SOCIAL_MEDIA_CHATBOT_MAIN_LLM_API_KEY = _social_chatbot_env(
    "SOCIAL_MEDIA_CHATBOT_MAIN_LLM_API_KEY"
)
SOCIAL_MEDIA_CHATBOT_MAIN_LLM_BASE_URL = _social_chatbot_env(
    "SOCIAL_MEDIA_CHATBOT_MAIN_LLM_BASE_URL"
).rstrip("/")
SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODEL = _social_chatbot_env(
    "SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODEL"
)
SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODEL_2 = _social_chatbot_env(
    "SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODEL_2"
)
SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODEL_3 = _social_chatbot_env(
    "SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODEL_3"
)
SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODELS = tuple(dict.fromkeys(
    model.strip()
    for model in (
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODEL,
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODEL_2,
        SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODEL_3,
    )
    if model.strip()
))

# The unprefixed legacy LLM settings are retained as the final Groq fallback.
SOCIAL_MEDIA_CHATBOT_LLM_API_KEY = _social_chatbot_env(
    "SOCIAL_MEDIA_CHATBOT_LLM_API_KEY"
)
SOCIAL_MEDIA_CHATBOT_LLM_BASE_URL = _social_chatbot_env(
    "SOCIAL_MEDIA_CHATBOT_LLM_BASE_URL"
).rstrip("/")
SOCIAL_MEDIA_CHATBOT_LLM_MODEL = _social_chatbot_env(
    "SOCIAL_MEDIA_CHATBOT_LLM_MODEL"
)
SOCIAL_MEDIA_CHATBOT_LLM_REQUEST_TIMEOUT_SECONDS = int(
    _social_chatbot_env("SOCIAL_MEDIA_CHATBOT_LLM_REQUEST_TIMEOUT_SECONDS") or "45"
)
if SOCIAL_MEDIA_CHATBOT_LLM_REQUEST_TIMEOUT_SECONDS <= 0:
    raise ImproperlyConfigured(
        "SOCIAL_MEDIA_CHATBOT_LLM_REQUEST_TIMEOUT_SECONDS must be positive."
    )
SOCIAL_MEDIA_CHATBOT_MAIN_LLM_CONFIGURED = bool(
    SOCIAL_MEDIA_CHATBOT_MAIN_LLM_API_KEY
    and SOCIAL_MEDIA_CHATBOT_MAIN_LLM_BASE_URL
    and SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODELS
)
SOCIAL_MEDIA_CHATBOT_LLM_FALLBACK_CONFIGURED = bool(
    SOCIAL_MEDIA_CHATBOT_LLM_API_KEY
    and SOCIAL_MEDIA_CHATBOT_LLM_BASE_URL
    and SOCIAL_MEDIA_CHATBOT_LLM_MODEL
)
SOCIAL_MEDIA_CHATBOT_DEFAULT_MODEL = (
    SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODEL or SOCIAL_MEDIA_CHATBOT_LLM_MODEL
)
SOCIAL_MEDIA_CHATBOT_DEFAULT_BASE_URL = (
    SOCIAL_MEDIA_CHATBOT_MAIN_LLM_BASE_URL or SOCIAL_MEDIA_CHATBOT_LLM_BASE_URL
)
SOCIAL_MEDIA_CHATBOT_EVOLUTION_BASE_URL = _social_chatbot_env(
    "SOCIAL_MEDIA_CHATBOT_EVOLUTION_BASE_URL"
).rstrip("/")
SOCIAL_MEDIA_CHATBOT_EVOLUTION_API_KEY = _social_chatbot_env(
    "SOCIAL_MEDIA_CHATBOT_EVOLUTION_API_KEY"
)
SOCIAL_MEDIA_CHATBOT_PUBLIC_BASE_URL = _social_chatbot_env(
    "SOCIAL_MEDIA_CHATBOT_PUBLIC_BASE_URL"
).rstrip("/")
SOCIAL_MEDIA_CHATBOT_BUSINESS_DISCOVERY_BASE_URL = _social_chatbot_env(
    "SOCIAL_MEDIA_CHATBOT_BUSINESS_DISCOVERY_BASE_URL"
).rstrip("/")
SOCIAL_MEDIA_CHATBOT_BUSINESS_DISCOVERY_API_KEY = _social_chatbot_env(
    "SOCIAL_MEDIA_CHATBOT_BUSINESS_DISCOVERY_API_KEY"
)
SOCIAL_MEDIA_CHATBOT_EMBEDDING_MODEL = (
    _social_chatbot_env("SOCIAL_MEDIA_CHATBOT_EMBEDDING_MODEL")
    or "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
)
SOCIAL_MEDIA_CHATBOT_EMBEDDING_BASE_URL = (
    _social_chatbot_env("SOCIAL_MEDIA_CHATBOT_EMBEDDING_BASE_URL")
    or "http://127.0.0.1:8092"
).rstrip("/")
SOCIAL_MEDIA_CHATBOT_LOCAL_EMBEDDING_MODEL_PATH = (
    _social_chatbot_env("SOCIAL_MEDIA_CHATBOT_LOCAL_EMBEDDING_MODEL_PATH")
    or "/var/cache/tejrun-embeddings/model"
)
SOCIAL_MEDIA_CHATBOT_RAG_TOP_K = int(
    _social_chatbot_env("SOCIAL_MEDIA_CHATBOT_RAG_TOP_K") or "5"
)
SOCIAL_MEDIA_CHATBOT_MAX_RAG_CHUNKS = max(
    100,
    int(_social_chatbot_env("SOCIAL_MEDIA_CHATBOT_MAX_RAG_CHUNKS") or "5000"),
)


# Quick-start development settings - unsuitable for production
# See https://docs.djangoproject.com/en/6.1/howto/deployment/checklist/

# A deployment must explicitly provide a strong secret. Tests receive an
# isolated ephemeral key so they never weaken production configuration.
_provided_secret = os.getenv("DJANGO_SECRET_KEY", "")
if not _provided_secret:
    if "test" in sys.argv:
        SECRET_KEY = "test-only-article-agent-secret-key-not-for-production-123456789"
    else:
        raise ImproperlyConfigured(
            "DJANGO_SECRET_KEY must be set to a strong secret outside tests."
        )
else:
    SECRET_KEY = _provided_secret

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = os.getenv("DEBUG", "False").lower() == "true"


# Application definition

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.postgres",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "corsheaders",
    "apps.agents",
    "apps.social_media_chatbot",
    "apps.dashboard",
    "apps.article_agent",
]

REST_FRAMEWORK = {
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
}

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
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


# Database
# https://docs.djangoproject.com/en/6.1/ref/settings/#databases

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.getenv("DB_NAME"),
        "USER": os.getenv("DB_USER"),
        "PASSWORD": os.getenv("DB_PASSWORD"),
        "HOST": os.getenv("DB_HOST"),
        "PORT": os.getenv("DB_PORT"),
    }
}


# Password validation
# https://docs.djangoproject.com/en/6.1/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]


# Internationalization
# https://docs.djangoproject.com/en/6.1/topics/i18n/

LANGUAGE_CODE = "en-us"

TIME_ZONE = "UTC"

USE_I18N = True

USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/6.1/howto/static-files/

STATIC_URL = "/static/"
STATIC_ROOT = "/var/www/tejrun/static"

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

# Article generation is deliberately delegated to Celery. Redis is only a
# broker/result backend; PostgreSQL and file storage remain the durable source.
REDIS_URL = os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0")
CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", REDIS_URL)
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", REDIS_URL)
CELERY_TASK_DEFAULT_QUEUE = "default"
CELERY_TASK_ROUTES = {
    "apps.article_agent.tasks.generate_article_task": {"queue": "article_generation"},
    "social_media_chatbot.process_evolution_message": {"queue": "social_chatbot"},
    "social_media_chatbot.prepare_chatbot_knowledge": {"queue": "social_chatbot"},
    "social_media_chatbot.cancel_site_crawl": {"queue": "social_chatbot"},
}
ARTICLE_AGENT_TASK_TIME_LIMIT = int(
    os.getenv("ARTICLE_AGENT_TASK_TIME_LIMIT", "87300")
)
ARTICLE_AGENT_TASK_SOFT_TIME_LIMIT = int(
    os.getenv("ARTICLE_AGENT_TASK_SOFT_TIME_LIMIT", "86400")
)
if (
    ARTICLE_AGENT_TASK_SOFT_TIME_LIMIT <= 0
    or ARTICLE_AGENT_TASK_TIME_LIMIT <= ARTICLE_AGENT_TASK_SOFT_TIME_LIMIT
):
    raise ImproperlyConfigured(
        "ARTICLE_AGENT_TASK_TIME_LIMIT must be greater than the positive "
        "ARTICLE_AGENT_TASK_SOFT_TIME_LIMIT."
    )
CELERY_TASK_TIME_LIMIT = ARTICLE_AGENT_TASK_TIME_LIMIT
CELERY_TASK_SOFT_TIME_LIMIT = ARTICLE_AGENT_TASK_SOFT_TIME_LIMIT
ARTICLE_AGENT_MAX_RETRIES = int(os.getenv("ARTICLE_AGENT_MAX_RETRIES", "5"))
ARTICLE_AGENT_RETRY_BACKOFF_SECONDS = int(
    os.getenv("ARTICLE_AGENT_RETRY_BACKOFF_SECONDS", "60")
)
ARTICLE_AGENT_SOFT_TIME_LIMIT_MAX_RETRIES = int(
    os.getenv("ARTICLE_AGENT_SOFT_TIME_LIMIT_MAX_RETRIES", "10")
)
ARTICLE_AGENT_SOFT_TIME_LIMIT_RETRY_DELAY_SECONDS = int(
    os.getenv("ARTICLE_AGENT_SOFT_TIME_LIMIT_RETRY_DELAY_SECONDS", "60")
)
if (
    ARTICLE_AGENT_SOFT_TIME_LIMIT_MAX_RETRIES < 0
    or ARTICLE_AGENT_SOFT_TIME_LIMIT_RETRY_DELAY_SECONDS < 1
):
    raise ImproperlyConfigured(
        "ARTICLE_AGENT_SOFT_TIME_LIMIT_MAX_RETRIES must be non-negative and "
        "ARTICLE_AGENT_SOFT_TIME_LIMIT_RETRY_DELAY_SECONDS must be positive."
    )
ARTICLE_AGENT_MAX_WORD_COUNT = int(os.getenv("ARTICLE_AGENT_MAX_WORD_COUNT", "10000"))
if not 100 <= ARTICLE_AGENT_MAX_WORD_COUNT <= 10_000:
    raise ImproperlyConfigured(
        "ARTICLE_AGENT_MAX_WORD_COUNT must be between 100 and 10000."
    )
ARTICLE_AGENT_MAX_HEADINGS = int(os.getenv("ARTICLE_AGENT_MAX_HEADINGS", "10"))
ARTICLE_AGENT_MAX_HEADING_LENGTH = int(
    os.getenv("ARTICLE_AGENT_MAX_HEADING_LENGTH", "255")
)
ARTICLE_AGENT_MAX_KEYWORDS = int(os.getenv("ARTICLE_AGENT_MAX_KEYWORDS", "20"))
ARTICLE_AGENT_MAX_KEYWORD_LENGTH = int(
    os.getenv("ARTICLE_AGENT_MAX_KEYWORD_LENGTH", "120")
)
ARTICLE_AGENT_MAX_SECTION_REVISIONS = int(
    os.getenv("ARTICLE_AGENT_MAX_SECTION_REVISIONS", "2")
)
ARTICLE_AGENT_WORD_COUNT_TOLERANCE = float(
    os.getenv("ARTICLE_AGENT_WORD_COUNT_TOLERANCE", "0.20")
)
ARTICLE_AGENT_LLM_TIMEOUT_SECONDS = int(
    os.getenv("ARTICLE_AGENT_LLM_TIMEOUT_SECONDS", "3600")
)
ARTICLE_AGENT_LLM_MAX_OUTPUT_TOKENS = int(
    os.getenv("ARTICLE_AGENT_LLM_MAX_OUTPUT_TOKENS", "120000")
)
ARTICLE_AGENT_DRAFT_WORD_COUNT_FACTOR = float(
    os.getenv("ARTICLE_AGENT_DRAFT_WORD_COUNT_FACTOR", "2.0")
)
if not 1.0 <= ARTICLE_AGENT_DRAFT_WORD_COUNT_FACTOR <= 3.0:
    raise ImproperlyConfigured(
        "ARTICLE_AGENT_DRAFT_WORD_COUNT_FACTOR must be between 1.0 and 3.0."
    )
# This is a hard request-size guard, not a rate-limit setting. It must match
# the model configured for the Article Agent.
ARTICLE_AGENT_LLM_CONTEXT_WINDOW_TOKENS = int(
    os.getenv("ARTICLE_AGENT_LLM_CONTEXT_WINDOW_TOKENS", "1000000")
)
ARTICLE_AGENT_LLM_CONTEXT_SAFETY_TOKENS = int(
    os.getenv("ARTICLE_AGENT_LLM_CONTEXT_SAFETY_TOKENS", "256")
)
ARTICLE_AGENT_LLM_PROMPT_OVERHEAD_TOKENS = int(
    os.getenv("ARTICLE_AGENT_LLM_PROMPT_OVERHEAD_TOKENS", "512")
)
ARTICLE_AGENT_LLM_REVIEW_MAX_OUTPUT_TOKENS = int(
    os.getenv("ARTICLE_AGENT_LLM_REVIEW_MAX_OUTPUT_TOKENS", "1024")
)
ARTICLE_AGENT_SPECIALIST_REVIEW_MAX_OUTPUT_TOKENS = int(
    os.getenv("ARTICLE_AGENT_SPECIALIST_REVIEW_MAX_OUTPUT_TOKENS", "700")
)
ARTICLE_AGENT_SPECIALIST_REVIEW_MAX_FINDINGS = int(
    os.getenv("ARTICLE_AGENT_SPECIALIST_REVIEW_MAX_FINDINGS", "3")
)
ARTICLE_AGENT_SPECIALIST_REVIEW_ROLES = tuple(
    value.strip() for value in os.getenv(
        "ARTICLE_AGENT_SPECIALIST_REVIEW_ROLES",
        "seo,persian_editor,article_writer,industrial_electrical,electrician,solar",
    ).split(",") if value.strip()
)
ARTICLE_AGENT_METADATA_MAX_OUTPUT_TOKENS = int(
    os.getenv("ARTICLE_AGENT_METADATA_MAX_OUTPUT_TOKENS", "256")
)
ARTICLE_AGENT_META_TITLE_MAX_LENGTH = int(
    os.getenv("ARTICLE_AGENT_META_TITLE_MAX_LENGTH", "60")
)
ARTICLE_AGENT_META_DESCRIPTION_MAX_LENGTH = int(
    os.getenv("ARTICLE_AGENT_META_DESCRIPTION_MAX_LENGTH", "160")
)
ARTICLE_AGENT_EMPTY_RESPONSE_RETRIES = int(
    os.getenv("ARTICLE_AGENT_EMPTY_RESPONSE_RETRIES", "1")
)
ARTICLE_AGENT_OUTPUT_TOKENS_PER_WORD = float(
    os.getenv("ARTICLE_AGENT_OUTPUT_TOKENS_PER_WORD", "7.0")
)
ARTICLE_AGENT_OUTPUT_TOKEN_BUFFER = int(
    os.getenv("ARTICLE_AGENT_OUTPUT_TOKEN_BUFFER", "3000")
)
ARTICLE_AGENT_MAX_BUDGET_REPAIRS = int(
    os.getenv("ARTICLE_AGENT_MAX_BUDGET_REPAIRS", "3")
)
if ARTICLE_AGENT_LLM_MAX_OUTPUT_TOKENS < 256 or ARTICLE_AGENT_LLM_REVIEW_MAX_OUTPUT_TOKENS < 64:
    raise ImproperlyConfigured(
        "Article Agent LLM output limits are too small."
    )
if (
    ARTICLE_AGENT_SPECIALIST_REVIEW_MAX_OUTPUT_TOKENS < 64
    or ARTICLE_AGENT_METADATA_MAX_OUTPUT_TOKENS < 64
    or ARTICLE_AGENT_SPECIALIST_REVIEW_MAX_FINDINGS < 1
    or ARTICLE_AGENT_META_TITLE_MAX_LENGTH < 10
    or ARTICLE_AGENT_META_DESCRIPTION_MAX_LENGTH < 20
):
    raise ImproperlyConfigured("Article Agent specialist-review or metadata settings are invalid.")
if (
    ARTICLE_AGENT_LLM_CONTEXT_WINDOW_TOKENS < 1024
    or ARTICLE_AGENT_LLM_CONTEXT_SAFETY_TOKENS < 0
    or ARTICLE_AGENT_LLM_PROMPT_OVERHEAD_TOKENS < 0
    or ARTICLE_AGENT_LLM_CONTEXT_SAFETY_TOKENS
    + ARTICLE_AGENT_LLM_PROMPT_OVERHEAD_TOKENS >= ARTICLE_AGENT_LLM_CONTEXT_WINDOW_TOKENS
):
    raise ImproperlyConfigured("Article Agent context-window settings are invalid.")
if ARTICLE_AGENT_OUTPUT_TOKENS_PER_WORD < 1 or ARTICLE_AGENT_OUTPUT_TOKEN_BUFFER < 0:
    raise ImproperlyConfigured("Article Agent output-token estimation settings are invalid.")
if ARTICLE_AGENT_EMPTY_RESPONSE_RETRIES < 0 or ARTICLE_AGENT_EMPTY_RESPONSE_RETRIES > 3:
    raise ImproperlyConfigured("ARTICLE_AGENT_EMPTY_RESPONSE_RETRIES must be between 0 and 3.")
if ARTICLE_AGENT_MAX_BUDGET_REPAIRS < 0:
    raise ImproperlyConfigured("ARTICLE_AGENT_MAX_BUDGET_REPAIRS cannot be negative.")
ARTICLE_AGENT_RESEARCH_MODE = os.getenv(
    "ARTICLE_AGENT_RESEARCH_MODE", "disabled"
).lower()
ARTICLE_AGENT_RESEARCH_TIMEOUT_SECONDS = int(
    os.getenv("ARTICLE_AGENT_RESEARCH_TIMEOUT_SECONDS", "20")
)
ARTICLE_AGENT_GROQ_CONCURRENCY = int(os.getenv("ARTICLE_AGENT_GROQ_CONCURRENCY", "4"))
ARTICLE_AGENT_GROQ_REQUESTS_PER_MINUTE = int(
    os.getenv("ARTICLE_AGENT_GROQ_REQUESTS_PER_MINUTE", "30")
)
ARTICLE_AGENT_GROQ_TOKENS_PER_MINUTE = int(
    os.getenv("ARTICLE_AGENT_GROQ_TOKENS_PER_MINUTE", "500000")
)
ARTICLE_AGENT_GROQ_INPUT_TOKENS_PER_MINUTE = _optional_positive_int_env(
    "ARTICLE_AGENT_GROQ_INPUT_TOKENS_PER_MINUTE"
)
ARTICLE_AGENT_GROQ_OUTPUT_TOKENS_PER_MINUTE = _optional_positive_int_env(
    "ARTICLE_AGENT_GROQ_OUTPUT_TOKENS_PER_MINUTE"
)
ARTICLE_AGENT_GROQ_QUOTA_NAMESPACE = os.getenv(
    "ARTICLE_AGENT_GROQ_QUOTA_NAMESPACE", "default"
).strip()
ARTICLE_AGENT_GROQ_SAFETY_MARGIN = float(
    os.getenv("ARTICLE_AGENT_GROQ_SAFETY_MARGIN", "0.90")
)
ARTICLE_AGENT_GROQ_LEASE_SECONDS = int(
    os.getenv("ARTICLE_AGENT_GROQ_LEASE_SECONDS", "3660")
)
ARTICLE_AGENT_OPENROUTER_API_KEY = os.getenv(
    "OPENROUTER_NO_LIMIT_LLM_API_KEY", ""
).strip()
ARTICLE_AGENT_OPENROUTER_BASE_URL = os.getenv(
    "OPENROUTER_NO_LIMIT_BASE_URL", ""
).strip().rstrip("/")
ARTICLE_AGENT_OPENROUTER_MODEL = os.getenv(
    "OPENROUTER_NO_LIMIT_MODEL", ""
).strip()
_article_agent_openrouter_config = (
    ARTICLE_AGENT_OPENROUTER_API_KEY,
    ARTICLE_AGENT_OPENROUTER_BASE_URL,
    ARTICLE_AGENT_OPENROUTER_MODEL,
)
if any(_article_agent_openrouter_config) and not all(_article_agent_openrouter_config):
    raise ImproperlyConfigured(
        "Set OPENROUTER_NO_LIMIT_LLM_API_KEY, OPENROUTER_NO_LIMIT_BASE_URL, "
        "and OPENROUTER_NO_LIMIT_MODEL together."
    )
ARTICLE_AGENT_OPENROUTER_ENABLED = all(_article_agent_openrouter_config)
ARTICLE_AGENT_LLM_BASE_URL = (
    ARTICLE_AGENT_OPENROUTER_BASE_URL
    if ARTICLE_AGENT_OPENROUTER_ENABLED
    else os.getenv("LLM_BASE_URL", "").strip().rstrip("/")
)
ARTICLE_AGENT_PRIMARY_MODEL = (
    ARTICLE_AGENT_OPENROUTER_MODEL
    if ARTICLE_AGENT_OPENROUTER_ENABLED
    else os.getenv("ARTICLE_AGENT_PRIMARY_MODEL", os.getenv("LLM_MODEL", "")).strip()
)
ARTICLE_AGENT_FALLBACK_MODELS = tuple(
    model.strip() for model in os.getenv("ARTICLE_AGENT_FALLBACK_MODELS", "").split(",")
    if model.strip()
)
ARTICLE_AGENT_REVIEW_MODEL = os.getenv("ARTICLE_AGENT_REVIEW_MODEL", "").strip()
ARTICLE_AGENT_FALLBACK_ON_PROVIDER_429 = os.getenv(
    "ARTICLE_AGENT_FALLBACK_ON_PROVIDER_429", "false"
).lower() == "true"
ARTICLE_AGENT_ENABLE_SECONDARY_API_KEY_FALLBACK = os.getenv(
    "ARTICLE_AGENT_ENABLE_SECONDARY_API_KEY_FALLBACK", "false"
).lower() == "true"
ARTICLE_AGENT_API_KEY_SLOTS = int(
    os.getenv("ARTICLE_AGENT_API_KEY_SLOTS", "5")
)
ARTICLE_AGENT_FALLBACK_ON_TRANSIENT_FAILURES = os.getenv(
    "ARTICLE_AGENT_FALLBACK_ON_TRANSIENT_FAILURES", "false"
).lower() == "true"
try:
    ARTICLE_AGENT_GROQ_MODEL_LIMITS = json.loads(
        os.getenv("ARTICLE_AGENT_GROQ_MODEL_LIMITS", "{}")
    )
except json.JSONDecodeError as error:
    raise ImproperlyConfigured("ARTICLE_AGENT_GROQ_MODEL_LIMITS must be valid JSON.") from error
if not isinstance(ARTICLE_AGENT_GROQ_MODEL_LIMITS, dict):
    raise ImproperlyConfigured("ARTICLE_AGENT_GROQ_MODEL_LIMITS must be a JSON object.")
if not ARTICLE_AGENT_PRIMARY_MODEL:
    raise ImproperlyConfigured("ARTICLE_AGENT_PRIMARY_MODEL or LLM_MODEL must be configured.")
if not ARTICLE_AGENT_GROQ_QUOTA_NAMESPACE:
    raise ImproperlyConfigured("ARTICLE_AGENT_GROQ_QUOTA_NAMESPACE must not be empty.")
if not 0 < ARTICLE_AGENT_GROQ_SAFETY_MARGIN <= 1:
    raise ImproperlyConfigured("ARTICLE_AGENT_GROQ_SAFETY_MARGIN must be in (0, 1].")
if ARTICLE_AGENT_GROQ_LEASE_SECONDS < ARTICLE_AGENT_LLM_TIMEOUT_SECONDS:
    raise ImproperlyConfigured(
        "ARTICLE_AGENT_GROQ_LEASE_SECONDS must cover ARTICLE_AGENT_LLM_TIMEOUT_SECONDS."
    )
if not 1 <= ARTICLE_AGENT_API_KEY_SLOTS <= 20:
    raise ImproperlyConfigured("ARTICLE_AGENT_API_KEY_SLOTS must be between 1 and 20.")


# Email
# https://docs.djangoproject.com/en/6.1/topics/email/#topic-email-configuration

EMAIL_BACKEND = os.getenv(
    "EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend"
)
EMAIL_HOST = os.getenv("EMAIL_HOST", "")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "true").lower() == "true"
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "no-reply@example.invalid")


if DEBUG:
    ALLOWED_HOSTS = [
        "localhost",
        "127.0.0.1",
        "195.248.240.152",
    ]

    CORS_ALLOWED_ORIGINS = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://195.248.240.152:3000",
    ]

    CSRF_TRUSTED_ORIGINS = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://195.248.240.152:3000",
    ]
else:
    ALLOWED_HOSTS = [
        "195.248.240.152",
        # "example.com",
        # "www.example.com",
    ]

    CORS_ALLOWED_ORIGINS = [
        # "https://example.com",
        # "https://www.example.com",
    ]

    CSRF_TRUSTED_ORIGINS = [
        # "https://example.com",
        # "https://www.example.com",
    ]

LOGIN_URL = "/login/"

if not DEBUG and "test" not in sys.argv:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_SSL_REDIRECT = os.getenv("SECURE_SSL_REDIRECT", "True").lower() == "true"
    SECURE_HSTS_SECONDS = int(os.getenv("SECURE_HSTS_SECONDS", "31536000"))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SECURE_REFERRER_POLICY = "same-origin"
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    X_FRAME_OPTIONS = "DENY"
