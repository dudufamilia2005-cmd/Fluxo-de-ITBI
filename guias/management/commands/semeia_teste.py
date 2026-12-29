"""Usuários e guias fictícios, para experimentar na própria máquina."""
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from guias import fluxo
from guias.models import Guia, Instituicao, Poder, Servico, Usuario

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


def pdf(texto, nome="ficticio.pdf"):
    """Um PDF mínimo e válido, sem depender de biblioteca."""
    fluxo_pdf = f"BT /F1 18 Tf 60 760 Td ({texto}) Tj ET".encode("latin-1")
    objetos = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R"
        b"/Resources<</Font<</F1 5 0 R>>>>>>",
        b"<</Length %d>>stream\n%s\nendstream" % (len(fluxo_pdf), fluxo_pdf),
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>",
    ]
    saida, posicoes = b"%PDF-1.4\n", []
    for i, objeto in enumerate(objetos, 1):
        posicoes.append(len(saida))
        saida += b"%d 0 obj%s endobj\n" % (i, objeto)
    inicio = len(saida)
    saida += b"xref\n0 6\n0000000000 65535 f \n"
    saida += b"".join(b"%010d 00000 n \n" % p for p in posicoes)
    saida += b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % inicio
    arquivo = SimpleUploadedFile(nome, saida, "application/pdf")
    arquivo.mime = "application/pdf"
    return arquivo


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
        cartorio = Usuario.objects.get(username="cartorio")
        prefeitura = Usuario.objects.get(username="prefeitura")

        nomes = ["Comprador Um", "Compradora Dois", "Comprador Três", "Compradora Quatro"]
        for i, nome in enumerate(nomes):
            guia = fluxo.envia(cartorio, {
                "destino": prefeitura.instituicao,
                "adquirente": f"{nome} (fictício)",
                "transmitente": f"Vendedor {i + 1} (fictício)",
                "matricula": f"99.90{i}", "protocolo": f"900.00{i + 1}",
                "servico": Servico.CONTRATO if i % 2 else Servico.ESCRITURA,
                "valor_declarado": Decimal("180000") + i * 25000,
            }, pdf(f"Guia de ITBI ficticia {i + 1}", "guia.pdf"))
            if i >= 1:
                fluxo.recebe(guia, prefeitura)
            if i >= 2:
                fluxo.devolve(
                    guia, prefeitura, avaliado=Decimal("230000"), imposto=Decimal("4600"),
                    assinada=pdf("Guia assinada ficticia", "assinada.pdf"),
                )
            if i == 3:
                fluxo.comprova(guia, prefeitura, pdf("Comprovante ficticio", "duam.pdf"))
            Guia.objects.filter(pk=guia.pk).update(
                etapa_desde=timezone.now() - timedelta(days=i * 2)
            )
        self.stdout.write("Criados 5 usuários e 4 guias. As senhas estão neste arquivo.")
