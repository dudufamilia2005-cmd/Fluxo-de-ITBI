"""Primeira de três: criar, preencher e só então exigir. O Postgres não deixa
alterar uma tabela na mesma transação em que os dados dela mudaram."""
import django.db.models.deletion
from django.db import migrations, models


def liga(rotulo="", nome="+"):
    return models.ForeignKey(
        null=True, on_delete=django.db.models.deletion.PROTECT, related_name=nome,
        to="guias.instituicao", **({"verbose_name": rotulo} if rotulo else {}),
    )


class Migration(migrations.Migration):
    dependencies = [("guias", "0004_correcao")]

    operations = [
        migrations.CreateModel(
            name="Instituicao",
            fields=[
                ("id", models.BigAutoField(
                    auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                )),
                ("tipo", models.CharField(
                    choices=[("cartorio", "Cartórios"), ("outro", "Outros")], max_length=10
                )),
                ("nome", models.CharField(max_length=200)),
                ("cnpj", models.CharField(
                    error_messages={"unique": "Já há uma instituição com este CNPJ."},
                    max_length=18, null=True, unique=True, verbose_name="CNPJ",
                )),
                ("cns", models.CharField(
                    error_messages={"unique": "Já há um cartório com este CNS."},
                    max_length=8, null=True, unique=True, verbose_name="CNS",
                )),
            ],
            options={"ordering": ["tipo", "nome"]},
        ),
        migrations.AddField("usuario", "instituicao", liga("instituição", "usuarios")),
        migrations.AddField("guia", "cartorio", liga()),
        migrations.AddField("guia", "destino", liga("enviar para")),
    ]
