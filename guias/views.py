from functools import wraps

from django.contrib import messages
from django.contrib.auth.views import PasswordChangeView
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import FileResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.utils.crypto import get_random_string
from django.views.decorators.csp import csp_override
from django.views.decorators.http import require_GET, require_POST

from . import fluxo
from .forms import (
    CancelamentoForm, ComprovanteForm, DevolucaoForm, GuiaForm, UsuarioForm,
)
from .models import (
    CAMINHO, EM_ANDAMENTO, NA_PREFEITURA, Anexo, Etapa, Guia, Orgao, Usuario,
)


def visiveis(usuario):
    """O que cada órgão enxerga. Toda busca de guia ou anexo passa por aqui."""
    if usuario.do_cartorio:
        return Guia.objects.all()
    return Guia.objects.exclude(etapa=Etapa.EXCLUIDA)


# ------------------------------------------------------------------- guias


@require_GET
def lista(request):
    guias = visiveis(request.user)
    contagem = dict(guias.values_list("etapa").annotate(Count("pk")))
    etapas = [e for e in Etapa if e != Etapa.EXCLUIDA or request.user.do_cartorio]
    filtro = request.GET.get("etapa", "")
    busca = request.GET.get("q", "").strip()

    if filtro in etapas:
        guias = guias.filter(etapa=filtro)
    elif filtro != "todas":
        filtro = ""
        # Quem procura uma guia quer achá-la, esteja ela onde estiver.
        if not busca:
            guias = guias.filter(etapa__in=EM_ANDAMENTO)
    if busca:
        onde = (
            Q(adquirente__icontains=busca) | Q(transmitente__icontains=busca)
            | Q(matricula__icontains=busca) | Q(protocolo__icontains=busca)
        )
        guias = guias.filter(onde)

    # Na fila, a parada há mais tempo primeiro; no arquivo, a mais recente.
    ordem = "etapa_desde" if filtro == "" and not busca or filtro in EM_ANDAMENTO else "-etapa_desde"
    abas = [("", "Em andamento", sum(contagem.get(e, 0) for e in EM_ANDAMENTO))]
    abas += [(e.value, e.label, contagem.get(e, 0)) for e in etapas]
    minha_vez = (
        [Etapa.PAGA] if request.user.do_cartorio else [Etapa.ENVIADA, Etapa.RECEBIDA]
    )
    return render(request, "lista.html", {
        "pagina": Paginator(guias.order_by(ordem, "pk"), 50).get_page(
            request.GET.get("pagina")
        ),
        "abas": abas, "filtro": filtro, "busca": busca, "minha_vez": minha_vez,
    })


def nova(request):
    if not request.user.do_cartorio:
        raise PermissionDenied
    form = GuiaForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        guia = fluxo.envia(request.user, form.dados(), form.cleaned_data["arquivo"])
        messages.success(request, f"{guia}: guia enviada à prefeitura.")
        return redirect("guia", guia.pk)
    return render(request, "nova.html", {"form": form})


def _mostra(request, guia, status=200, **forms):
    u, na_prefeitura = request.user, guia.etapa in NA_PREFEITURA
    contexto = {
        "guia": guia,
        "caminho": [
            (e.label, "feita" if i < CAMINHO.index(guia.etapa) else
             "atual" if e == guia.etapa else "")
            for i, e in enumerate(CAMINHO)
            if guia.cobra or e != Etapa.AVALIADA
        ] if guia.etapa in CAMINHO else [],
        "anexos": guia.anexos.select_related("enviado_por").order_by("substituido", "pk"),
        "eventos": guia.eventos.select_related("usuario"),
        "pode_receber": u.da_prefeitura and guia.etapa == Etapa.ENVIADA,
        "pode_excluir": u.do_cartorio and guia.etapa == Etapa.ENVIADA,
        "pode_concluir": u.do_cartorio and guia.etapa == Etapa.PAGA,
        "tem_comprovante": guia.anexo(Anexo.Tipo.COMPROVANTE),
    }
    if u.da_prefeitura and na_prefeitura:
        contexto["devolucao"] = DevolucaoForm(
            guia=guia,
            initial={"avaliado": guia.valor_avaliado, "imposto": guia.valor_imposto},
        )
    if u.do_cartorio and na_prefeitura:
        if guia.cobra:
            contexto["comprovante"] = ComprovanteForm(guia=guia)
        contexto["cancelamento"] = CancelamentoForm(guia=guia)
    return render(request, "guia.html", contexto | forms, status=status)


@require_GET
def guia(request, pk):
    return _mostra(request, get_object_or_404(visiveis(request.user), pk=pk))


def acao(nome_form=None, classe=None):
    """POST numa guia: valida o formulário, chama o fluxo, volta para a guia."""

    def envolve(executa):
        @require_POST
        @wraps(executa)
        def view(request, pk):
            guia = get_object_or_404(visiveis(request.user), pk=pk)
            dados = {}
            if classe:
                form = classe(request.POST, request.FILES, guia=guia)
                if not form.is_valid():
                    return _mostra(request, guia, status=422, **{nome_form: form})
                dados = form.cleaned_data
            try:
                aviso = executa(guia, request.user, dados)
            except fluxo.FluxoInvalido as erro:
                messages.error(request, str(erro))
            else:
                messages.success(request, aviso)
            return redirect("guia", pk)

        return view

    return envolve


@acao()
def receber(guia, usuario, dados):
    fluxo.recebe(guia, usuario)
    return "Recebimento confirmado. O cartório já vê que a guia está com vocês."


@acao("devolucao", DevolucaoForm)
def devolver(guia, usuario, dados):
    fluxo.devolve(guia, usuario, **dados)
    return "Informações enviadas ao cartório."


@acao("comprovante", ComprovanteForm)
def comprovar(guia, usuario, dados):
    fluxo.comprova(guia, usuario, dados["comprovante"])
    return "Comprovante anexado."


@acao()
def concluir(guia, usuario, dados):
    fluxo.conclui(guia, usuario)
    return "Guia concluída."


@acao()
def excluir(guia, usuario, dados):
    fluxo.exclui(guia, usuario)
    return "Guia excluída. A prefeitura não a vê mais."


@acao("cancelamento", CancelamentoForm)
def cancelar(guia, usuario, dados):
    fluxo.cancela(guia, usuario, dados["motivo"])
    return "Guia cancelada."


@require_GET
@csp_override({})  # a política da página impede o leitor de PDF do navegador
def anexo(request, pk):
    a = get_object_or_404(Anexo, pk=pk, guia__in=visiveis(request.user))
    resposta = FileResponse(
        a.arquivo.open("rb"), filename=a.nome_original, content_type=a.mime
    )
    resposta["Cache-Control"] = "private, no-store"
    return resposta


# ---------------------------------------------------------------- usuários


def so_administrador(view):
    @wraps(view)
    def confere(request, *args, **kw):
        if not request.user.administrador:
            raise PermissionDenied
        return view(request, *args, **kw)

    return confere


def _senha_provisoria(usuario):
    # Sem 0/O e 1/l/I: ela costuma ser ditada por telefone.
    senha = get_random_string(12, "abcdefghjkmnpqrstuvwxyz23456789")
    usuario.set_password(senha)
    usuario.trocar_senha = True
    usuario.falhas, usuario.bloqueado_ate = 0, None
    usuario.save()
    return senha


@so_administrador
def usuarios(request):
    form = UsuarioForm(request.POST or None)
    # Alguém precisa abrir a porta da prefeitura. Só o cartório, e só enquanto não
    # houver ninguém lá; depois, cada órgão cuida dos seus.
    abre_prefeitura = request.user.do_cartorio and not Usuario.objects.filter(
        orgao=Orgao.PREFEITURA
    ).exists()
    if request.method == "POST" and form.is_valid():
        novo = form.save(commit=False)
        novo.orgao = request.user.orgao  # nunca vem do formulário
        if abre_prefeitura and "da_prefeitura" in request.POST:
            novo.orgao, novo.administrador = Orgao.PREFEITURA, True
        return render(request, "senha_provisoria.html",
                      {"alvo": novo, "senha": _senha_provisoria(novo)})
    return render(request, "usuarios.html", {
        "form": form,
        "abre_prefeitura": abre_prefeitura,
        "usuarios": Usuario.objects.filter(orgao=request.user.orgao).order_by(
            "-is_active", "first_name", "last_name"
        ),
    })


@require_POST
@so_administrador
def redefinir_senha(request, pk):
    alvo = get_object_or_404(Usuario, pk=pk, orgao=request.user.orgao, is_active=True)
    return render(request, "senha_provisoria.html",
                  {"alvo": alvo, "senha": _senha_provisoria(alvo)})


@require_POST
@so_administrador
def alternar_acesso(request, pk):
    alvo = get_object_or_404(Usuario, pk=pk, orgao=request.user.orgao)
    if alvo == request.user:
        messages.error(request, "Você não pode desativar o próprio acesso.")
    else:
        alvo.is_active = not alvo.is_active
        alvo.save(update_fields=["is_active"])
        estado = "reativado" if alvo.is_active else "desativado"
        messages.success(request, f"Acesso de {alvo.nome} {estado}.")
    return redirect("usuarios")


class TrocarSenha(PasswordChangeView):
    template_name = "trocar_senha.html"
    success_url = reverse_lazy("lista")

    def form_valid(self, form):
        form.user.trocar_senha = False  # form.save() grava o usuário inteiro
        messages.success(self.request, "Senha alterada.")
        return super().form_valid(form)
