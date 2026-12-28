from datetime import timedelta

from django import forms
from django.conf import settings
from django.contrib.auth.forms import AuthenticationForm
from django.db.models import F
from django.utils import timezone

from .models import PERFIS, Guia, Poder, Servico, Usuario

TENTATIVAS = 5
BLOQUEIO = timedelta(minutes=15)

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
            widget=forms.TextInput(attrs={"inputmode": "decimal", "placeholder": "0,00"}),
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
            "protocolo", "servico", "adquirente", "transmitente",
            "matricula", "inscricao", "valor_declarado",
        ]

    def dados(self):
        return {c: self.cleaned_data[c] for c in self.Meta.fields}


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


class UsuarioForm(forms.ModelForm):
    orgao = forms.ChoiceField(label="Perfil")
    administra = forms.ChoiceField(label="Poderes", required=False)
    first_name = forms.CharField(label="Nome", max_length=150)
    last_name = forms.CharField(label="Sobrenome", max_length=150)

    class Meta:
        model = Usuario
        fields = ["orgao", "first_name", "last_name", "username", "administra"]
        help_texts = {"username": ""}

    def __init__(self, *args, quem, **kw):
        super().__init__(*args, **kw)
        # Só oferece, e só aceita, o que cabe no poder de quem está cadastrando.
        perfis = [(o.value, nome) for o, nome in PERFIS.items() if o in quem.alcance]
        if len(perfis) > 1:
            perfis.insert(0, ("", "Selecione"))
        self.fields["orgao"].choices = perfis
        self.fields["administra"].choices = [
            (p.value, p.label) for p in Poder if p.alcance <= quem.alcance
        ]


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
            alvo.update(falhas=F("falhas") + 1)
            alvo.filter(falhas__gte=TENTATIVAS).update(
                falhas=0, bloqueado_ate=timezone.now() + BLOQUEIO
            )
            raise
        alvo.update(falhas=0, bloqueado_ate=None)
        return dados
