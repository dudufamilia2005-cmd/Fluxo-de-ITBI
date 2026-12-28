from django.db import migrations, models


def converte(apps, schema_editor):
    Usuario = apps.get_model("guias", "Usuario")
    antigos = Usuario.objects.filter(administrador=True)
    antigos.filter(orgao="cartorio").update(administra="todos")
    antigos.filter(orgao="prefeitura").update(administra="prefeitura")


def desfaz(apps, schema_editor):
    Usuario = apps.get_model("guias", "Usuario")
    Usuario.objects.exclude(administra="").update(administrador=True)


class Migration(migrations.Migration):
    dependencies = [("guias", "0002_protocolo_e_servico")]

    operations = [
        migrations.AddField(
            model_name="usuario",
            name="administra",
            field=models.CharField(
                blank=True,
                choices=[
                    ("", "Não administra usuários"),
                    ("prefeitura", "Pode administrar os servidores da Prefeitura"),
                    ("cartorio", "Pode administrar os escreventes"),
                    ("todos", "Pode administrar todos os usuários"),
                ],
                default="",
                max_length=10,
                verbose_name="poderes",
            ),
        ),
        migrations.RunPython(converte, desfaz),
        migrations.RemoveField(model_name="usuario", name="administrador"),
    ]
