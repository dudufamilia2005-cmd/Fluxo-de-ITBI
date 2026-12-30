"""Consulta do Livro 1 com a conexão configurada pelo cartório."""
import hmac
import json
import os
import re
from contextlib import contextmanager

import httpx2
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.utils.text import slugify

from .formatos import milhar
from .models import ConexaoTri7, Servico


class ErroTri7(Exception):
    def __init__(self, mensagem="Resposta inválida da Tri7.", status=502):
        super().__init__(mensagem)
        self.status = status


def conexao(usuario):
    if not settings.DEMO and usuario.do_cartorio:
        return ConexaoTri7.objects.filter(cartorio_id=usuario.instituicao_id).first()


def cifra():
    chave = hmac.digest(settings.SECRET_KEY.encode(), b"itbi/tri7/credenciais/v1", "sha256")
    return AESGCM(chave)


def conectar(cartorio_id, url, cliente, segredo):
    # Só substitui uma conexão anterior depois de autenticar a nova conta.
    with autenticado(url, (cliente, segredo)):
        pass
    nonce = os.urandom(12)
    conteudo = json.dumps([cliente, segredo]).encode()
    dados = cifra().encrypt(nonce, conteudo, f"{cartorio_id}:{url}".encode())
    ConexaoTri7.objects.update_or_create(
        cartorio_id=cartorio_id, defaults={"url": url, "credenciais": nonce + dados}
    )


def credenciais(config):
    dados = bytes(config.credenciais)
    try:
        conteudo = cifra().decrypt(dados[:12], dados[12:], f"{config.cartorio_id}:{config.url}".encode())
    except (InvalidTag, ValueError):
        raise ErroTri7("Peça ao administrador para reconectar a Tri7 no menu Conexão.", 503) from None
    return tuple(json.loads(conteudo))


def resposta(r):
    if r.status_code in (401, 403):
        raise ErroTri7("A Tri7 recusou o acesso. Confira as permissões da conta.", 503)
    if r.status_code == 429:
        raise ErroTri7("Limite de consultas atingido. Tente novamente em instantes.", 429)
    if not r.is_success:
        raise ErroTri7("A Tri7 está indisponível. Tente novamente.", 503)
    dados = r.json()
    if not isinstance(dados, dict):
        raise ErroTri7()
    return dados


@contextmanager
def autenticado(base, auth=None, *, token=None):
    try:
        with httpx2.Client(base_url=base, timeout=10, follow_redirects=False) as cliente:
            if auth is not None:
                dados = resposta(cliente.post("/v1/auth/token", auth=auth,
                                              data={"grant_type": "client_credentials"}))
                token = dados.get("access_token")
            if not token:
                raise ErroTri7()
            cliente.headers["Authorization"] = "Bearer " + token

            yield cliente
    except (httpx2.HTTPError, OSError) as erro:
        raise ErroTri7("Não foi possível conectar à Tri7. Tente novamente.", 503) from erro
    except (TypeError, ValueError, KeyError, AttributeError) as erro:
        raise ErroTri7() from erro


def consultar(config, numero, escolha):
    return consultar_api(numero, escolha, config.url, auth=credenciais(config))


def consultar_api(numero, escolha, url, **acesso):
    with autenticado(url, **acesso) as cliente:
        def buscar(caminho):
            r = cliente.get("/v1/cartorio/imoveis/" + caminho)
            if r.status_code == 404:
                raise ErroTri7("Registro não encontrado na Tri7.", 404)
            return resposta(r)

        return extrair(buscar, numero, escolha)


def negocio(nome):
    nome = slugify(nome)
    if "compra-e-venda" in nome or "venda-e-compra" in nome:
        return "venda"
    if "consolidacao" in nome:
        return "consolidacao"
    if "integralizacao" in nome or "incorporacao-de-capital" in nome:
        return "capital"


def extrair(buscar, numero, escolha):
    p = buscar(f"protocolos/{numero}?tipo_protocolo=protocolo&include=itens&itens_situacao=todos")
    if (p["numero_protocolo"] != numero or p["tipo_protocolo"] != "protocolo"
            or not isinstance(p["itens"], list)):
        raise ErroTri7()
    if "cancelad" in slugify(p["situacao"]):
        raise ErroTri7("Protocolo cancelado na Tri7.", 409)

    titulo = slugify(p["titulo"])
    tipo = negocio(titulo)
    itens = [i for i in p["itens"] if slugify(i["situacao"]) in ("ativo", "pendente")]
    negocios = [i for i in itens if tipo and negocio(i["natureza"]) == tipo]
    opcoes = {}
    for item in negocios or itens:
        for f in item.get("folios") or []:
            if slugify(f["tipo_registro"]) != "matricula" or not f["numero"]:
                continue
            if f.get("letra") or not re.fullmatch("[1-9][0-9]*", str(f["numero"])):
                raise ErroTri7("Confira a matrícula com letra ou número inválido na Tri7.", 409)
            naturezas = opcoes.setdefault(int(f["numero"]), set())
            if negocios:
                naturezas.add(slugify(item["natureza"]))

    varias = len(opcoes) > 1
    if varias and not escolha:
        return {"matriculas": [milhar(str(n)) for n in opcoes]}
    if escolha and escolha not in opcoes:
        raise ErroTri7("Matrícula sem vínculo com este protocolo.", 409)

    campos = {}
    if tipo == "venda":
        if "contrato" in titulo or "instrumento-particular" in titulo:
            campos["servico"] = Servico.CONTRATO
        elif "escritura" in titulo:
            campos["servico"] = Servico.ESCRITURA

    ato = None
    if opcoes:
        n = escolha or next(iter(opcoes))
        campos["matricula"] = milhar(str(n))
        ato, inscricao = consultar_matricula(buscar, n, numero, opcoes[n])
        if inscricao:
            campos["inscricao"] = inscricao

    avisos = []
    if not opcoes:
        avisos.append("Sem matrícula identificada.")
    if ato and ato["situacao"] == "em_edicao":
        avisos.append("Ato em edição.")
    for campo, vinculos in (("adquirente", {"adquirente", "comprador", "proprietario"}),
                            ("transmitente", {"transmitente", "vendedor"})):
        pessoas = [v for v in ato["pessoas"] if slugify(v["tipo_vinculo"]) in vinculos] if ato else []
        principal = p.get(campo) or {}
        if not varias and principal.get("nome"):
            if not pessoas:
                pessoas = [principal]
                avisos.append(f"Confira se há mais de um {campo}.")
            elif principal.get("cpf_cnpj"):
                doc = lambda x: re.sub(r"\D", "", x.get("cpf_cnpj") or "")
                if not any(doc(v) == doc(principal) for v in pessoas):
                    raise ErroTri7(f"O {campo} do ato diverge do protocolo. Confira na Tri7.", 409)
        nomes = " e ".join(dict.fromkeys(v["nome"].strip() for v in pessoas if v.get("nome")))
        if nomes and len(nomes) <= 200:
            campos[campo] = nomes
        else:
            avisos.append(f"Preencha o campo {campo} manualmente.")
    return {"campos": campos, "aviso": " ".join(avisos)}


def consultar_matricula(buscar, n, numero, naturezas):
    def corresponde(a):
        origem = a.get("origem") or {}
        return (origem.get("numero_protocolo") == numero
                and slugify(origem.get("natureza")) in naturezas
                and a["situacao"] in ("registrado", "em_edicao"))

    m = buscar(f"matriculas/{n}?include=atos&atos_situacao=todos")
    if m["numero_matricula"] != n or m.get("letra") or not isinstance(m["atos"], list):
        raise ErroTri7()
    inscricoes = m.get("inscricoes_municipais") or []
    inscricao = ""
    if isinstance(inscricoes, list) and len(inscricoes) == 1:
        valor = str(inscricoes[0] or "").strip()
        if len(valor) <= 40:
            inscricao = valor
    atos = [a for a in m["atos"] if corresponde(a)]
    if not atos:
        return None, inscricao
    if len(atos) > 1:
        raise ErroTri7("Há mais de um ato de transmissão. Confira na Tri7.", 409)
    identificador = atos[0]["ato_id"]
    if not isinstance(identificador, int) or identificador <= 0:
        raise ErroTri7()
    ato = buscar(f"matriculas/{n}/atos/{identificador}")
    if (ato["ato_id"] != identificador or ato["numero_matricula"] != n or ato.get("letra")
            or not corresponde(ato) or not isinstance(ato["pessoas"], list)):
        raise ErroTri7()
    return ato, inscricao
