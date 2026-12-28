from pathlib import Path
from uuid import uuid4

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone


class Orgao(models.TextChoices):
    CARTORIO = "cartorio", "Cartório"
    PREFEITURA = "prefeitura", "Prefeitura"


# Como cada pessoa é chamada no cadastro, conforme o órgão em que trabalha.
PERFIS = {
    Orgao.CARTORIO: "Escrevente",
    Orgao.PREFEITURA: "Servidor da Prefeitura",
}


class Poder(models.TextChoices):
    NENHUM = "", "Não administra usuários"
    PREFEITURA = "prefeitura", "Pode administrar os servidores da Prefeitura"
    CARTORIO = "cartorio", "Pode administrar os escreventes"
    TODOS = "todos", "Pode administrar todos os usuários"

    @property
    def alcance(self):
        """Os órgãos cujos usuários este poder administra."""
        if self == Poder.TODOS:
            return frozenset(Orgao)
        return frozenset([Orgao(self.value)]) if self.value else frozenset()


class Usuario(AbstractUser):
    orgao = models.CharField("órgão", max_length=10, choices=Orgao)
    administra = models.CharField(
        "poderes", max_length=10, choices=Poder, default=Poder.NENHUM, blank=True
    )
    trocar_senha = models.BooleanField(default=True)
    falhas = models.PositiveSmallIntegerField(default=0)
    bloqueado_ate = models.DateTimeField(null=True, blank=True)

    @property
    def nome(self):
        return self.get_full_name() or self.username

    @property
    def alcance(self):
        return Poder(self.administra).alcance

    def pode_administrar(self, alvo):
        """Nem basta alcançar o órgão: quem pode mais fica fora do alcance de quem
        pode menos, senão bastaria redefinir a senha dele para tomar o seu poder."""
        return alvo.orgao in self.alcance and alvo.alcance <= self.alcance

    @property
    def perfil(self):
        return PERFIS[self.orgao]

    @property
    def do_cartorio(self):
        return self.orgao == Orgao.CARTORIO

    @property
    def da_prefeitura(self):
        return self.orgao == Orgao.PREFEITURA


class Etapa(models.TextChoices):
    ENVIADA = "enviada", "Enviada"
    RECEBIDA = "recebida", "Em análise"
    AVALIADA = "avaliada", "Aguardando pagamento"
    PAGA = "paga", "Pronta para concluir"
    CONCLUIDA = "concluida", "Concluída"
    CANCELADA = "cancelada", "Cancelada"
    EXCLUIDA = "excluida", "Excluída"


CAMINHO = [Etapa.ENVIADA, Etapa.RECEBIDA, Etapa.AVALIADA, Etapa.PAGA, Etapa.CONCLUIDA]
EM_ANDAMENTO = CAMINHO[:-1]
NA_PREFEITURA = [Etapa.RECEBIDA, Etapa.AVALIADA, Etapa.PAGA]


class Servico(models.TextChoices):
    ESCRITURA = "escritura", "Escritura - Venda e Compra"
    CONTRATO = "contrato", "Contrato - Venda e Compra"
    AVALIACAO = "avaliacao", "Guia Apenas para Avaliação - Sem cobrança"


class Guia(models.Model):
    # Como as pessoas chamam a guia. Pode repetir: um protocolo pode ter mais de
    # um imóvel, e uma guia cancelada pode ser reenviada.
    protocolo = models.CharField("número do protocolo", max_length=30)
    # Vazio só nas guias anteriores à existência do campo.
    servico = models.CharField(
        "tipo de serviço", max_length=10, choices=Servico, default=""
    )
    adquirente = models.CharField(max_length=200)
    transmitente = models.CharField(max_length=200)
    matricula = models.CharField("matrícula", max_length=30)
    inscricao = models.CharField("inscrição municipal", max_length=40, blank=True)
    valor_declarado = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    valor_avaliado = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    valor_imposto = models.DecimalField(
        "valor do imposto", max_digits=14, decimal_places=2, null=True, blank=True
    )
    etapa = models.CharField(max_length=10, choices=Etapa, default=Etapa.ENVIADA)
    etapa_desde = models.DateTimeField(default=timezone.now)
    # O que o cartório pediu para refazer; o próximo avanço da guia o apaga.
    correcao = models.TextField("correção pedida", blank=True)
    criada_em = models.DateTimeField(auto_now_add=True)
    criada_por = models.ForeignKey(Usuario, models.PROTECT, related_name="+")

    class Meta:
        indexes = [models.Index(fields=["etapa", "etapa_desde"])]

    def __str__(self):
        return f"Protocolo {self.protocolo}" if self.protocolo else "Sem protocolo"

    @property
    def cobra(self):
        """Guia só para avaliação não gera imposto nem comprovante."""
        return self.servico != Servico.AVALIACAO

    @property
    def dias_na_etapa(self):
        hoje = timezone.localdate()
        return (hoje - timezone.localdate(self.etapa_desde)).days

    def anexo(self, tipo):
        return self.anexos.filter(tipo=tipo, substituido=False).first()


def _caminho(anexo, nome):
    # O nome dado pelo usuário nunca vira caminho no disco.
    return f"{anexo.guia_id}/{uuid4().hex}{Path(nome).suffix.lower()}"


class Anexo(models.Model):
    class Tipo(models.TextChoices):
        GUIA = "guia", "Guia enviada"
        ASSINADA = "assinada", "Guia assinada pela prefeitura"
        COMPROVANTE = "comprovante", "Comprovante de pagamento"

    guia = models.ForeignKey(Guia, models.PROTECT, related_name="anexos")
    tipo = models.CharField(max_length=12, choices=Tipo)
    arquivo = models.FileField(upload_to=_caminho)
    nome_original = models.CharField(max_length=255)
    mime = models.CharField(max_length=40)
    sha256 = models.CharField(max_length=64)
    # Sem efeito: foi trocado ou devolvido para correção. Continua no histórico.
    substituido = models.BooleanField(default=False)
    enviado_em = models.DateTimeField(auto_now_add=True)
    enviado_por = models.ForeignKey(Usuario, models.PROTECT, related_name="+")

    class Meta:
        ordering = ["enviado_em", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["guia", "tipo"],
                condition=models.Q(substituido=False),
                name="um_anexo_vigente_por_tipo",
            )
        ]


class Evento(models.Model):
    """O histórico. Só se acrescenta; nenhuma tela altera ou apaga."""

    guia = models.ForeignKey(Guia, models.PROTECT, related_name="eventos")
    usuario = models.ForeignKey(Usuario, models.PROTECT, related_name="+")
    acao = models.CharField(max_length=120)
    detalhe = models.TextField(blank=True)
    quando = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-quando", "-pk"]
