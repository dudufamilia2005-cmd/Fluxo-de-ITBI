"""As regras do fluxo, num lugar só. View nenhuma muda etapa por conta própria.

    enviada -> recebida -> avaliada -> paga -> concluida
       |           \\________|________/
    excluida              cancelada

A guia só para avaliação não tem cobrança: pula "avaliada" (que é a espera do
pagamento) e fica pronta com o valor avaliado e a guia assinada.

Cada função trava a guia, relê a etapa e só então muda. Sem isso, o cartório
poderia excluir no mesmo instante em que a prefeitura confirma o recebimento.
"""
import hashlib

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone
from django.utils.formats import number_format

from .models import NA_PREFEITURA, Anexo, Etapa, Evento, Guia, Orgao


class FluxoInvalido(Exception):
    """A ação não cabe na etapa em que a guia está. A mensagem vai para a tela."""


def _exige(usuario, orgao):
    if usuario.orgao != orgao:
        raise PermissionDenied


def _trava(guia, etapas):
    atual = Guia.objects.select_for_update().get(pk=guia.pk)
    if atual.etapa not in etapas:
        raise FluxoInvalido(
            f"Não foi possível: a guia está na etapa "
            f"“{atual.get_etapa_display()}”."
        )
    return atual


def _exige_cobranca(guia):
    if not guia.cobra:
        raise FluxoInvalido("Guia apenas para avaliação não tem imposto nem comprovante.")


def _vai_para(guia, etapa):
    if guia.etapa != etapa:
        guia.etapa = etapa
        guia.etapa_desde = timezone.now()
    guia.save()


def _registra(guia, usuario, acao, detalhe=""):
    Evento.objects.create(guia=guia, usuario=usuario, acao=acao, detalhe=detalhe)


def _anexa(guia, usuario, tipo, arquivo):
    """`arquivo` já passou por ArquivoField, que confere o conteúdo e dá o mime."""
    resumo = hashlib.sha256()
    for pedaco in arquivo.chunks():
        resumo.update(pedaco)
    arquivo.seek(0)
    trocou = guia.anexos.filter(tipo=tipo, substituido=False).update(substituido=True)
    Anexo.objects.create(
        guia=guia,
        tipo=tipo,
        arquivo=arquivo,
        nome_original=arquivo.name[-255:],
        mime=arquivo.mime,
        sha256=resumo.hexdigest(),
        enviado_por=usuario,
    )
    verbo = "Substituiu" if trocou else "Anexou"
    _registra(guia, usuario, f"{verbo}: {Anexo.Tipo(tipo).label.lower()}", arquivo.name)


def _reais(valor):
    return "R$ " + number_format(valor, 2, use_l10n=True, force_grouping=True)


def _reavalia(guia):
    """A etapa decorre do que a guia já tem, em qualquer ordem que chegue."""
    tem = set(guia.anexos.filter(substituido=False).values_list("tipo", flat=True))
    if guia.valor_avaliado is None or Anexo.Tipo.ASSINADA not in tem:
        _vai_para(guia, Etapa.RECEBIDA)
    elif guia.cobra and Anexo.Tipo.COMPROVANTE not in tem:
        _vai_para(guia, Etapa.AVALIADA)
    else:
        _vai_para(guia, Etapa.PAGA)


@transaction.atomic
def envia(usuario, dados, arquivo):
    _exige(usuario, Orgao.CARTORIO)
    guia = Guia.objects.create(criada_por=usuario, **dados)
    _registra(guia, usuario, "Enviou a guia à prefeitura")
    _anexa(guia, usuario, Anexo.Tipo.GUIA, arquivo)
    return guia


@transaction.atomic
def recebe(guia, usuario):
    _exige(usuario, Orgao.PREFEITURA)
    guia = _trava(guia, [Etapa.ENVIADA])
    _vai_para(guia, Etapa.RECEBIDA)
    _registra(guia, usuario, "Confirmou o recebimento")


@transaction.atomic
def devolve(guia, usuario, avaliado=None, imposto=None, assinada=None, comprovante=None):
    """A prefeitura devolve tudo de uma vez ou aos poucos; vazio não apaga."""
    _exige(usuario, Orgao.PREFEITURA)
    guia = _trava(guia, NA_PREFEITURA)
    if imposto is not None or comprovante:
        _exige_cobranca(guia)
    for campo, valor, rotulo in (
        ("valor_avaliado", avaliado, "Informou o valor avaliado"),
        ("valor_imposto", imposto, "Informou o valor do imposto"),
    ):
        antes = getattr(guia, campo)
        if valor is not None and valor != antes:
            setattr(guia, campo, valor)
            era = f" (antes, {_reais(antes)})" if antes is not None else ""
            _registra(guia, usuario, rotulo, _reais(valor) + era)
    if assinada:
        _anexa(guia, usuario, Anexo.Tipo.ASSINADA, assinada)
    if comprovante:
        _anexa(guia, usuario, Anexo.Tipo.COMPROVANTE, comprovante)
    _reavalia(guia)


@transaction.atomic
def comprova(guia, usuario, comprovante):
    """O cliente às vezes traz o comprovante ao cartório, e não à prefeitura."""
    _exige(usuario, Orgao.CARTORIO)
    guia = _trava(guia, NA_PREFEITURA)
    _exige_cobranca(guia)
    _anexa(guia, usuario, Anexo.Tipo.COMPROVANTE, comprovante)
    _reavalia(guia)


@transaction.atomic
def conclui(guia, usuario):
    _exige(usuario, Orgao.CARTORIO)
    guia = _trava(guia, [Etapa.PAGA])
    _vai_para(guia, Etapa.CONCLUIDA)
    _registra(
        guia, usuario,
        "Conferiu o comprovante e concluiu" if guia.cobra else "Concluiu a avaliação",
    )


@transaction.atomic
def exclui(guia, usuario):
    """Some para a prefeitura; o cartório ainda a encontra, com o histórico."""
    _exige(usuario, Orgao.CARTORIO)
    guia = _trava(guia, [Etapa.ENVIADA])
    _vai_para(guia, Etapa.EXCLUIDA)
    _registra(guia, usuario, "Excluiu a guia antes do recebimento")


@transaction.atomic
def cancela(guia, usuario, motivo):
    _exige(usuario, Orgao.CARTORIO)
    guia = _trava(guia, NA_PREFEITURA)
    _vai_para(guia, Etapa.CANCELADA)
    _registra(guia, usuario, "Cancelou a guia", motivo)
