from django.db import migrations

CARTORIO = (
    "Cartório do Primeiro Ofício de Tabelionato de Notas e Registro de Imóveis "
    "de Morrinhos-GO"
)
PREFEITURA = "Prefeitura Municipal de Morrinhos-GO"


def preenche(apps, schema_editor):
    Instituicao = apps.get_model("guias", "Instituicao")
    Usuario = apps.get_model("guias", "Usuario")
    cartorio = Instituicao.objects.create(tipo="cartorio", nome=CARTORIO)
    prefeitura = Instituicao.objects.create(tipo="outro", nome=PREFEITURA)
    apps.get_model("guias", "Guia").objects.update(cartorio=cartorio, destino=prefeitura)
    for orgao, instituicao in (("cartorio", cartorio), ("prefeitura", prefeitura)):
        da_casa = Usuario.objects.filter(orgao=orgao)
        da_casa.update(instituicao=instituicao)
        # Poder só sobre a outra ponta deixou de existir: vira nenhum, e não um poder
        # sobre os colegas que a pessoa não tinha.
        da_casa.exclude(administra__in=["todos", orgao]).update(administra="")
        da_casa.filter(administra=orgao).update(administra="propria")
        da_casa.filter(administra="todos").update(administra="mestre")


class Migration(migrations.Migration):
    dependencies = [("guias", "0005_instituicoes")]

    operations = [migrations.RunPython(preenche)]
