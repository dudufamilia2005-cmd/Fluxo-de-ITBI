import re
import time
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.views.decorators.debug import sensitive_post_parameters
from django.contrib.auth.views import PasswordChangeView
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, ProtectedError, Q
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.utils import timezone
from django.utils.crypto import get_random_string
from django.views.decorators.csp import csp_override
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from django.views.decorators.cache import never_cache

from . import fluxo, tri7
from .formatos import milhar
from .forms import (
    ConexaoTri7Form, ConsultaTemporariaForm, CancelamentoForm, ComprovanteForm, CorrecaoForm, DevolucaoForm, GuiaForm,
    InstituicaoForm, PalavraForm, SenhaForm, UsuarioForm,
)
from .models import (
    CAMINHO, EM_ANDAMENTO, NA_PREFEITURA, Anexo, ConexaoTri7, Etapa, Evento, Guia, Instituicao,
    Poder, Usuario,
)


def visiveis(usuario):
    """As guias da instituição da pessoa. Toda busca de guia ou anexo passa por aqui.

    O usuário mestre não é exceção: ele administra usuários, e não vê as guias dos
    outros cartórios."""
    if usuario.do_cartorio:
        return Guia.objects.filter(cartorio=usuario.instituicao_id)
    return Guia.objects.filter(destino=usuario.instituicao_id).exclude(
        etapa=Etapa.EXCLUIDA
    )


# ------------------------------------------------------------------- guias


@require_GET
def lista(request):
    guias = visiveis(request.user)
    minhas = "minhas" in request.GET
    if minhas:
        # Cadastrar, receber, avaliar, concluir: tudo o que se faz deixa um evento.
        guias = guias.filter(
            pk__in=Evento.objects.filter(usuario=request.user).values("guia")
        )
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
            # Quem procura 26714 quer a 26.714.
            | Q(matricula__icontains=milhar(busca))
            | Q(protocolo__icontains=milhar(busca))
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
        "pagina": Paginator(
            guias.select_related("cartorio").order_by(ordem, "pk"), 50
        ).get_page(
            request.GET.get("pagina")
        ),
        "abas": abas, "filtro": filtro, "busca": busca, "minha_vez": minha_vez,
        "minhas": minhas,
    })


def nova(request, abrir_conexao=False):
    if not request.user.do_cartorio:
        raise PermissionDenied
    form = GuiaForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        guia = fluxo.envia(request.user, form.dados(), form.cleaned_data["arquivo"])
        messages.success(request, f"{guia}: guia enviada à prefeitura.")
        return redirect("guia", guia.pk)
    return render(request, "nova.html", {
        "form": form, "tri7": settings.DEMO or tri7.conexao(request.user) is not None,
        "temporaria": ConexaoTri7Form() if settings.DEMO else None,
        "abrir_conexao": abrir_conexao,
    })


@never_cache
@sensitive_post_parameters("token")
@require_POST
def protocolo(request):
    if not request.user.do_cartorio:
        raise PermissionDenied
    if settings.DEMO:
        acesso = ConsultaTemporariaForm(request.POST)
        if not acesso.is_valid():
            return JsonResponse({"erro": "Conecte a Tri7 para consultar."}, status=403)
    else:
        config = tri7.conexao(request.user)
        if not config:
            raise PermissionDenied

    def numero(campo):
        valor = request.POST.get(campo, "").strip()
        if len(valor) > 30 or not re.fullmatch(r"[0-9]+|[0-9]{1,3}(?:[.][0-9]{3})+", valor):
            return None
        n = int(valor.replace(".", ""))
        return n if 0 < n <= 9007199254740991 else None

    n = numero("protocolo")
    escolha = numero("matricula")
    if not n or (request.POST.get("matricula") and not escolha):
        return JsonResponse({"erro": "Informe um número válido."}, status=400)
    try:
        if settings.DEMO:
            return JsonResponse(tri7.consultar_api(n, escolha, **acesso.cleaned_data))
        return JsonResponse(tri7.consultar(config, n, escolha))
    except tri7.ErroTri7 as erro:
        return JsonResponse({"erro": str(erro)}, status=erro.status)


def _mostra(request, guia, status=200, **forms):
    u = request.user
    contexto = {
        "guia": guia,
        "caminho": [
            (e.label, "feita" if i < CAMINHO.index(guia.etapa) else
             "atual" if e == guia.etapa else "")
            for i, e in enumerate(CAMINHO)
            if guia.cobra or e != Etapa.AVALIADA
        ] if guia.etapa in CAMINHO else [],
        "anexos": guia.anexos.select_related("enviado_por").order_by("substituido", "pk"),
        "eventos": guia.eventos.select_related("usuario__instituicao"),
        "pode_receber": u.da_prefeitura and guia.etapa == Etapa.ENVIADA,
        "pode_excluir": u.do_cartorio and guia.etapa == Etapa.ENVIADA,
        "pode_concluir": u.do_cartorio and guia.etapa == Etapa.PAGA,
        "tem_comprovante": guia.anexo(Anexo.Tipo.COMPROVANTE),
    }
    if u.da_prefeitura and guia.etapa == Etapa.RECEBIDA:
        contexto["devolucao"] = DevolucaoForm(
            guia=guia,
            initial={"avaliado": guia.valor_avaliado, "imposto": guia.valor_imposto},
        )
    recebe_comprovante = guia.etapa == Etapa.AVALIADA or (
        u.do_cartorio and guia.etapa == Etapa.PAGA
    )
    if guia.cobra and recebe_comprovante:
        contexto["comprovante"] = ComprovanteForm(guia=guia)
    if u.do_cartorio and guia.etapa in NA_PREFEITURA:
        contexto["cancelamento"] = CancelamentoForm(guia=guia)
        contexto["volta_para"] = fluxo.etapa_anterior(guia)
        if contexto["volta_para"]:
            contexto["correcao"] = CorrecaoForm(guia=guia)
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
    if guia.cobra:
        return "Avaliação enviada ao cartório. Agora falta só o comprovante de pagamento."
    return "Avaliação enviada ao cartório."


@acao("comprovante", ComprovanteForm)
def comprovar(guia, usuario, dados):
    fluxo.comprova(guia, usuario, dados["comprovante"])
    return "Comprovante anexado. O cartório já pode conferir e concluir."


@acao()
def concluir(guia, usuario, dados):
    fluxo.conclui(guia, usuario)
    return "Guia concluída."


@acao()
def excluir(guia, usuario, dados):
    fluxo.exclui(guia, usuario)
    return "Guia excluída. A prefeitura não a vê mais."


@acao("correcao", CorrecaoForm)
def voltar(guia, usuario, dados):
    fluxo.volta(guia, usuario, dados["motivo"])
    return "Guia devolvida para correção. A prefeitura já vê o motivo."


@acao("cancelamento", CancelamentoForm)
def cancelar(guia, usuario, dados):
    fluxo.cancela(guia, usuario, dados["motivo"])
    return "Guia cancelada."


@require_GET
@csp_override({})  # a política da página impede o leitor de PDF do navegador
def anexo(request, pk):
    a = get_object_or_404(Anexo, pk=pk, guia__in=visiveis(request.user))
    try:
        arquivo = a.arquivo.open("rb")
    except FileNotFoundError:  # só na demonstração, que descarta os anexos
        raise Http404
    resposta = FileResponse(arquivo, filename=a.nome_original, content_type=a.mime)
    resposta["Cache-Control"] = "private, no-store"
    return resposta


# ---------------------------------------------------------------- usuários


def so_administrador(view):
    @wraps(view)
    def confere(request, *args, **kw):
        if not request.user.administra:
            raise PermissionDenied
        return view(request, *args, **kw)

    return confere


@never_cache
@sensitive_post_parameters("segredo", "cliente")
@require_http_methods(["GET", "POST"])
def conexao(request):
    if not request.user.do_cartorio:
        raise PermissionDenied
    if request.method == "GET" and settings.DEMO:
        return nova(request, abrir_conexao=True)
    if request.method == "POST" and settings.DEMO != (request.POST.get("modo") == "temporario"):
        raise PermissionDenied
    if settings.DEMO:
        form = ConexaoTri7Form(request.POST)
        if not form.is_valid():
            return JsonResponse({"erro": next(iter(form.errors.values()))[0]}, status=400)
        dados = form.cleaned_data
        try:
            with tri7.autenticado(dados["url"], (dados["cliente"], dados["segredo"])) as api:
                token = api.headers["Authorization"].removeprefix("Bearer ")
                return JsonResponse({"url": dados["url"], "token": token})
        except tri7.ErroTri7 as erro:
            return JsonResponse({"erro": str(erro)}, status=erro.status)
    if not request.user.administra:
        raise PermissionDenied
    atual = tri7.conexao(request.user)
    form = ConexaoTri7Form(
        request.POST if request.method == "POST" else None,
        initial={"url": atual.url if atual else ""},
    )
    if request.method == "POST":
        if request.POST.get("acao") == "desconectar":
            if atual:
                atual.delete()
            messages.success(request, "Tri7 desconectada. Credenciais removidas.")
            return redirect("conexao")
        if form.is_valid():
            try:
                tri7.conectar(request.user.instituicao_id, **form.cleaned_data)
            except tri7.ErroTri7 as erro:
                form.add_error(None, str(erro))
            else:
                messages.success(request, "Autenticação concluída. A busca já está disponível para o cartório.")
                return redirect("conexao")
    return render(request, "conexao.html", {"form": form, "atual": atual})


def _administravel(request, pk, **filtro):
    alvo = get_object_or_404(Usuario, pk=pk, excluido=False, **filtro)
    if not request.user.pode_administrar(alvo):
        raise PermissionDenied
    return alvo


def _senha_provisoria(usuario):
    # Sem 0/O e 1/l/I: ela costuma ser ditada por telefone.
    senha = get_random_string(12, "abcdefghjkmnpqrstuvwxyz23456789")
    usuario.set_password(senha)
    usuario.trocar_senha = True
    usuario.falhas, usuario.bloqueado_ate = 0, None
    usuario.save()
    return senha


def so_mestre(view):
    @wraps(view)
    def confere(request, *args, **kw):
        if not request.user.mestre:
            raise PermissionDenied
        return view(request, *args, **kw)

    return confere


@require_GET
@so_administrador
def usuarios(request):
    """O mestre escolhe a instituição; os demais só têm a deles."""
    if not request.user.mestre:
        return redirect("usuarios_da", request.user.instituicao_id)
    return render(request, "instituicoes.html", {
        "instituicoes": Instituicao.objects.filter(excluida=False).annotate(
            ativos=Count("usuarios", filter=Q(usuarios__is_active=True))
        ),
        "mestres": Usuario.objects.filter(
            administra=Poder.MESTRE, excluido=False
        ).order_by("first_name", "last_name"),
        "candidatos": _candidatos(request.user) if "nomear" in request.GET else None,
    })


def _candidatos(mestre):
    """Só os colegas de instituição. O mestre desativado entra, para se poder tirá-lo."""
    return Usuario.objects.filter(
        Q(is_active=True) | Q(administra=Poder.MESTRE),
        instituicao=mestre.instituicao_id, excluido=False,
    ).order_by("first_name", "last_name")


@require_POST
@so_mestre
@transaction.atomic
def nomeia_mestres(request):
    """Marca e desmarca. Ninguém tira a si mesmo, e por isso sempre sobra um."""
    marcados = request.POST.getlist("mestre")
    candidatos = list(_candidatos(request.user).select_for_update())
    # Dois tirando um ao outro ao mesmo tempo: o segundo já não é mestre aqui.
    if not any(u == request.user and u.mestre for u in candidatos):
        raise PermissionDenied
    entram, saem = [], []
    for u in candidatos:
        if u == request.user or u.mestre == (str(u.pk) in marcados):
            continue
        if u.mestre:
            u.administra, u.poder_anterior = u.poder_anterior, Poder.NENHUM
            saem.append(u.nome)
        else:
            u.administra, u.poder_anterior = Poder.MESTRE, u.administra
            entram.append(u.nome)
        u.save(update_fields=["administra", "poder_anterior"])
    if entram:
        messages.success(request, f"Agora é usuário mestre: {', '.join(entram)}.")
    if saem:
        messages.success(request, f"Deixou de ser usuário mestre: {', '.join(saem)}.")
    if not entram and not saem:
        messages.info(request, "Nada mudou nos usuários mestre.")
    return redirect("usuarios")


@so_administrador
def usuarios_da(request, pk):
    instituicao = get_object_or_404(Instituicao, pk=pk, excluida=False)
    if not request.user.administra_em(instituicao):
        raise PermissionDenied
    form = UsuarioForm(request.POST or None, instance=Usuario(instituicao=instituicao))
    if request.method == "POST" and form.is_valid():
        novo = form.save(commit=False)
        return render(request, "senha_provisoria.html",
                      {"alvo": novo, "senha": _senha_provisoria(novo)})
    lista = instituicao.usuarios.filter(excluido=False).select_related(
        "instituicao"
    ).order_by(
        "-is_active", "first_name", "last_name"
    )
    return render(request, "usuarios.html", {
        "form": form, "instituicao": instituicao,
        "pode_excluir": request.user.mestre and not instituicao.do_mestre,
        "usuarios": [(u, request.user.pode_administrar(u)) for u in lista],
    })


@require_GET
@so_mestre
def nova_instituicao(request):
    return render(request, "nova_instituicao.html")


@so_mestre
def cadastra_instituicao(request, tipo):
    if tipo not in Instituicao.Tipo:
        raise Http404
    return _edita(request, Instituicao(tipo=tipo), "cadastrada")


@so_mestre
def edita_instituicao(request, pk):
    return _edita(
        request, get_object_or_404(Instituicao, pk=pk, excluida=False), "atualizada"
    )


def _edita(request, instituicao, feito):
    form = InstituicaoForm(request.POST or None, instance=instituicao)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Instituição {feito}.")
        return redirect("usuarios_da", instituicao.pk)
    return render(request, "instituicao.html", {"form": form, "instituicao": instituicao})


@require_POST
@so_administrador
def redefinir_senha(request, pk):
    alvo = _administravel(request, pk, is_active=True)
    return render(request, "senha_provisoria.html",
                  {"alvo": alvo, "senha": _senha_provisoria(alvo)})


@require_POST
@so_administrador
def alternar_acesso(request, pk):
    alvo = _administravel(request, pk)
    if alvo == request.user:
        messages.error(request, "Você não pode desativar o próprio acesso.")
    else:
        alvo.is_active = not alvo.is_active
        alvo.save(update_fields=["is_active"])
        estado = "reativado" if alvo.is_active else "desativado"
        messages.success(request, f"Acesso de {alvo.nome} {estado}.")
    return redirect("usuarios_da", alvo.instituicao_id)


def _exclui_usuario(alvo):
    try:
        with transaction.atomic():
            alvo.delete()
    except ProtectedError:
        alvo.excluido, alvo.is_active = True, False
        # Libera o login para outra pessoa. O "#" não é aceito em login digitado.
        alvo.username = f"{alvo.username[:130]}#{alvo.pk}"
        alvo.save(update_fields=["excluido", "is_active", "username"])


@require_POST
@so_administrador
def excluir_usuario(request, pk):
    """Só depois de desativado. Apaga de vez quem nunca mexeu em guia; dos outros, o
    cadastro fica escondido, porque o histórico das guias depende dele."""
    alvo = _administravel(request, pk, is_active=False)
    nome, instituicao = alvo.nome, alvo.instituicao_id
    _exclui_usuario(alvo)
    messages.success(request, f"Usuário {nome} excluído.")
    return redirect("usuarios_da", instituicao)


PRAZO_DA_EXCLUSAO = 5 * 60  # segundos entre a senha e a palavra


def _a_excluir(request, pk):
    instituicao = get_object_or_404(Instituicao, pk=pk, excluida=False)
    if instituicao.do_mestre:
        raise PermissionDenied
    guias = Guia.objects.filter(Q(cartorio=instituicao) | Q(destino=instituicao))
    return instituicao, {
        "instituicao": instituicao,
        "usuarios": instituicao.usuarios.filter(excluido=False).count(),
        "guias": guias.count(),
        "em_andamento": guias.filter(etapa__in=EM_ANDAMENTO).count(),
    }


@so_mestre
@sensitive_post_parameters("senha")
def excluir_instituicao(request, pk):
    """Primeira confirmação: a senha de quem está excluindo."""
    instituicao, resumo = _a_excluir(request, pk)
    form = SenhaForm(request.POST or None, usuario=request.user)
    if request.method == "POST":
        if form.is_valid():
            request.session["exclusao"] = [instituicao.pk, time.time() + PRAZO_DA_EXCLUSAO]
            return redirect("concluir_exclusao", pk)
        request.user.refresh_from_db()
        if request.user.bloqueado_ate and request.user.bloqueado_ate > timezone.now():
            logout(request)
            return redirect("entrar")
    return render(request, "excluir_instituicao.html", resumo | {"form": form})


@so_mestre
def concluir_exclusao(request, pk):
    """Segunda: a palavra. Sem a senha conferida há pouco, volta para a primeira."""
    instituicao, resumo = _a_excluir(request, pk)
    qual, ate = request.session.get("exclusao", (None, 0))
    if qual != instituicao.pk or time.time() > ate:
        return redirect("excluir_instituicao", pk)
    form = PalavraForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        nome = instituicao.nome
        del request.session["exclusao"]
        _exclui_instituicao(instituicao)
        messages.success(request, f"{nome}: instituição excluída.")
        return redirect("usuarios")
    return render(request, "excluir_instituicao.html",
                  resumo | {"form": form, "ultima": True})


@transaction.atomic
def _exclui_instituicao(instituicao):
    """Apaga de vez se não houver guia. Havendo, esconde: a guia também é da outra
    ponta, que continua a vê-la. Em nenhum caso sobra acesso nem senha da Tri7."""
    ConexaoTri7.objects.filter(cartorio=instituicao).delete()
    for usuario in instituicao.usuarios.filter(excluido=False):
        _exclui_usuario(usuario)
    try:
        with transaction.atomic():
            instituicao.delete()
    except ProtectedError:
        # Solta o CNPJ e o CNS, para poder ser cadastrada de novo um dia.
        instituicao.excluida, instituicao.cnpj, instituicao.cns = True, None, None
        instituicao.save()


class TrocarSenha(PasswordChangeView):
    template_name = "trocar_senha.html"
    success_url = reverse_lazy("lista")

    def form_valid(self, form):
        form.user.trocar_senha = False  # form.save() grava o usuário inteiro
        messages.success(self.request, "Senha alterada.")
        return super().form_valid(form)
