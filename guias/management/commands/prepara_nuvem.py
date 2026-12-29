"""Roda a cada publicação no Vercel: tabelas, bucket e primeiro administrador."""
import os

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from guias.models import Instituicao, Poder, Usuario


class Command(BaseCommand):
    help = __doc__

    def handle(self, **opcoes):
        if settings.DEMO:
            self.stdout.write("Sem banco conectado: publicando a demonstração.")
            return
        if not settings.PRODUCAO:
            raise CommandError("Este comando é da publicação; local, use migrate.")
        if os.environ.get("VERCEL_ENV", "production") != "production":
            self.stdout.write("Prévia de branch: o banco não é tocado.")
            return
        call_command("migrate", interactive=False, verbosity=1)
        self.fecha_tabelas()
        self.cria_bucket()
        self.primeiro_administrador()

    def fecha_tabelas(self):
        """O Supabase publica o esquema `public` numa API. Sem política nenhuma, o
        RLS nega tudo por ela; o Django entra como dono das tabelas e não o sofre."""
        with connection.cursor() as cursor:
            for tabela in connection.introspection.table_names(cursor):
                nome = connection.ops.quote_name(tabela)
                cursor.execute(f"ALTER TABLE {nome} ENABLE ROW LEVEL SECURITY")

    def cria_bucket(self):
        nome = settings.BUCKET
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO storage.buckets (id, name, public) VALUES (%s, %s, false)"
                " ON CONFLICT (id) DO NOTHING", [nome, nome],
            )
            cursor.execute("SELECT public FROM storage.buckets WHERE id = %s", [nome])
            if cursor.fetchone()[0]:
                raise CommandError(f"O bucket {nome} está público. Torne-o privado.")

    @transaction.atomic
    def primeiro_administrador(self):
        if Usuario.objects.exists():
            return
        login = os.environ.get("ITBI_ADMIN_USUARIO", "").strip()
        senha = os.environ.get("ITBI_ADMIN_SENHA", "")
        if not login or not senha:
            raise CommandError(
                "Ainda não há usuários. Defina ITBI_ADMIN_USUARIO e ITBI_ADMIN_SENHA "
                "no painel do Vercel e publique de novo."
            )
        usuario = Usuario(
            username=login, instituicao=Instituicao.original(), administra=Poder.MESTRE
        )
        try:
            validate_password(senha, usuario)
            usuario.set_password(senha)
            usuario.full_clean()
        except ValidationError as erro:
            raise CommandError("Primeiro administrador: " + "; ".join(erro.messages))
        usuario.save()
        self.stdout.write("Usuário mestre criado.")
