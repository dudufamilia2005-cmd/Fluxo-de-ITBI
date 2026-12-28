"""Modo demonstração: no Vercel, sem banco conectado.

Cada instância monta o seu SQLite na pasta temporária, com os dados fictícios. Tudo
o que se fizer ali some quando o Vercel recicla a instância. Conectar o Supabase
desliga este modo sozinho (ver DEMO em config/settings.py).
"""
from django.conf import settings
from django.core.management import call_command

from .models import Usuario


def prepara():
    call_command("migrate", interactive=False, verbosity=0)
    if not Usuario.objects.exists():
        call_command("semeia_teste")


def contexto(request):
    return {"demonstracao": settings.DEMO}
