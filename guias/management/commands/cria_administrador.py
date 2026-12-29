from getpass import getpass

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from guias.models import Instituicao, Poder, Usuario


class Command(BaseCommand):
    help = "Cria um usuário mestre. Os demais nascem na tela, por ele."

    def handle(self, **opcoes):
        usuario = Usuario(instituicao=Instituicao.original(), administra=Poder.MESTRE)
        usuario.first_name = input("Nome: ").strip()
        usuario.last_name = input("Sobrenome: ").strip()
        usuario.username = input("Usuário: ").strip()
        senha = getpass("Senha provisória: ")
        try:
            validate_password(senha, usuario)
            usuario.set_password(senha)
            usuario.full_clean()
        except ValidationError as erro:
            raise CommandError("; ".join(erro.messages))
        usuario.save()
        self.stdout.write("Criado. A senha será trocada no primeiro acesso.")
