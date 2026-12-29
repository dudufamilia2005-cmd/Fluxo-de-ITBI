"""Usuários fictícios, para experimentar na própria máquina."""
from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from guias.models import Instituicao, Poder, Usuario

Tipo = Instituicao.Tipo

# Senhas públicas, só para teste: o comando se recusa a rodar em produção.
SENHA = "teste-itbi-local"
USUARIOS = [
    ("cartorio.admin", "Ana", "Teste", Tipo.CARTORIO, Poder.PROPRIA),
    ("cartorio", "Bruno", "Teste", Tipo.CARTORIO, Poder.NENHUM),
    ("prefeitura.admin", "Célia", "Teste", Tipo.OUTRO, Poder.PROPRIA),
    ("prefeitura", "Davi", "Teste", Tipo.OUTRO, Poder.NENHUM),
    ("Eduardo", "Eduardo", "", Tipo.CARTORIO, Poder.MESTRE),
]
# Quem não usa a senha comum. Curta porque é só para apresentar.
OUTRAS_SENHAS = {"Eduardo": "4002"}


class Command(BaseCommand):
    help = __doc__

    @transaction.atomic
    def handle(self, **opcoes):
        if settings.PRODUCAO:
            raise CommandError("Só na máquina local, nunca em produção.")
        if Usuario.objects.exists():
            raise CommandError("Já há usuários no banco; nada foi alterado.")
        # Sal fixo, de propósito: na demonstração cada instância semeia o seu banco, e
        # o hash precisa sair igual para a sessão valer em todas. 22 caracteres é o
        # mínimo para o Django não o trocar no primeiro login.
        sal = "dadosficticiosdeteste1"
        comum = make_password(SENHA, salt=sal)
        # As duas instituições já vêm da migração.
        casas = {i.tipo: i for i in Instituicao.objects.all()}
        for login, nome, sobrenome, tipo, administra in USUARIOS:
            propria = OUTRAS_SENHAS.get(login)
            senha = make_password(propria, salt=sal) if propria else comum
            Usuario.objects.create(
                username=login, password=senha, first_name=nome, last_name=sobrenome,
                instituicao=casas[tipo], administra=administra, trocar_senha=False,
            )
        self.stdout.write("Criados 5 usuários. As senhas estão neste arquivo.")
