from django.shortcuts import redirect
from django.urls import reverse


class TrocaDeSenha:
    """Senha provisória só serve para uma coisa: escolher a definitiva."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated and request.user.trocar_senha:
            if request.path not in (reverse("trocar_senha"), reverse("sair")):
                return redirect("trocar_senha")
        return self.get_response(request)
