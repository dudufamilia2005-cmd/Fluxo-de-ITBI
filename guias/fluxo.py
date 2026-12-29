"""As regras do fluxo, num lugar só. View nenhuma muda etapa por conta própria.

    enviada -> recebida -> avaliada -> paga -> concluida
       |           \\________|________/
    excluida              cancelada

Cada etapa espera uma coisa só, e recebê-la leva à seguinte: em "recebida", a
avaliação com a guia assinada; em "avaliada", o comprovante.

O cartório pode devolver a guia à etapa anterior, com motivo, para a prefeitura
refazer o envio; o documento devolvido perde o efeito, mas fica no histórico.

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

from .models import NA_PREFEITURA, Anexo, Etapa, Evento, Guia


class FluxoInvalido(Exception):
    """A ação não cabe na etapa em que a guia está. A mensagem vai para a tela."""


def _exige(usuario, instituicao_id):
    """Não basta ser de um cartório: tem de ser do cartório desta guia."""
    if usuario.instituicao_id != instituicao_id:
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


def _vai_para(guia, etapa, correcao=""):
    guia.correcao = correcao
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


@transaction.atomic
def envia(usuario, dados, arquivo):
    """O cartório da guia é o de quem envia; o destino vem em `dados`."""
    if not usuario.do_cartorio or dados["destino"].cartorio:
        raise PermissionDenied
    guia = Guia.objects.create(
        criada_por=usuario, cartorio=usuario.instituicao, **dados
    )
    _registra(guia, usuario, "Enviou a guia à prefeitura")
    _anexa(guia, usuario, Anexo.Tipo.GUIA, arquivo)
    return guia


@transaction.atomic
def recebe(guia, usuario):
    _exige(usuario, guia.destino_id)
    guia = _trava(guia, [Etapa.ENVIADA])
    _vai_para(guia, Etapa.RECEBIDA)
    _registra(guia, usuario, "Confirmou o recebimento")


@transaction.atomic
def devolve(guia, usuario, *, avaliado, assinada, imposto=None):
    _exige(usuario, guia.destino_id)
    guia = _trava(guia, [Etapa.RECEBIDA])
    if imposto is not None:
        _exige_cobranca(guia)
    guia.valor_avaliado, guia.valor_imposto = avaliado, imposto
    _registra(guia, usuario, "Informou o valor avaliado", _reais(avaliado))
    if imposto is not None:
        _registra(guia, usuario, "Informou o valor do imposto", _reais(imposto))
    _anexa(guia, usuario, Anexo.Tipo.ASSINADA, assinada)
    _vai_para(guia, Etapa.AVALIADA if guia.cobra else Etapa.PAGA)


@transaction.atomic
def comprova(guia, usuario, comprovante):
    """Vem da prefeitura ou do cliente, pelo balcão do cartório. Só o cartório, que
    confere antes de concluir, pode trocar um comprovante errado."""
    do_cartorio = usuario.do_cartorio
    _exige(usuario, guia.cartorio_id if do_cartorio else guia.destino_id)
    guia = _trava(guia, [Etapa.AVALIADA, Etapa.PAGA] if do_cartorio else [Etapa.AVALIADA])
    _exige_cobranca(guia)
    _anexa(guia, usuario, Anexo.Tipo.COMPROVANTE, comprovante)
    _vai_para(guia, Etapa.PAGA)


def etapa_anterior(guia):
    """Para onde a guia volta numa correção; None quando não há o que corrigir."""
    if guia.etapa == Etapa.PAGA and guia.cobra:
        return Etapa.AVALIADA
    if guia.etapa in (Etapa.AVALIADA, Etapa.PAGA):
        return Etapa.RECEBIDA
    return None


@transaction.atomic
def volta(guia, usuario, motivo):
    _exige(usuario, guia.cartorio_id)
    guia = _trava(guia, [Etapa.AVALIADA, Etapa.PAGA])
    destino = etapa_anterior(guia)
    refazer = (
        Anexo.Tipo.COMPROVANTE if destino == Etapa.AVALIADA else Anexo.Tipo.ASSINADA
    )
    guia.anexos.filter(tipo=refazer, substituido=False).update(substituido=True)
    _vai_para(guia, destino, correcao=motivo)
    _registra(guia, usuario, f"Devolveu para “{destino.label}”", motivo)


@transaction.atomic
def conclui(guia, usuario):
    _exige(usuario, guia.cartorio_id)
    guia = _trava(guia, [Etapa.PAGA])
    _vai_para(guia, Etapa.CONCLUIDA)
    _registra(
        guia, usuario,
        "Conferiu o comprovante e concluiu" if guia.cobra else "Concluiu a avaliação",
    )


@transaction.atomic
def exclui(guia, usuario):
    """Some para a prefeitura; o cartório ainda a encontra, com o histórico."""
    _exige(usuario, guia.cartorio_id)
    guia = _trava(guia, [Etapa.ENVIADA])
    _vai_para(guia, Etapa.EXCLUIDA)
    _registra(guia, usuario, "Excluiu a guia antes do recebimento")


@transaction.atomic
def cancela(guia, usuario, motivo):
    _exige(usuario, guia.cartorio_id)
    guia = _trava(guia, NA_PREFEITURA)
    _vai_para(guia, Etapa.CANCELADA)
    _registra(guia, usuario, "Cancelou a guia", motivo)
