"""Modo demonstração: no Vercel, sem banco conectado.

O Vercel atende com várias cópias do site ao mesmo tempo, cada uma com o seu disco
temporário. Para o usuário criado numa cópia existir nas outras, o SQLite inteiro (uns
10 KB comprimido) vai para o Runtime Cache, que todas enxergam: cada requisição começa
trazendo o estado mais novo e, se mudou alguma coisa, termina publicando o seu.

Serve para apresentar, não para trabalhar: o cache pode descartar tudo, e de duas
mudanças simultâneas em cópias diferentes só fica a última. Conectar o Supabase desliga
este modo sozinho (ver DEMO em config/settings.py).
"""
import logging
import os
import zlib
from base64 import b64decode, b64encode
from pathlib import Path
from threading import RLock
from uuid import uuid4

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.core.management import call_command
from django.db import connection, transaction
from django.db.migrations.recorder import MigrationRecorder

registro = logging.getLogger(__name__)
PEDACO = 1_400_000  # o cache recusa item acima de 2 MB, e o base64 cresce um terço
CHAVE = "banco:0007_exige_instituicao"  # o nome ficou; trocá-lo zera a demonstração
VALIDADE = {"ttl": 30 * 24 * 60 * 60}


def contexto(request):
    return {"demonstracao": settings.DEMO}


def ultima_migracao():
    return MigrationRecorder.Migration.objects.filter(app="guias").latest("name").name


def tira_exemplos():
    """A demonstração nascia com quatro guias de exemplo, e elas ainda podem estar no
    estado guardado no cache. Quando ele se renovar, isto pode sair."""
    from .models import Anexo, Evento, Guia

    exemplos = Guia.objects.filter(
        protocolo__in=["900.001", "900.002", "900.003", "900.004"],
        adquirente__endswith="(fictício)", criada_por__username="cartorio",
    )
    pks = list(exemplos.values_list("pk", flat=True))
    with transaction.atomic():
        Anexo.objects.filter(guia__in=pks).delete()
        Evento.objects.filter(guia__in=pks).delete()
        Guia.objects.filter(pk__in=pks).delete()
    return bool(pks)


def _cache():
    os.environ.setdefault("VERCEL_TELEMETRY_DISABLED", "1")
    from vercel.cache import RuntimeCache

    # strict: sem o cache, erro; e não uma memória local que fingiria ser ele.
    return RuntimeCache(namespace="fluxo-itbi", strict=True)


def _empacota(dados):
    return b64encode(zlib.compress(dados)).decode()


def _desempacota(texto):
    return zlib.decompress(b64decode(texto))


class EstadoCompartilhado:
    """Middleware. Vem antes de todos os que leem o banco."""

    def __init__(self, get_response):
        self.get_response = get_response
        self.trava = RLock()
        self.copia = uuid4().hex[:6]
        self.versao = None
        self.arquivo = Path(settings.DATABASES["default"]["NAME"])
        call_command("migrate", interactive=False, verbosity=0)
        self.migracao = ultima_migracao()

    def __call__(self, request):
        # Uma por vez: trocar o arquivo do banco no meio de outra requisição a
        # quebraria. Na demonstração, a fila não se nota.
        with self.trava:
            self.traz()
            antes = self.arquivo.read_bytes()
            resposta = self.get_response(request)
            if self.arquivo.read_bytes() != antes:
                self.publica()
        # Para conferir de fora se as cópias estão mesmo com o mesmo estado.
        resposta["X-Demonstracao"] = f"{self.copia} {self.versao or 'isolada'}"
        return resposta

    def traz(self):
        from .models import Usuario

        try:
            estado = _cache().get(CHAVE)
        except Exception:
            registro.exception("Cache indisponível: esta cópia segue isolada")
            estado, self.versao = None, None
        if estado:
            if estado["versao"] != self.versao:
                connection.close()
                self.arquivo.write_bytes(_desempacota(estado["banco"]))
                self.versao = estado["versao"]
                antigo = ultima_migracao() < self.migracao
                if antigo:  # publicado antes de uma mudança nas tabelas
                    call_command("migrate", interactive=False, verbosity=0)
                if tira_exemplos() or antigo:
                    self.publica()
            return
        if not Usuario.objects.exists():
            call_command("semeia_teste")
        self.publica()

    def publica(self):
        versao = uuid4().hex[:8]
        try:
            _cache().set(CHAVE, {
                "versao": versao, "banco": _empacota(self.arquivo.read_bytes()),
            }, VALIDADE)
        except Exception:
            registro.exception("Cache indisponível: a mudança ficou só nesta cópia")
            versao = None
        self.versao = versao


class AnexosCompartilhados(FileSystemStorage):
    """O disco da cópia e, atrás dele, o cache."""

    def _save(self, nome, conteudo):
        nome = super()._save(nome, conteudo)
        dados = Path(self.path(nome)).read_bytes()
        partes = range(0, len(dados), PEDACO)
        try:
            cache = _cache()
            for i in partes:
                cache.set(f"anexo:{nome}:{i}", _empacota(dados[i:i + PEDACO]), VALIDADE)
            cache.set(f"anexo:{nome}", list(partes), VALIDADE)
        except Exception:
            registro.exception("Cache indisponível: o anexo ficou só nesta cópia")
        return nome

    def _open(self, nome, modo="rb"):
        if not self.exists(nome):
            self._traz(nome)
        return super()._open(nome, modo)

    def _traz(self, nome):
        """Se o cache já o descartou, o arquivo não aparece, e quem abre recebe
        FileNotFoundError."""
        try:
            cache = _cache()
            partes = [cache.get(f"anexo:{nome}:{i}") for i in cache.get(f"anexo:{nome}") or []]
        except Exception:
            registro.exception("Cache indisponível: anexo não encontrado")
            return
        if partes and all(partes):
            destino = Path(self.path(nome))
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_bytes(b"".join(map(_desempacota, partes)))
