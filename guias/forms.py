from datetime import timedelta

from django import forms
from django.conf import settings
from django.contrib.auth.forms import AuthenticationForm
from django.db.models import F
from django.utils import timezone

from . import formatos
from .models import Guia, Instituicao, Poder, Servico, Usuario

TENTATIVAS = 5
BLOQUEIO = timedelta(minutes=15)

SO_NUMERO = {"data-mascara": "numero", "inputmode": "numeric"}

PDF = {b"%PDF-": ("application/pdf", ".pdf")}
IMAGENS = {
    b"\xff\xd8\xff": ("image/jpeg", ".jpg"),
    b"\x89PNG\r\n\x1a\n": ("image/png", ".png"),
}


class ArquivoField(forms.FileField):
    """Confere o conteúdo, não a extensão: é ele que o navegador vai abrir."""

    def __init__(self, *, imagens=False, **kw):
        self.tipos = PDF | IMAGENS if imagens else PDF
        self.descricao = "PDF, JPG ou PNG" if imagens else "PDF"
        aceita = ",".join(ext for _, ext in self.tipos.values())
        kw.setdefault("widget", forms.FileInput(
            attrs={"accept": aceita, "data-maximo-mb": settings.ENVIO_MAXIMO_MB}
        ))
        super().__init__(**kw)

    def clean(self, dado, inicial=None):
        arquivo = super().clean(dado, inicial)
        if not arquivo:
            return None
        if arquivo.size > settings.ENVIO_MAXIMO_MB * 1024 * 1024:
            raise forms.ValidationError(
                f"O arquivo passa de {settings.ENVIO_MAXIMO_MB} MB."
            )
        inicio = arquivo.read(16)
        arquivo.seek(0)
        for assinatura, (mime, extensao) in self.tipos.items():
            if inicio.startswith(assinatura):
                arquivo.mime = mime
                if not arquivo.name.lower().endswith(extensao):
                    arquivo.name += extensao
                return arquivo
        raise forms.ValidationError(f"O arquivo precisa ser {self.descricao}.")


class ValorField(forms.DecimalField):
    """Aceita como se escreve aqui: 250.000,00, com ou sem R$."""

    def __init__(self, **kw):
        super().__init__(
            max_digits=14, decimal_places=2, min_value=0, localize=True,
            widget=forms.TextInput(attrs={
                "inputmode": "decimal", "placeholder": "0,00", "data-mascara": "valor",
            }),
            **kw,
        )

    def to_python(self, valor):
        if isinstance(valor, str):
            valor = valor.replace("R$", "").replace("\xa0", "").replace(" ", "")
        return super().to_python(valor)


class GuiaForm(forms.ModelForm):
    # Sem opção pré-escolhida: o tipo decide se haverá cobrança.
    servico = forms.ChoiceField(
        label="Tipo de serviço", choices=[("", "Selecione"), *Servico.choices]
    )
    valor_declarado = ValorField(label="Valor declarado", required=False)
    arquivo = ArquivoField(label="Guia de ITBI (PDF)")

    class Meta:
        model = Guia
        fields = [
            "destino", "protocolo", "servico", "adquirente", "transmitente",
            "matricula", "inscricao", "valor_declarado",
        ]
        widgets = {
            "protocolo": forms.TextInput(attrs=SO_NUMERO),
            "matricula": forms.TextInput(attrs=SO_NUMERO),
            "inscricao": forms.TextInput(attrs={"data-mascara": "inscricao"}),
        }

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        destinos = Instituicao.objects.filter(
            tipo=Instituicao.Tipo.OUTRO, excluida=False
        )
        self.fields["destino"].queryset = destinos
        self.fields["destino"].empty_label = "Selecione"
        # Enquanto só houver uma prefeitura, não há o que perguntar.
        self.destino_unico = destinos.get() if destinos.count() == 1 else None
        if self.destino_unico:
            del self.fields["destino"]

    def clean_protocolo(self):
        return formatos.numero(self.cleaned_data["protocolo"])

    def clean_matricula(self):
        return formatos.numero(self.cleaned_data["matricula"])

    def clean_inscricao(self):
        # A pontuação que a pessoa digitou é a da prefeitura: "1.02.003" fica assim.
        inscricao = self.cleaned_data["inscricao"]
        return formatos.milhar(inscricao) if inscricao.isdecimal() else inscricao

    def dados(self):
        dados = {c: self.cleaned_data[c] for c in self.Meta.fields if c in self.fields}
        return {"destino": self.destino_unico} | dados


class FormDaGuia(forms.Form):
    def __init__(self, *args, guia, **kw):
        super().__init__(*args, **kw)
        self.guia = guia


class DevolucaoForm(FormDaGuia):
    avaliado = ValorField(label="Valor avaliado")
    imposto = ValorField(label="Valor do imposto", required=False)
    assinada = ArquivoField(label="Guia assinada (PDF)")

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        if not self.guia.cobra:
            del self.fields["imposto"]


class ComprovanteForm(FormDaGuia):
    comprovante = ArquivoField(label="Comprovante do DUAM", imagens=True)


class CancelamentoForm(FormDaGuia):
    motivo = forms.CharField(max_length=500, widget=forms.Textarea(attrs={"rows": 2}))


class CorrecaoForm(FormDaGuia):
    motivo = forms.CharField(
        label="O que precisa ser corrigido", max_length=500,
        widget=forms.Textarea(attrs={"rows": 2}),
    )

    def __init__(self, *args, **kw):
        # Divide a página com o cancelamento, que também tem um campo "motivo".
        super().__init__(*args, auto_id="correcao_%s", **kw)


class InstituicaoForm(forms.ModelForm):
    cnpj = forms.CharField(label="CNPJ", widget=forms.TextInput(
        attrs={"data-mascara": "cnpj", "placeholder": "00.000.000/0000-00"}
    ))
    cns = forms.CharField(label="CNS", widget=forms.TextInput(
        attrs={"data-mascara": "cns", "placeholder": "00.000-0", "inputmode": "numeric"}
    ))

    class Meta:
        model = Instituicao
        fields = ["cnpj", "cns", "nome"]

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        if self.instance.cartorio:
            self.fields["nome"].label = "Nome do cartório"
        else:
            del self.fields["cns"]

    def clean_cnpj(self):
        return formatos.cnpj(self.cleaned_data["cnpj"])

    def clean_cns(self):
        return formatos.cns(self.cleaned_data["cns"])


class UsuarioForm(forms.ModelForm):
    """A instituição vem da tela em que se está, no `instance`, e não do formulário."""

    administra = forms.ChoiceField(label="Poderes", required=False, choices=[
        (p.value, p.label) for p in (Poder.NENHUM, Poder.PROPRIA)
    ])
    first_name = forms.CharField(label="Nome", max_length=150)
    last_name = forms.CharField(label="Sobrenome", max_length=150)

    class Meta:
        model = Usuario
        fields = ["first_name", "last_name", "username", "administra"]
        help_texts = {"username": ""}


def conta_falha(alvo):
    """Cinco erros seguidos bloqueiam. `alvo` é um queryset com o usuário."""
    alvo.update(falhas=F("falhas") + 1)
    alvo.filter(falhas__gte=TENTATIVAS).update(
        falhas=0, bloqueado_ate=timezone.now() + BLOQUEIO
    )


class SenhaForm(forms.Form):
    senha = forms.CharField(label="Sua senha", strip=False, widget=forms.PasswordInput(
        attrs={"autocomplete": "current-password", "autofocus": True}
    ))

    def __init__(self, *args, usuario, **kw):
        super().__init__(*args, **kw)
        self.usuario = usuario

    def clean_senha(self):
        if not self.usuario.check_password(self.cleaned_data["senha"]):
            if not settings.DEMO:
                conta_falha(Usuario.objects.filter(pk=self.usuario.pk))
            raise forms.ValidationError("Senha incorreta.")
        return ""


class PalavraForm(forms.Form):
    palavra = forms.CharField(
        label="Digite a palavra Excluir para concluir",
        widget=forms.TextInput(attrs={"autocomplete": "off", "autofocus": True}),
    )

    def clean_palavra(self):
        if self.cleaned_data["palavra"].casefold() != "excluir":
            raise forms.ValidationError("Digite exatamente: Excluir")
        return ""


class EntrarForm(AuthenticationForm):
    """Cinco erros seguidos bloqueiam o usuário por quinze minutos.

    Menos na demonstração: lá as senhas são públicas, e o bloqueio só serviria para
    deixar alguém de fora no meio da apresentação.
    """

    def clean(self):
        if settings.DEMO:
            return super().clean()
        alvo = Usuario.objects.filter(username=self.cleaned_data.get("username"))
        if alvo.filter(bloqueado_ate__gt=timezone.now()).exists():
            raise forms.ValidationError(
                "Muitas tentativas. Aguarde 15 minutos ou fale com o administrador."
            )
        try:
            dados = super().clean()
        except forms.ValidationError:
            conta_falha(alvo)
            raise
        alvo.update(falhas=0, bloqueado_ate=None)
        return dados


class EnderecoTri7Form(forms.Form):
    url = forms.RegexField(
        label="Endereço da API v2", max_length=200,
        regex=r"\Ahttps://[a-z0-9][a-z0-9-]*-v2-api\.tri7-gsti\.com\.br/?\Z",
        widget=forms.URLInput(attrs={"placeholder": "https://seu-cartorio-v2-api.tri7-gsti.com.br"}),
        error_messages={"invalid": "Use o endereço HTTPS da Tri7 v2, sem o caminho da consulta."},
    )

    def clean_url(self):
        return self.cleaned_data["url"].rstrip("/")


class ConexaoTri7Form(EnderecoTri7Form):
    cliente = forms.CharField(label="Client ID", max_length=256,
                              widget=forms.TextInput(attrs={"autocomplete": "off"}))
    segredo = forms.CharField(label="Client Secret", max_length=512, strip=False,
                              widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))


class ConsultaTemporariaForm(EnderecoTri7Form):
    token = forms.RegexField(regex=r"\A[A-Za-z0-9._~+/-]+=*\Z", max_length=16384)
