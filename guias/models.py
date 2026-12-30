from pathlib import Path
from uuid import uuid4

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone


class Instituicao(models.Model):
    class Tipo(models.TextChoices):
        CARTORIO = "cartorio", "Cartórios"
        OUTRO = "outro", "Outros"

    # É o tipo que diz o lado no fluxo: cartório envia e conclui; os outros (a
    # prefeitura) recebem e avaliam.
    tipo = models.CharField(max_length=10, choices=Tipo)
    nome = models.CharField(max_length=200)
    # Nulos só nas duas instituições que nascem com o sistema, até serem preenchidos.
    cnpj = models.CharField(
        "CNPJ", max_length=18, unique=True, null=True,
        error_messages={"unique": "Já há uma instituição com este CNPJ."},
    )
    cns = models.CharField(
        "CNS", max_length=8, unique=True, null=True,
        error_messages={"unique": "Já há um cartório com este CNS."},
    )

    # Com guia no nome dela não se apaga: some das telas, e o histórico a guarda.
    excluida = models.BooleanField("excluída", default=False)

    class Meta:
        ordering = ["tipo", "nome"]

    def __str__(self):
        return self.nome

    @property
    def cartorio(self):
        return self.tipo == self.Tipo.CARTORIO

    @property
    def do_mestre(self):
        """Excluí-la deixaria o sistema sem ninguém que o administre."""
        return self.usuarios.filter(administra=Poder.MESTRE).exists()

    @classmethod
    def original(cls):
        """O cartório que nasceu com o sistema, e onde fica o usuário mestre."""
        return cls.objects.filter(tipo=cls.Tipo.CARTORIO).earliest("pk")


class Poder(models.TextChoices):
    NENHUM = "", "Não administra usuários"
    PROPRIA = "propria", "Pode administrar os usuários desta instituição"
    # O primeiro nasce por comando; os outros, nomeados por ele (views.nomeia_mestres).
    MESTRE = "mestre", "Usuário mestre"


class Usuario(AbstractUser):
    instituicao = models.ForeignKey(
        Instituicao, models.PROTECT, verbose_name="instituição", related_name="usuarios"
    )
    administra = models.CharField(
        "poderes", max_length=10, choices=Poder, default=Poder.NENHUM, blank=True
    )
    # Para quem deixa de ser mestre voltar a ser o que era.
    poder_anterior = models.CharField(max_length=10, choices=Poder, default="", blank=True)
    # Quem já mexeu em guia não se apaga: some das telas, e o histórico guarda o nome.
    excluido = models.BooleanField("excluído", default=False)
    trocar_senha = models.BooleanField(default=True)
    falhas = models.PositiveSmallIntegerField(default=0)
    bloqueado_ate = models.DateTimeField(null=True, blank=True)

    @property
    def nome(self):
        return self.get_full_name() or self.username

    @property
    def mestre(self):
        return self.administra == Poder.MESTRE

    def administra_em(self, instituicao):
        return self.mestre or (
            self.administra == Poder.PROPRIA and self.instituicao_id == instituicao.pk
        )

    def pode_administrar(self, alvo):
        """O mestre fica fora do alcance dos demais, mesmo sendo colega de instituição:
        senão bastaria redefinir a senha dele para tomar o seu poder."""
        return self.administra_em(alvo.instituicao) and (self.mestre or not alvo.mestre)

    @property
    def do_cartorio(self):
        return self.instituicao.cartorio

    @property
    def da_prefeitura(self):
        return not self.do_cartorio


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
    # As duas pontas. Só os usuários delas veem a guia (views.visiveis).
    cartorio = models.ForeignKey(Instituicao, models.PROTECT, related_name="+")
    destino = models.ForeignKey(
        Instituicao, models.PROTECT, verbose_name="enviar para", related_name="+"
    )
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


class ConexaoTri7(models.Model):
    cartorio = models.OneToOneField(Instituicao, on_delete=models.CASCADE)
    url = models.URLField()
    credenciais = models.BinaryField()
    atualizada = models.DateTimeField(auto_now=True)
