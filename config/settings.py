"""Configuração.

Na máquina local: SQLite e anexos em dados/. No Vercel: Postgres e Storage do
Supabase, com as variáveis que a integração entre os dois preenche sozinha. No
Vercel sem banco conectado: demonstração, com dados fictícios que se apagam.
"""
import hashlib
import hmac
import os
import sys
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlsplit

from django.core.exceptions import ImproperlyConfigured
from django.core.management.utils import get_random_secret_key
from django.utils.csp import CSP

BASE_DIR = Path(__file__).resolve().parent.parent

# Qualquer sinal de nuvem basta: errar para o lado de "local" ligaria o DEBUG
# num site aberto ao público.
NUVEM = any(v in os.environ for v in ("VERCEL", "POSTGRES_URL", "ITBI_PRODUCAO"))
DEMO = "VERCEL" in os.environ and "POSTGRES_URL" not in os.environ
PRODUCAO = NUVEM and not DEMO
DEBUG = not NUVEM

DADOS = Path(tempfile.gettempdir()) / "itbi" if DEMO else BASE_DIR / "dados"
if not PRODUCAO:
    DADOS.mkdir(exist_ok=True)


def _exige(nome):
    if not os.environ.get(nome):
        raise ImproperlyConfigured(
            f"Falta a variável {nome}. O Supabase está conectado ao projeto do Vercel? "
            "Veja o README."
        )
    return os.environ[nome]


def _chave_local():
    arquivo = DADOS / "chave-local.txt"
    if not arquivo.exists():
        arquivo.write_text(get_random_secret_key(), encoding="utf-8")
    return arquivo.read_text(encoding="utf-8").strip()


def _chave_nuvem():
    """Derivada do segredo do Supabase, para não exigir mais uma variável. Se ele for
    trocado, o único efeito é todos precisarem entrar de novo."""
    if os.environ.get("ITBI_SECRET_KEY"):
        return os.environ["ITBI_SECRET_KEY"]
    return hmac.new(
        CHAVE_SUPABASE.encode(), b"fluxo-de-itbi/django-secret-key", hashlib.sha256
    ).hexdigest()


# Em produção, falta de variável derruba a subida, em vez de cair num padrão.
if PRODUCAO:
    CHAVE_SUPABASE = os.environ.get("SUPABASE_SECRET_KEY") or os.environ.get(
        "SUPABASE_SERVICE_ROLE_KEY"
    ) or _exige("SUPABASE_SECRET_KEY")
    SECRET_KEY = _chave_nuvem()
elif DEMO:
    # Igual em todas as instâncias, para o login valer em qualquer uma. Pode ser
    # pública: os usuários da demonstração e a senha deles também são.
    SECRET_KEY = "demonstracao-com-dados-ficticios-sem-nada-a-proteger-aqui"
    SESSION_ENGINE = "django.contrib.sessions.backends.signed_cookies"
else:
    SECRET_KEY = _chave_local()
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
if NUVEM:
    # Domínio próprio, se houver, vai em ITBI_HOSTS, separado por vírgula.
    extras = os.environ.get("ITBI_HOSTS", "")
    ALLOWED_HOSTS = [".vercel.app", *(h.strip() for h in extras.split(",") if h.strip())]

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

if DEMO:
    MIDDLEWARE.insert(0, "guias.demonstracao.EstadoCompartilhado")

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
                "guias.demonstracao.contexto",
            ]
        },
    }
]



def _postgres(endereco):
    # Desmontado à mão porque a integração acrescenta à URL parâmetros dela
    # ("supa=..."), que o driver recusaria.
    u = urlsplit(endereco)
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": u.path.lstrip("/"),
        "USER": unquote(u.username or ""),
        "PASSWORD": unquote(u.password or ""),
        "HOST": u.hostname,
        "PORT": u.port or 5432,
        "OPTIONS": {"sslmode": os.environ.get("ITBI_SSLMODE", "require")},
        # O pooler em modo transação não sustenta cursor entre transações.
        "DISABLE_SERVER_SIDE_CURSORS": True,
    }


DATABASES = {
    "default": _postgres(_exige("POSTGRES_URL")) if PRODUCAO else {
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
BUCKET = "guias"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
    },
}
if PRODUCAO:
    STORAGES["default"] = {
        "BACKEND": "guias.armazenamento.SupabaseStorage",
        "OPTIONS": {
            "url": _exige("SUPABASE_URL"),
            "chave": CHAVE_SUPABASE,
            "bucket": BUCKET,
        },
    }
elif DEMO:
    STORAGES["default"] = {"BACKEND": "guias.demonstracao.AnexosCompartilhados"}
# O Vercel recusa requisição acima de 4,5 MB, somados todos os anexos do envio.
ENVIO_MAXIMO_MB = 4 if NUVEM else 15

# O Vercel roda o collectstatic sozinho e serve estes arquivos pela CDN dele.
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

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

if NUVEM:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 30

if "test" in sys.argv:
    # O hash de verdade é lento de propósito; no teste só atrasaria.
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
