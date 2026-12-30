from django.contrib.auth.views import LoginView, LogoutView
from django.urls import path

from . import views
from .forms import EntrarForm

urlpatterns = [
    path("conexao/", views.conexao, name="conexao"),
    path("", views.lista, name="lista"),
    path("guias/nova/protocolo/", views.protocolo, name="protocolo"),
    path("guias/nova/", views.nova, name="nova"),
    path("guias/<int:pk>/", views.guia, name="guia"),
    path("guias/<int:pk>/receber/", views.receber, name="receber"),
    path("guias/<int:pk>/devolver/", views.devolver, name="devolver"),
    path("guias/<int:pk>/comprovar/", views.comprovar, name="comprovar"),
    path("guias/<int:pk>/concluir/", views.concluir, name="concluir"),
    path("guias/<int:pk>/excluir/", views.excluir, name="excluir"),
    path("guias/<int:pk>/voltar/", views.voltar, name="voltar"),
    path("guias/<int:pk>/cancelar/", views.cancelar, name="cancelar"),
    path("anexos/<int:pk>/", views.anexo, name="anexo"),
    path("usuarios/", views.usuarios, name="usuarios"),
    path("usuarios/mestres/", views.nomeia_mestres, name="nomeia_mestres"),
    path("instituicoes/nova/", views.nova_instituicao, name="nova_instituicao"),
    path("instituicoes/nova/<str:tipo>/", views.cadastra_instituicao,
         name="cadastra_instituicao"),
    path("instituicoes/<int:pk>/", views.usuarios_da, name="usuarios_da"),
    path("instituicoes/<int:pk>/dados/", views.edita_instituicao,
         name="edita_instituicao"),
    path("instituicoes/<int:pk>/excluir/", views.excluir_instituicao,
         name="excluir_instituicao"),
    path("instituicoes/<int:pk>/excluir/concluir/", views.concluir_exclusao,
         name="concluir_exclusao"),
    path("usuarios/<int:pk>/senha/", views.redefinir_senha, name="redefinir_senha"),
    path("usuarios/<int:pk>/acesso/", views.alternar_acesso, name="alternar_acesso"),
    path("usuarios/<int:pk>/excluir/", views.excluir_usuario, name="excluir_usuario"),
    path("senha/", views.TrocarSenha.as_view(), name="trocar_senha"),
    path("sair/", LogoutView.as_view(), name="sair"),
    path("entrar/", LoginView.as_view(
        template_name="entrar.html", authentication_form=EntrarForm,
        redirect_authenticated_user=True,
    ), name="entrar"),
]
