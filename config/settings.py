"""Configuração. Sem ITBI_PRODUCAO, roda local com SQLite e anexos em dados/."""
import os
import sys
from pathlib import Path

from django.core.management.utils import get_random_secret_key
from django.utils.csp import CSP

BASE_DIR = Path(__file__).resolve().parent.parent
DADOS = BASE_DIR / "dados"
DADOS.mkdir(exist_ok=True)

PRODUCAO = os.environ.get("ITBI_PRODUCAO") == "1"
DEBUG = not PRODUCAO


def _chave_local():
    arquivo = DADOS / "chave-local.txt"
    if not arquivo.exists():
        arquivo.write_text(get_random_secret_key(), encoding="utf-8")
    return arquivo.read_text(encoding="utf-8").strip()


# Em produção, falta de variável derruba a subida, em vez de cair num padrão.
SECRET_KEY = os.environ["ITBI_SECRET_KEY"] if PRODUCAO else _chave_local()
ALLOWED_HOSTS = (
    os.environ["ITBI_HOSTS"].split(",") if PRODUCAO else ["127.0.0.1", "localhost"]
)

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "guias",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # Toda página exige login; só fica aberta a que se declarar pública.
    "django.contrib.auth.middleware.LoginRequiredMiddleware",
    "guias.middleware.TrocaDeSenha",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DADOS / "itbi.sqlite3",
        # IMMEDIATE: quem abre a transação já segura a escrita. É o que faz a
        # leitura da etapa e a mudança dela serem uma coisa só (ver fluxo.py).
        "OPTIONS": {"transaction_mode": "IMMEDIATE", "timeout": 20},
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Fora de qualquer pasta servida: anexo só sai pela view que confere o login.
MEDIA_ROOT = DADOS / "anexos"
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "dados" / "static"

AUTH_USER_MODEL = "guias.Usuario"
LOGIN_URL = "entrar"
LOGIN_REDIRECT_URL = "lista"
LOGOUT_REDIRECT_URL = "entrar"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Um expediente. Não renova sozinha: a lista se atualiza a cada 30 s e manteria
# aberta para sempre a sessão de um computador esquecido.
SESSION_COOKIE_AGE = 10 * 60 * 60
SESSION_EXPIRE_AT_BROWSER_CLOSE = True

LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Sao_Paulo"
USE_I18N = True
USE_TZ = True
USE_THOUSAND_SEPARATOR = True

SECURE_CSP = {
    "default-src": [CSP.SELF],
    "object-src": [CSP.NONE],
    "base-uri": [CSP.NONE],
    "form-action": [CSP.SELF],
    "frame-ancestors": [CSP.NONE],
}
X_FRAME_OPTIONS = "DENY"

if PRODUCAO:
    CSRF_TRUSTED_ORIGINS = [f"https://{h}" for h in ALLOWED_HOSTS]
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 30

if "test" in sys.argv:
    # O hash de verdade é lento de propósito; no teste só atrasaria.
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
