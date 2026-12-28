"""O que não pode quebrar: quem vê o quê, quem faz o quê, e em que etapa."""
import shutil
import tempfile
import threading
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer

from django.core.files.uploadedfile import SimpleUploadedFile
from django.contrib.auth.hashers import check_password, make_password
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from . import fluxo
from .armazenamento import SupabaseStorage
from .management.commands.semeia_teste import pdf
from .models import Anexo, Etapa, Guia, Orgao, Poder, Servico, Usuario

SENHA = "senha-de-teste-1"


class Base(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pasta = tempfile.mkdtemp()
        cls.troca = override_settings(MEDIA_ROOT=cls.pasta)
        cls.troca.enable()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls.troca.disable()
        shutil.rmtree(cls.pasta, ignore_errors=True)

    @classmethod
    def setUpTestData(cls):
        def cria(login, orgao, **kw):
            return Usuario.objects.create_user(
                login, password=SENHA, orgao=orgao, **{"trocar_senha": False, **kw}
            )

        cls.cartorio = cria("cartorio", Orgao.CARTORIO, administra=Poder.TODOS)
        cls.prefeitura = cria("prefeitura", Orgao.PREFEITURA, administra=Poder.PREFEITURA)
        cls.comum = cria("comum", Orgao.CARTORIO)

    def guia(self, etapa=Etapa.ENVIADA, servico=Servico.ESCRITURA):
        guia = fluxo.envia(self.cartorio, {
            "protocolo": "187.491", "servico": servico,
            "adquirente": "Fulana", "transmitente": "Beltrano", "matricula": "26.714",
        }, pdf("guia"))
        if etapa != Etapa.ENVIADA:
            fluxo.recebe(guia, self.prefeitura)
        if etapa in (Etapa.AVALIADA, Etapa.PAGA):
            fluxo.devolve(guia, self.prefeitura, avaliado=Decimal("100"),
                          assinada=pdf("assinada"))
        if etapa == Etapa.PAGA:
            fluxo.comprova(guia, self.cartorio, pdf("duam"))
        guia.refresh_from_db()
        self.assertEqual(guia.etapa, etapa)
        return guia

    def posta(self, usuario, nome, guia, **dados):
        self.client.force_login(usuario)
        resposta = self.client.post(reverse(nome, args=[guia.pk]), dados)
        guia.refresh_from_db()
        return resposta


class Fluxo(Base):
    def test_caminho_completo_pela_tela(self):
        self.client.force_login(self.cartorio)
        r = self.client.post(reverse("nova"), {
            "protocolo": "187.500", "servico": "contrato",
            "adquirente": "Fulana", "transmitente": "Beltrano", "matricula": "1",
            "valor_declarado": "R$ 250.000,00", "arquivo": pdf("guia"),
        })
        guia = Guia.objects.get()
        self.assertRedirects(r, reverse("guia", args=[guia.pk]))
        self.assertEqual(guia.valor_declarado, Decimal("250000.00"))
        self.posta(self.prefeitura, "receber", guia)
        self.assertEqual(guia.etapa, Etapa.RECEBIDA)
        self.posta(self.prefeitura, "devolver", guia, avaliado="300.000,00",
                   imposto="6.000,00", assinada=pdf("a"))
        self.assertEqual(
            (guia.etapa, guia.valor_avaliado), (Etapa.AVALIADA, Decimal("300000"))
        )
        self.posta(self.prefeitura, "comprovar", guia, comprovante=pdf("c"))
        self.assertEqual(guia.etapa, Etapa.PAGA)
        self.posta(self.cartorio, "concluir", guia)
        self.assertEqual(guia.etapa, Etapa.CONCLUIDA)

    def test_prefeitura_ve_uma_opcao_por_fase(self):
        campos = {
            Etapa.ENVIADA: set(), Etapa.RECEBIDA: {"assinada"},
            Etapa.AVALIADA: {"comprovante"}, Etapa.PAGA: set(),
        }
        self.client.force_login(self.prefeitura)
        for etapa, esperado in campos.items():
            with self.subTest(etapa):
                guia = self.guia(etapa)
                self.client.force_login(self.prefeitura)
                html = self.client.get(reverse("guia", args=[guia.pk])).content.decode()
                vistos = {c for c in ("assinada", "comprovante") if f'name="{c}"' in html}
                self.assertEqual(vistos, esperado)

    def test_envio_fora_da_fase_e_recusado(self):
        guia = self.guia(Etapa.RECEBIDA)
        for quem in (self.prefeitura, self.cartorio):
            self.posta(quem, "comprovar", guia, comprovante=pdf("c"))
            self.assertEqual((guia.etapa, guia.anexos.count()), (Etapa.RECEBIDA, 1))
        guia = self.guia(Etapa.AVALIADA)
        self.posta(self.prefeitura, "devolver", guia, avaliado="1,00", assinada=pdf("a"))
        self.assertEqual(guia.valor_avaliado, Decimal("100"))
        guia = self.guia(Etapa.PAGA)
        self.posta(self.prefeitura, "comprovar", guia, comprovante=pdf("c"))
        self.assertEqual(guia.anexos.count(), 3)

    def test_avaliacao_incompleta_avisa_em_vez_de_ficar_parada(self):
        guia = self.guia(Etapa.RECEBIDA)
        r = self.posta(self.prefeitura, "devolver", guia, avaliado="100,00")
        self.assertEqual(set(r.context["devolucao"].errors), {"assinada"})
        r = self.posta(self.prefeitura, "devolver", guia, assinada=pdf("a"))
        self.assertEqual(set(r.context["devolucao"].errors), {"avaliado"})
        self.assertEqual((guia.etapa, guia.anexos.count()), (Etapa.RECEBIDA, 1))

    def test_so_conclui_com_comprovante(self):
        guia = self.guia(Etapa.AVALIADA)
        self.posta(self.cartorio, "concluir", guia)
        self.assertEqual(guia.etapa, Etapa.AVALIADA)

    def test_excluir_so_antes_do_recebimento(self):
        guia = self.guia()
        self.posta(self.cartorio, "excluir", guia)
        self.assertEqual(guia.etapa, Etapa.EXCLUIDA)
        self.assertEqual(guia.eventos.first().usuario, self.cartorio)
        for etapa in (Etapa.RECEBIDA, Etapa.AVALIADA, Etapa.PAGA):
            guia = self.guia(etapa)
            self.posta(self.cartorio, "excluir", guia)
            self.assertEqual(guia.etapa, etapa)

    def test_objeto_velho_na_memoria_nao_vale(self):
        """O cartório abriu a tela antes; a prefeitura recebeu nesse meio-tempo."""
        guia = self.guia()
        velha = Guia.objects.get(pk=guia.pk)
        fluxo.recebe(guia, self.prefeitura)
        with self.assertRaises(fluxo.FluxoInvalido):
            fluxo.exclui(velha, self.cartorio)

    def test_cancelar_exige_motivo_e_recebimento(self):
        guia = self.guia(Etapa.RECEBIDA)
        self.assertEqual(self.posta(self.cartorio, "cancelar", guia).status_code, 422)
        self.assertEqual(guia.etapa, Etapa.RECEBIDA)
        self.posta(self.cartorio, "cancelar", guia, motivo="Desistência")
        self.assertEqual(guia.etapa, Etapa.CANCELADA)
        self.assertEqual(guia.eventos.first().detalhe, "Desistência")
        enviada = self.guia()
        self.posta(self.cartorio, "cancelar", enviada, motivo="x")
        self.assertEqual(enviada.etapa, Etapa.ENVIADA)

    def test_concluida_nao_muda_mais(self):
        guia = self.guia(Etapa.PAGA)
        fluxo.conclui(guia, self.cartorio)
        self.posta(self.prefeitura, "devolver", guia, avaliado="1,00", assinada=pdf("a"))
        self.posta(self.cartorio, "comprovar", guia, comprovante=pdf("x"))
        self.posta(self.cartorio, "cancelar", guia, motivo="x")
        self.assertEqual((guia.etapa, guia.valor_avaliado), (Etapa.CONCLUIDA, Decimal("100")))
        self.assertEqual(guia.anexos.count(), 3)

    def test_substituir_guarda_o_anterior(self):
        guia = self.guia(Etapa.PAGA)
        fluxo.comprova(guia, self.cartorio, pdf("outro"))
        tipos = guia.anexos.filter(tipo=Anexo.Tipo.COMPROVANTE)
        self.assertEqual(tipos.count(), 2)
        self.assertEqual(tipos.filter(substituido=False).count(), 1)


class Correcao(Base):
    def test_volta_uma_fase_por_vez_e_a_prefeitura_refaz(self):
        guia = self.guia(Etapa.PAGA)
        self.posta(self.cartorio, "voltar", guia, motivo="Comprovante ilegível")
        self.assertEqual(guia.etapa, Etapa.AVALIADA)
        self.assertIsNone(guia.anexo(Anexo.Tipo.COMPROVANTE))
        self.client.force_login(self.prefeitura)
        pagina = self.client.get(reverse("guia", args=[guia.pk]))
        self.assertContains(pagina, "Comprovante ilegível")
        self.assertContains(self.client.get(reverse("lista")), "Correção pedida")

        self.posta(self.cartorio, "voltar", guia, motivo="Valor trocado")
        self.assertEqual((guia.etapa, guia.correcao), (Etapa.RECEBIDA, "Valor trocado"))
        self.posta(self.prefeitura, "devolver", guia, avaliado="200,00", assinada=pdf("b"))
        self.assertEqual((guia.etapa, guia.correcao), (Etapa.AVALIADA, ""))
        self.assertEqual(guia.valor_avaliado, Decimal("200"))
        self.posta(self.prefeitura, "comprovar", guia, comprovante=pdf("d"))
        self.assertEqual(guia.etapa, Etapa.PAGA)
        self.assertEqual(guia.anexos.count(), 5)  # nada se perdeu do histórico

    def test_avaliacao_sem_cobranca_volta_para_analise(self):
        guia = self.guia(Etapa.RECEBIDA, Servico.AVALIACAO)
        fluxo.devolve(guia, self.prefeitura, avaliado=Decimal("1"), assinada=pdf("a"))
        self.posta(self.cartorio, "voltar", guia, motivo="Falta assinatura")
        self.assertEqual(guia.etapa, Etapa.RECEBIDA)

    def test_exige_motivo_e_fase_com_o_que_corrigir(self):
        guia = self.guia(Etapa.AVALIADA)
        self.assertEqual(self.posta(self.cartorio, "voltar", guia).status_code, 422)
        self.assertEqual(guia.etapa, Etapa.AVALIADA)
        for etapa in (Etapa.ENVIADA, Etapa.RECEBIDA):
            guia = self.guia(etapa)
            self.posta(self.cartorio, "voltar", guia, motivo="x")
            self.assertEqual((guia.etapa, guia.correcao), (etapa, ""))
        guia = self.guia(Etapa.PAGA)
        fluxo.conclui(guia, self.cartorio)
        self.posta(self.cartorio, "voltar", guia, motivo="x")
        self.assertEqual(guia.etapa, Etapa.CONCLUIDA)


class Avaliacao(Base):
    """Guia sem cobrança: não pode ficar esperando um comprovante que não existe."""

    def test_fica_pronta_sem_comprovante_e_conclui(self):
        guia = self.guia(Etapa.RECEBIDA, Servico.AVALIACAO)
        self.posta(self.prefeitura, "devolver", guia, avaliado="100,00", assinada=pdf("a"))
        self.assertEqual(guia.etapa, Etapa.PAGA)
        self.client.force_login(self.cartorio)
        r = self.client.get(reverse("guia", args=[guia.pk]))
        self.assertContains(r, "não tem cobrança")
        self.assertNotContains(r, "Aguardando pagamento")
        self.assertNotContains(r, "Anexar comprovante")
        self.posta(self.cartorio, "concluir", guia)
        self.assertEqual(guia.etapa, Etapa.CONCLUIDA)

    def test_recusa_imposto_e_comprovante(self):
        guia = self.guia(Etapa.RECEBIDA, Servico.AVALIACAO)
        with self.assertRaises(fluxo.FluxoInvalido):
            fluxo.devolve(guia, self.prefeitura, avaliado=Decimal("1"),
                          imposto=Decimal("10"), assinada=pdf("a"))
        fluxo.devolve(guia, self.prefeitura, avaliado=Decimal("1"), assinada=pdf("a"))
        self.posta(self.cartorio, "comprovar", guia, comprovante=pdf("c"))
        self.assertIsNone(guia.valor_imposto)
        self.assertEqual(guia.anexos.count(), 2)


class Envio(Base):
    def test_protocolo_e_servico_sao_obrigatorios(self):
        self.client.force_login(self.cartorio)
        r = self.client.post(reverse("nova"), {
            "adquirente": "a", "transmitente": "b", "matricula": "1", "arquivo": pdf("g"),
        })
        self.assertEqual(set(r.context["form"].errors), {"protocolo", "servico"})

    def test_protocolo_identifica_a_guia(self):
        guia = self.guia()
        self.client.force_login(self.prefeitura)
        self.assertContains(self.client.get(reverse("lista")), "187.491")
        self.assertContains(
            self.client.get(reverse("guia", args=[guia.pk])), "Protocolo 187.491"
        )


class Permissoes(Base):
    def test_cada_orgao_so_faz_o_seu(self):
        casos = [
            (self.cartorio, "receber", Etapa.ENVIADA, {}),
            (self.cartorio, "devolver", Etapa.RECEBIDA,
             {"avaliado": "1", "assinada": pdf("a")}),
            (self.prefeitura, "excluir", Etapa.ENVIADA, {}),
            (self.prefeitura, "cancelar", Etapa.RECEBIDA, {"motivo": "x"}),
            (self.prefeitura, "concluir", Etapa.PAGA, {}),
            (self.prefeitura, "voltar", Etapa.PAGA, {"motivo": "x"}),
        ]
        for usuario, nome, etapa, dados in casos:
            with self.subTest(nome):
                guia = self.guia(etapa)
                self.assertEqual(self.posta(usuario, nome, guia, **dados).status_code, 403)
                self.assertEqual(guia.etapa, etapa)
        self.client.force_login(self.prefeitura)
        self.assertEqual(self.client.get(reverse("nova")).status_code, 403)

    def test_sem_login_nada_abre(self):
        guia = self.guia()
        for url in (reverse("lista"), reverse("guia", args=[guia.pk]),
                    reverse("anexo", args=[guia.anexos.get().pk]), reverse("usuarios")):
            with self.subTest(url):
                self.assertRedirects(self.client.get(url), f"{reverse('entrar')}?next={url}")

    def test_prefeitura_nao_ve_a_excluida_nem_o_anexo(self):
        guia = self.guia()
        anexo = reverse("anexo", args=[guia.anexos.get().pk])
        fluxo.exclui(guia, self.cartorio)
        self.client.force_login(self.prefeitura)
        self.assertEqual(self.client.get(reverse("guia", args=[guia.pk])).status_code, 404)
        self.assertEqual(self.client.get(anexo).status_code, 404)
        self.assertNotContains(self.client.get(reverse("lista") + "?etapa=todas"), "Fulana")
        self.assertNotContains(self.client.get(reverse("lista") + "?etapa=excluida"), "Fulana")
        self.client.force_login(self.cartorio)
        self.assertContains(self.client.get(reverse("lista") + "?etapa=excluida"), "Fulana")

    def cadastra(self, quem, login, **dados):
        self.client.force_login(quem)
        return self.client.post(reverse("usuarios"), {
            "first_name": "N", "last_name": "S", "username": login, **dados,
        })

    def test_cartorio_cadastra_escrevente_ou_servidor(self):
        for orgao, perfil in (("cartorio", "Escrevente"),
                              ("prefeitura", "Servidor da Prefeitura")):
            r = self.cadastra(self.cartorio, f"novo-{orgao}", orgao=orgao)
            self.assertContains(r, perfil)
            novo = Usuario.objects.get(username=f"novo-{orgao}")
            self.assertEqual((novo.orgao, novo.administra), (orgao, ""))
        r = self.cadastra(self.cartorio, "sem-perfil")
        self.assertEqual(set(r.context["form"].errors), {"orgao"})

    def test_prefeitura_cadastra_os_seus_e_so_os_seus(self):
        self.cadastra(self.prefeitura, "servidor", orgao="prefeitura",
                      administra="prefeitura")
        novo = Usuario.objects.get(username="servidor")
        self.assertEqual((novo.orgao, novo.administra), ("prefeitura", "prefeitura"))
        r = self.cadastra(self.prefeitura, "intruso", orgao="cartorio")
        self.assertEqual(set(r.context["form"].errors), {"orgao"})
        self.assertNotContains(self.client.get(reverse("usuarios")), "Escrevente")
        for nome in ("redefinir_senha", "alternar_acesso"):
            r = self.client.post(reverse(nome, args=[self.comum.pk]))
            self.assertEqual(r.status_code, 403)

    def test_ninguem_concede_mais_do_que_tem(self):
        for poder in ("todos", "cartorio"):
            r = self.cadastra(self.prefeitura, "x", orgao="prefeitura", administra=poder)
            self.assertEqual(set(r.context["form"].errors), {"administra"})
        for poder in ("todos", "cartorio", "prefeitura", ""):
            self.cadastra(self.cartorio, f"p-{poder}", orgao="prefeitura", administra=poder)
            self.assertEqual(Usuario.objects.get(username=f"p-{poder}").administra, poder)

    def test_quem_pode_menos_nao_toma_a_senha_de_quem_pode_mais(self):
        chefe = Usuario.objects.create(
            username="chefe", orgao=Orgao.PREFEITURA, administra=Poder.TODOS
        )
        self.client.force_login(self.prefeitura)
        self.assertContains(self.client.get(reverse("usuarios")), "chefe")
        for nome in ("redefinir_senha", "alternar_acesso"):
            r = self.client.post(reverse(nome, args=[chefe.pk]))
            self.assertEqual(r.status_code, 403)
        chefe.refresh_from_db()
        self.assertTrue(chefe.is_active)

    def test_o_poder_nao_depende_do_orgao(self):
        self.comum.administra = Poder.PREFEITURA
        self.comum.save()
        self.cadastra(self.comum, "servidor", orgao="prefeitura")
        self.assertEqual(Usuario.objects.get(username="servidor").orgao, "prefeitura")
        r = self.cadastra(self.comum, "colega", orgao="cartorio")
        self.assertEqual(set(r.context["form"].errors), {"orgao"})

    def test_cartorio_cuida_dos_dois_lados(self):
        self.client.force_login(self.cartorio)
        self.client.post(reverse("alternar_acesso", args=[self.prefeitura.pk]))
        self.prefeitura.refresh_from_db()
        self.assertFalse(self.prefeitura.is_active)

    def test_quem_nao_administra_nao_entra(self):
        self.client.force_login(self.comum)
        self.assertEqual(self.client.get(reverse("usuarios")).status_code, 403)


class Acesso(Base):
    def entra(self, senha, login="comum"):
        return self.client.post(reverse("entrar"), {"username": login, "password": senha})

    def test_cinco_erros_bloqueiam_ate_a_senha_certa(self):
        for _ in range(5):
            self.entra("errada")
        self.assertContains(self.entra(SENHA), "Muitas tentativas")
        self.assertNotIn("_auth_user_id", self.client.session)

    @override_settings(DEMO=True)
    def test_demonstracao_nao_bloqueia_mas_exige_a_senha(self):
        for _ in range(6):
            self.assertEqual(self.entra("errada").status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.entra(SENHA)
        self.assertIn("_auth_user_id", self.client.session)

    def test_senha_provisoria_obriga_a_troca(self):
        self.client.force_login(self.cartorio)
        r = self.client.post(reverse("redefinir_senha", args=[self.comum.pk]))
        self.client.logout()
        self.entra(r.context["senha"])
        self.assertRedirects(self.client.get(reverse("lista")), reverse("trocar_senha"))
        self.client.post(reverse("trocar_senha"), {
            "old_password": r.context["senha"],
            "new_password1": "outra-senha-boa-9", "new_password2": "outra-senha-boa-9",
        })
        self.assertEqual(self.client.get(reverse("lista")).status_code, 200)

    def test_desativado_perde_a_sessao_aberta(self):
        self.client.force_login(self.comum)
        Usuario.objects.filter(pk=self.comum.pk).update(is_active=False)
        self.assertEqual(self.client.get(reverse("lista")).status_code, 302)


class Arquivos(Base):
    def envia(self, arquivo):
        guia = self.guia(Etapa.AVALIADA)
        r = self.posta(self.cartorio, "comprovar", guia, comprovante=arquivo)
        return guia, r

    def test_html_disfarcado_de_pdf_e_recusado(self):
        guia, r = self.envia(SimpleUploadedFile("x.pdf", b"<script>alert(1)</script>"))
        self.assertEqual((r.status_code, guia.etapa), (422, Etapa.AVALIADA))

    def test_foto_vale_como_comprovante_mas_nao_como_guia(self):
        foto = b"\xff\xd8\xff\xe0" + b"0" * 50
        guia, _ = self.envia(SimpleUploadedFile("foto.html", foto))
        self.assertEqual(guia.etapa, Etapa.PAGA)
        anexo = guia.anexo(Anexo.Tipo.COMPROVANTE)
        self.assertTrue(anexo.arquivo.name.endswith(".jpg"))
        r = self.client.get(reverse("anexo", args=[anexo.pk]))
        self.assertEqual(r["Content-Type"], "image/jpeg")
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")
        self.assertEqual(b"".join(r.streaming_content), foto)
        r = self.client.post(reverse("nova"), {
            "protocolo": "1", "servico": "contrato",
            "adquirente": "a", "transmitente": "b", "matricula": "1",
            "arquivo": SimpleUploadedFile("g.pdf", foto),
        })
        self.assertContains(r, "precisa ser PDF")


    def test_supabase_guarda_e_devolve(self):
        """Contra um servidor de mentira: caminho, método e chave de cada chamada."""
        vistos, guardados = [], {}

        class Falso(BaseHTTPRequestHandler):
            def responde(self, corpo=b"{}"):
                vistos.append((self.command, self.path, self.headers["apikey"],
                               self.headers["Authorization"]))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(corpo)

            def do_POST(self):
                tamanho = int(self.headers["Content-Length"])
                guardados[self.path.split("/guias/")[1]] = self.rfile.read(tamanho)
                self.responde()

            def do_GET(self):
                self.responde(guardados[self.path.split("/guias/")[1]])

            def log_message(self, *args):
                pass

        servidor = HTTPServer(("127.0.0.1", 0), Falso)
        self.addCleanup(servidor.server_close)
        self.addCleanup(servidor.shutdown)
        threading.Thread(target=servidor.serve_forever, daemon=True).start()
        nuvem = SupabaseStorage(
            f"http://127.0.0.1:{servidor.server_port}", "sb_secret_x", "guias"
        )
        nome = nuvem.save("7/abc.pdf", pdf("oi"))
        self.assertEqual(nome, "7/abc.pdf")
        self.assertEqual(nuvem.open(nome).read(), pdf("oi").read())
        raiz = "/storage/v1/object"
        self.assertEqual(vistos, [
            ("POST", f"{raiz}/guias/7/abc.pdf", "sb_secret_x", None),
            ("GET", f"{raiz}/authenticated/guias/7/abc.pdf", "sb_secret_x", None),
        ])


class Lista(Base):
    def test_busca_acha_em_qualquer_etapa(self):
        guia = self.guia(Etapa.PAGA)
        fluxo.conclui(guia, self.cartorio)
        self.client.force_login(self.prefeitura)
        self.assertNotContains(self.client.get(reverse("lista")), "Fulana")
        for termo in ("fulana", "26.714", "187.491"):
            with self.subTest(termo):
                self.assertContains(self.client.get(reverse("lista"), {"q": termo}), "Beltrano")

    def test_telas_abrem_em_todas_as_etapas(self):
        for etapa in (Etapa.ENVIADA, Etapa.RECEBIDA, Etapa.AVALIADA, Etapa.PAGA):
            guia = self.guia(etapa)
            for usuario in (self.cartorio, self.prefeitura):
                self.client.force_login(usuario)
                r = self.client.get(reverse("guia", args=[guia.pk]))
                self.assertContains(r, guia.get_etapa_display())

    def test_hash_da_demonstracao_sobrevive_ao_login(self):
        """Se o login refizesse o hash, a sessão cairia ao trocar de instância."""
        trocas = []
        with self.settings(PASSWORD_HASHERS=[
            "django.contrib.auth.hashers.PBKDF2PasswordHasher"
        ]):
            fixo = make_password("x", salt="dadosficticiosdeteste1")
            self.assertTrue(check_password("x", fixo, trocas.append))
        self.assertEqual(trocas, [])

    def test_semente_recusa_banco_com_gente_e_producao(self):
        with self.assertRaises(CommandError):
            call_command("semeia_teste")
        with override_settings(PRODUCAO=True), self.assertRaises(CommandError):
            call_command("semeia_teste")
