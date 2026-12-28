"""Anexos no Supabase Storage. Na nuvem não há disco onde guardá-los.

O bucket é privado e só o servidor tem a chave: o navegador continua recebendo o
arquivo pela view `anexo`, que confere o login. Nenhum endereço do Supabase chega
à tela. São duas chamadas HTTP; não compensa uma dependência para isso.
"""
import mimetypes
from urllib.parse import quote
from urllib.request import Request, urlopen

from django.core.files.base import ContentFile
from django.core.files.storage import Storage
from django.utils.deconstruct import deconstructible


@deconstructible
class SupabaseStorage(Storage):
    def __init__(self, url, chave, bucket):
        self.base = f"{url.rstrip('/')}/storage/v1/object"
        self.chave, self.bucket = chave, bucket

    def _pede(self, metodo, caminho, corpo=None, **cabecalhos):
        cabecalhos["apikey"] = self.chave
        if not self.chave.startswith("sb_"):  # chave no formato antigo, JWT
            cabecalhos["Authorization"] = f"Bearer {self.chave}"
        pedido = Request(f"{self.base}/{caminho}", corpo, cabecalhos, method=metodo)
        with urlopen(pedido, timeout=20) as resposta:
            return resposta.read()

    def _save(self, nome, conteudo):
        nome = nome.replace("\\", "/")
        conteudo.seek(0)
        tipo = mimetypes.guess_type(nome)[0] or "application/octet-stream"
        self._pede(
            "POST", f"{self.bucket}/{quote(nome)}", conteudo.read(),
            **{"Content-Type": tipo},
        )
        return nome

    def _open(self, nome, modo="rb"):
        return ContentFile(
            self._pede("GET", f"authenticated/{self.bucket}/{quote(nome)}"), nome
        )

    def exists(self, nome):
        return False  # o nome é um uuid; e o Supabase recusa sobrescrever
