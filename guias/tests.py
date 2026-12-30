"""O que não pode quebrar: quem vê o quê, quem faz o quê, e em que etapa."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.contrib.auth.hashers import check_password, make_password
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from . import fluxo, formatos
from .armazenamento import SupabaseStorage
from .demonstracao import tira_exemplos
from .models import Anexo, ConexaoTri7, Etapa, Guia, Instituicao, Poder, Servico, Usuario

SENHA = "senha-de-teste-1"
Tipo = Instituicao.Tipo


def pdf(texto, nome="ficticio.pdf"):
    """Um PDF mínimo e válido, sem depender de biblioteca."""
    fluxo_pdf = f"BT /F1 18 Tf 60 760 Td ({texto}) Tj ET".encode("latin-1")
    objetos = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R"
        b"/Resources<</Font<</F1 5 0 R>>>>>>",
        b"<</Length %d>>stream\n%s\nendstream" % (len(fluxo_pdf), fluxo_pdf),
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>",
    ]
    saida, posicoes = b"%PDF-1.4\n", []
    for i, objeto in enumerate(objetos, 1):
        posicoes.append(len(saida))
        saida += b"%d 0 obj%s endobj\n" % (i, objeto)
    inicio = len(saida)
    saida += b"xref\n0 6\n0000000000 65535 f \n"
    saida += b"".join(b"%010d 00000 n \n" % p for p in posicoes)
    saida += b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % inicio
    arquivo = SimpleUploadedFile(nome, saida, "application/pdf")
    arquivo.mime = "application/pdf"
    return arquivo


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
        def cria(login, instituicao, **kw):
            return Usuario.objects.create_user(
                login, password=SENHA, instituicao=instituicao,
                **{"trocar_senha": False, **kw}
            )

        # As duas primeiras vêm da migração; as outras são as que chegam depois.
        cls.casa = Instituicao.objects.get(tipo=Tipo.CARTORIO)
        cls.morrinhos = Instituicao.objects.get(tipo=Tipo.OUTRO)
        cls.outra_casa = Instituicao.objects.create(tipo=Tipo.CARTORIO, nome="Outro Cartório")
        cls.cartorio = cria("cartorio", cls.casa, administra=Poder.MESTRE)
        cls.prefeitura = cria("prefeitura", cls.morrinhos, administra=Poder.PROPRIA)
        cls.comum = cria("comum", cls.casa)
        cls.vizinho = cria("vizinho", cls.outra_casa, administra=Poder.PROPRIA)

    def guia(self, etapa=Etapa.ENVIADA, servico=Servico.ESCRITURA):
        guia = fluxo.envia(self.cartorio, {
            "destino": self.morrinhos,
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

    def test_protocolo_e_matricula_recusam_letra(self):
        self.client.force_login(self.cartorio)
        r = self.client.post(reverse("nova"), {
            "protocolo": "88d", "matricula": "181.515ddddd", "servico": "contrato",
            "adquirente": "a", "transmitente": "b", "arquivo": pdf("g"),
        })
        self.assertEqual(set(r.context["form"].errors), {"protocolo", "matricula"})
        self.assertFalse(Guia.objects.exists())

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


class Instituicoes(Base):
    def abre(self, quem, nome, *args):
        self.client.force_login(quem)
        return self.client.get(reverse(nome, args=args))

    def cadastra(self, quem, login, onde, **dados):
        self.client.force_login(quem)
        return self.client.post(reverse("usuarios_da", args=[onde.pk]), {
            "first_name": "N", "last_name": "S", "username": login, **dados,
        })

    def test_mestre_escolhe_a_instituicao_e_os_demais_caem_na_sua(self):
        r = self.abre(self.cartorio, "usuarios")
        for i in (self.casa, self.morrinhos, self.outra_casa):
            self.assertContains(r, i.nome)
            self.assertContains(r, reverse("usuarios_da", args=[i.pk]))
        r = self.abre(self.vizinho, "usuarios")
        self.assertRedirects(r, reverse("usuarios_da", args=[self.outra_casa.pk]))
        self.assertEqual(self.abre(self.comum, "usuarios").status_code, 403)

    def test_as_duas_listas_tem_pesquisa(self):
        self.casa.cnpj = "11.222.333/0001-81"
        self.casa.save()
        r = self.abre(self.cartorio, "usuarios")
        self.assertContains(r, "Pesquisar instituição")
        self.assertContains(r, f'data-busca="{self.casa.nome} 11.222.333/0001-81 "')
        r = self.abre(self.vizinho, "usuarios")
        r = self.client.get(r.url)
        self.assertContains(r, "Pesquisar usuário")
        self.assertContains(r, 'data-busca="vizinho vizinho"')

    def test_a_tela_so_mostra_os_da_instituicao(self):
        r = self.abre(self.cartorio, "usuarios_da", self.morrinhos.pk)
        self.assertEqual([u for u, _ in r.context["usuarios"]], [self.prefeitura])

    def test_ninguem_abre_nem_cadastra_na_instituicao_alheia(self):
        for quem in (self.prefeitura, self.vizinho, self.comum):
            with self.subTest(quem.username):
                r = self.abre(quem, "usuarios_da", self.casa.pk)
                self.assertEqual(r.status_code, 403)
                r = self.cadastra(quem, "intruso", self.casa)
                self.assertEqual(r.status_code, 403)
                for nome in ("redefinir_senha", "alternar_acesso"):
                    r = self.client.post(reverse(nome, args=[self.cartorio.pk]))
                    self.assertEqual(r.status_code, 403)
        self.assertFalse(Usuario.objects.filter(username="intruso").exists())

    def test_usuario_nasce_na_instituicao_da_tela(self):
        for quem, onde in ((self.cartorio, self.outra_casa), (self.cartorio, self.morrinhos),
                           (self.vizinho, self.outra_casa)):
            login = f"novo-{quem.pk}-{onde.pk}"
            # O campo a mais é de quem mexeu no formulário: não vale nada.
            r = self.cadastra(quem, login, onde, administra="propria",
                              instituicao=self.casa.pk)
            self.assertContains(r, onde.nome)
            novo = Usuario.objects.get(username=login)
            self.assertEqual((novo.instituicao, novo.administra), (onde, Poder.PROPRIA))

    def test_ninguem_vira_mestre_pela_tela(self):
        for quem, onde in ((self.cartorio, self.casa), (self.vizinho, self.outra_casa)):
            r = self.cadastra(quem, "x", onde, administra="mestre")
            self.assertEqual(set(r.context["form"].errors), {"administra"})

    def test_colega_que_administra_nao_toma_a_senha_do_mestre(self):
        self.comum.administra = Poder.PROPRIA
        self.comum.save()
        r = self.abre(self.comum, "usuarios_da", self.casa.pk)
        self.assertEqual(dict(r.context["usuarios"]),
                         {self.cartorio: False, self.comum: True})
        for nome in ("redefinir_senha", "alternar_acesso"):
            r = self.client.post(reverse(nome, args=[self.cartorio.pk]))
            self.assertEqual(r.status_code, 403)

    def test_mestre_cuida_de_todas(self):
        self.client.force_login(self.cartorio)
        for alvo in (self.prefeitura, self.vizinho):
            r = self.client.post(reverse("alternar_acesso", args=[alvo.pk]))
            self.assertRedirects(r, reverse("usuarios_da", args=[alvo.instituicao_id]))
            alvo.refresh_from_db()
            self.assertFalse(alvo.is_active)

    def test_excluir_so_depois_de_desativar(self):
        self.client.force_login(self.cartorio)
        url = reverse("excluir_usuario", args=[self.comum.pk])
        self.assertEqual(self.client.post(url).status_code, 404)
        pagina = reverse("usuarios_da", args=[self.casa.pk])
        self.assertNotContains(self.client.get(pagina), url)
        self.client.post(reverse("alternar_acesso", args=[self.comum.pk]))
        self.assertContains(self.client.get(pagina), url)
        self.assertContains(self.client.get(pagina), 'data-situacao="inativo"')
        self.assertRedirects(self.client.post(url), pagina)
        self.assertFalse(Usuario.objects.filter(pk=self.comum.pk).exists())

    def test_excluir_quem_mexeu_em_guia_preserva_o_historico(self):
        guia = self.guia(Etapa.RECEBIDA)
        Usuario.objects.filter(pk=self.prefeitura.pk).update(
            is_active=False, first_name="Davi", last_name="Silva"
        )
        self.client.force_login(self.cartorio)
        self.client.post(reverse("excluir_usuario", args=[self.prefeitura.pk]))
        self.prefeitura.refresh_from_db()
        self.assertTrue(self.prefeitura.excluido)
        r = self.client.get(reverse("usuarios_da", args=[self.morrinhos.pk]))
        self.assertEqual(r.context["usuarios"], [])
        self.assertContains(self.client.get(reverse("guia", args=[guia.pk])), "Davi Silva")
        r = self.client.post(reverse("alternar_acesso", args=[self.prefeitura.pk]))
        self.assertEqual(r.status_code, 404)
        self.cadastra(self.cartorio, "prefeitura", self.morrinhos)  # o login ficou livre
        self.assertTrue(Usuario.objects.filter(username="prefeitura").exists())

    def test_ninguem_exclui_na_instituicao_alheia(self):
        Usuario.objects.filter(pk=self.comum.pk).update(is_active=False)
        self.client.force_login(self.vizinho)
        r = self.client.post(reverse("excluir_usuario", args=[self.comum.pk]))
        self.assertEqual(r.status_code, 403)

    def test_cadastro_de_cartorio_e_de_outros(self):
        self.client.force_login(self.cartorio)
        novo = lambda tipo, **d: self.client.post(  # noqa: E731
            reverse("cadastra_instituicao", args=[tipo]), d
        )
        r = novo("cartorio", cnpj="11222333000181", cns="123456", nome="Cartório Três")
        tres = Instituicao.objects.get(nome="Cartório Três")
        self.assertRedirects(r, reverse("usuarios_da", args=[tres.pk]))
        self.assertEqual((tres.tipo, tres.cnpj, tres.cns),
                         ("cartorio", "11.222.333/0001-81", "12.345-6"))
        r = novo("cartorio", cnpj="11.222.333/0001-81", cns="123456", nome="Repetido")
        self.assertEqual(set(r.context["form"].errors), {"cnpj", "cns"})
        r = novo("cartorio", cnpj="1", nome="Incompleto")
        self.assertEqual(set(r.context["form"].errors), {"cnpj", "cns"})
        r = novo("outro", cnpj="11222333000262", nome="Outra Prefeitura")
        outra = Instituicao.objects.get(nome="Outra Prefeitura")
        self.assertEqual((outra.tipo, outra.cns), ("outro", None))
        self.assertEqual(novo("xyz").status_code, 404)

    def test_so_o_mestre_cadastra_ou_altera_instituicao(self):
        for quem in (self.vizinho, self.prefeitura, self.comum):
            for nome, args in (("nova_instituicao", []), ("cadastra_instituicao", ["outro"]),
                               ("edita_instituicao", [quem.instituicao_id])):
                with self.subTest(f"{quem.username} {nome}"):
                    self.assertEqual(self.abre(quem, nome, *args).status_code, 403)
                    r = self.client.post(reverse(nome, args=args), {
                        "cnpj": "11222333000181", "nome": "x",
                    })
                    self.assertIn(r.status_code, (403, 405))
        self.assertEqual(Instituicao.objects.count(), 3)

    def test_mestre_completa_os_dados_das_que_vieram_prontas(self):
        self.assertContains(self.abre(self.cartorio, "usuarios_da", self.casa.pk),
                            "Completar dados")
        self.client.post(reverse("edita_instituicao", args=[self.casa.pk]), {
            "cnpj": "11222333000181", "cns": "12.345-6", "nome": self.casa.nome,
        })
        self.casa.refresh_from_db()
        self.assertEqual(self.casa.cnpj, "11.222.333/0001-81")


class NomearMestres(Base):
    def setUp(self):
        self.tela, self.salva = reverse("usuarios"), reverse("nomeia_mestres")
        self.client.force_login(self.cartorio)

    def poder(self, usuario):
        return Usuario.objects.get(pk=usuario.pk).administra

    def test_quadro_mostra_os_mestres_e_a_lista_so_ao_nomear(self):
        r = self.client.get(self.tela)
        self.assertContains(r, "Usuários Mestre")
        self.assertNotContains(r, 'name="mestre"')
        r = self.client.get(self.tela, {"nomear": 1})
        self.assertEqual(set(r.context["candidatos"]), {self.cartorio, self.comum})

    def test_nomeia_e_o_novo_pode_tirar_quem_o_nomeou(self):
        self.client.post(self.salva, {"mestre": [self.comum.pk]})
        self.assertEqual(self.poder(self.comum), Poder.MESTRE)
        self.assertEqual(self.poder(self.cartorio), Poder.MESTRE)
        self.client.force_login(self.comum)
        self.assertContains(self.client.get(self.tela), "Usuários Mestre")
        self.client.post(self.salva, {})
        self.assertEqual(self.poder(self.cartorio), Poder.NENHUM)
        self.assertEqual(self.poder(self.comum), Poder.MESTRE)  # a si mesmo, ninguém tira
        self.client.force_login(self.cartorio)
        self.assertEqual(self.client.post(self.salva, {}).status_code, 403)

    def test_quem_sai_volta_a_ser_o_que_era(self):
        Usuario.objects.filter(pk=self.comum.pk).update(administra=Poder.PROPRIA)
        self.client.post(self.salva, {"mestre": [self.comum.pk]})
        self.client.post(self.salva, {})
        self.assertEqual(self.poder(self.comum), Poder.PROPRIA)

    def test_so_colegas_com_acesso(self):
        Usuario.objects.filter(pk=self.comum.pk).update(is_active=False)
        alvos = [self.comum, self.vizinho, self.prefeitura]
        self.client.post(self.salva, {"mestre": [u.pk for u in alvos] + ["x"]})
        self.assertNotIn(Poder.MESTRE, map(self.poder, alvos))

    def test_so_mestre_ve_e_nomeia(self):
        for quem in (self.comum, self.vizinho, self.prefeitura):
            self.client.force_login(quem)
            r = self.client.get(self.tela, {"nomear": 1}, follow=True)
            self.assertNotContains(r, "Usuários Mestre", status_code=r.status_code)
            r = self.client.post(self.salva, {"mestre": [quem.pk]})
            self.assertEqual(r.status_code, 403)
            self.assertNotEqual(self.poder(quem), Poder.MESTRE)


class ExcluirInstituicao(Base):
    def setUp(self):
        self.senha = reverse("excluir_instituicao", args=[self.outra_casa.pk])
        self.palavra = reverse("concluir_exclusao", args=[self.outra_casa.pk])
        self.client.force_login(self.cartorio)

    def existe(self):
        return Instituicao.objects.filter(pk=self.outra_casa.pk, excluida=False).exists()

    def exclui(self):
        self.assertRedirects(self.client.post(self.senha, {"senha": SENHA}), self.palavra)
        r = self.client.post(self.palavra, {"palavra": "Excluir"})
        self.assertRedirects(r, reverse("usuarios"))

    def test_pede_a_senha_e_depois_a_palavra(self):
        self.assertContains(self.client.get(self.senha), "Tem certeza que deseja apagar?")
        r = self.client.post(self.senha, {"senha": "errada"})
        self.assertContains(r, "Senha incorreta")
        # Pular direto para a palavra, sem a senha, não adianta.
        r = self.client.post(self.palavra, {"palavra": "Excluir"})
        self.assertRedirects(r, self.senha)
        self.client.post(self.senha, {"senha": SENHA})
        r = self.client.post(self.palavra, {"palavra": "sim"})
        self.assertContains(r, "Digite a palavra Excluir")
        self.assertTrue(self.existe())
        self.client.post(self.palavra, {"palavra": "Excluir"})
        self.assertFalse(self.existe())

    def test_a_senha_vale_so_para_aquela_e_por_pouco_tempo(self):
        self.client.post(self.senha, {"senha": SENHA})
        outra = reverse("concluir_exclusao", args=[self.morrinhos.pk])
        self.assertEqual(self.client.post(outra, {"palavra": "Excluir"}).status_code, 302)
        self.assertTrue(Instituicao.objects.filter(pk=self.morrinhos.pk).exists())
        sessao = self.client.session
        sessao["exclusao"] = [self.outra_casa.pk, 1]
        sessao.save()
        r = self.client.post(self.palavra, {"palavra": "Excluir"})
        self.assertRedirects(r, self.senha)
        self.assertTrue(self.existe())

    def test_sem_guia_apaga_de_vez_com_os_usuarios(self):
        ConexaoTri7.objects.create(cartorio=self.outra_casa, url="x", credenciais=b"x")
        self.exclui()
        self.assertFalse(Instituicao.objects.filter(pk=self.outra_casa.pk).exists())
        self.assertFalse(Usuario.objects.filter(pk=self.vizinho.pk).exists())
        self.assertFalse(ConexaoTri7.objects.exists())

    def test_com_guia_some_das_telas_e_a_prefeitura_segue_vendo(self):
        Instituicao.objects.filter(pk=self.outra_casa.pk).update(cnpj="11.222.333/0001-81")
        ConexaoTri7.objects.create(cartorio=self.outra_casa, url="x", credenciais=b"x")
        guia = fluxo.envia(self.vizinho, {
            "destino": self.morrinhos, "protocolo": "1", "servico": "contrato",
            "adquirente": "Sicrana", "transmitente": "x", "matricula": "1",
        }, pdf("g"))
        self.assertContains(self.client.get(self.senha), "1 está em andamento")
        self.exclui()
        self.assertNotContains(self.client.get(reverse("usuarios")), "Outro Cartório<")
        for nome in ("usuarios_da", "edita_instituicao", "excluir_instituicao"):
            r = self.client.get(reverse(nome, args=[self.outra_casa.pk]))
            self.assertEqual(r.status_code, 404)
        self.vizinho.refresh_from_db()
        self.assertEqual((self.vizinho.is_active, self.vizinho.excluido), (False, True))
        self.assertFalse(ConexaoTri7.objects.exists())
        self.client.force_login(self.prefeitura)
        r = self.client.get(reverse("guia", args=[guia.pk]))
        self.assertContains(r, "Outro Cartório")
        # O CNPJ ficou livre para um novo cadastro.
        Instituicao.objects.create(tipo=Tipo.CARTORIO, nome="De novo", cnpj="11.222.333/0001-81")

    def test_prefeitura_excluida_nao_recebe_guia_nova(self):
        nova = Instituicao.objects.create(tipo=Tipo.OUTRO, nome="Antiga", excluida=True)
        r = self.client.get(reverse("nova"))
        self.assertNotContains(r, 'name="destino"')
        self.assertEqual(r.context["form"].destino_unico, self.morrinhos)
        self.assertNotEqual(nova, self.morrinhos)

    def test_a_do_mestre_nao_se_exclui(self):
        r = self.client.get(reverse("usuarios_da", args=[self.casa.pk]))
        self.assertNotContains(r, "Excluir instituição")
        r = self.client.get(reverse("usuarios_da", args=[self.outra_casa.pk]))
        self.assertContains(r, "Excluir instituição")
        for nome in ("excluir_instituicao", "concluir_exclusao"):
            r = self.client.post(reverse(nome, args=[self.casa.pk]), {"senha": SENHA})
            self.assertEqual(r.status_code, 403)

    def test_so_o_mestre(self):
        for quem in (self.vizinho, self.prefeitura, self.comum):
            self.client.force_login(quem)
            for url in (self.senha, self.palavra):
                self.assertEqual(self.client.post(url, {"senha": SENHA}).status_code, 403)
        self.assertTrue(self.existe())

    def test_cinco_senhas_erradas_derrubam_a_sessao(self):
        for _ in range(5):
            r = self.client.post(self.senha, {"senha": "errada"})
        self.assertRedirects(r, reverse("entrar"))
        self.assertNotIn("_auth_user_id", self.client.session)


class EntreCartorios(Base):
    """Um cartório não pode ver nem tocar na guia do outro."""

    def test_guia_e_anexo_do_outro_nao_existem(self):
        guia = self.guia(Etapa.PAGA)
        self.client.force_login(self.vizinho)
        self.assertNotContains(self.client.get(reverse("lista") + "?etapa=todas"), "Fulana")
        self.assertNotContains(self.client.get(reverse("lista"), {"q": "Fulana"}), "Beltrano")
        anexo = guia.anexos.first()
        for url in (reverse("guia", args=[guia.pk]), reverse("anexo", args=[anexo.pk])):
            self.assertEqual(self.client.get(url).status_code, 404)
        for nome in ("concluir", "voltar", "cancelar", "comprovar"):
            r = self.posta(self.vizinho, nome, guia, motivo="x", comprovante=pdf("c"))
            self.assertEqual((r.status_code, guia.etapa), (404, Etapa.PAGA))

    def test_o_fluxo_tambem_recusa_quem_e_de_fora(self):
        outra = Instituicao.objects.create(tipo=Tipo.OUTRO, nome="Outra Prefeitura")
        intruso = Usuario.objects.create(username="i", instituicao=outra)
        guia = self.guia()
        for acao in (lambda: fluxo.exclui(guia, self.vizinho),
                     lambda: fluxo.recebe(guia, intruso),
                     lambda: fluxo.comprova(guia, self.vizinho, pdf("c")),
                     lambda: fluxo.comprova(guia, intruso, pdf("c"))):
            with self.assertRaises(PermissionDenied):
                acao()

    def test_prefeitura_recebe_dos_dois_e_ve_de_qual(self):
        self.guia()
        fluxo.envia(self.vizinho, {
            "destino": self.morrinhos, "protocolo": "1", "servico": "contrato",
            "adquirente": "Sicrana", "transmitente": "x", "matricula": "1",
        }, pdf("g"))
        self.client.force_login(self.prefeitura)
        r = self.client.get(reverse("lista"))
        for texto in ("Fulana", "Sicrana", self.casa.nome, "Outro Cartório"):
            self.assertContains(r, texto)

    def test_destino_so_se_pergunta_quando_ha_mais_de_um(self):
        dados = {"protocolo": "187500", "servico": "contrato", "adquirente": "a",
                 "transmitente": "b", "matricula": "26714", "inscricao": "2222"}
        self.client.force_login(self.vizinho)
        self.assertNotContains(self.client.get(reverse("nova")), 'name="destino"')
        self.client.post(reverse("nova"), dados | {"arquivo": pdf("g")})
        guia = Guia.objects.get()
        self.assertEqual((guia.cartorio, guia.destino), (self.outra_casa, self.morrinhos))
        self.assertEqual((guia.protocolo, guia.matricula, guia.inscricao),
                         ("187.500", "26.714", "2.222"))

        outra = Instituicao.objects.create(tipo=Tipo.OUTRO, nome="Outra Prefeitura")
        r = self.client.post(reverse("nova"), dados | {"arquivo": pdf("g")})
        self.assertEqual(set(r.context["form"].errors), {"destino"})
        r = self.client.post(reverse("nova"),
                             dados | {"arquivo": pdf("g"), "destino": self.casa.pk})
        self.assertEqual(set(r.context["form"].errors), {"destino"})
        self.client.post(reverse("nova"),
                         dados | {"arquivo": pdf("g"), "destino": outra.pk})
        self.assertEqual(Guia.objects.latest("pk").destino, outra)
        self.client.force_login(self.prefeitura)
        self.assertEqual(
            self.client.get(reverse("guia", args=[Guia.objects.latest("pk").pk])).status_code,
            404,
        )


class Formatos(TestCase):
    def test_formata(self):
        for funcao, entrada, saida in (
            (formatos.cnpj, "11222333000181", "11.222.333/0001-81"),
            (formatos.cnpj, " 11.222.333/0001-81 ", "11.222.333/0001-81"),
            (formatos.cnpj, "12abc34501de35", "12.ABC.345/01DE-35"),
            (formatos.cns, "123456", "12.345-6"),
            (formatos.milhar, "1010", "1.010"), (formatos.milhar, "26714", "26.714"),
            (formatos.milhar, "1.8.7491", "187.491"), (formatos.milhar, "999", "999"),
            (formatos.milhar, "T-6", "T-6"), (formatos.milhar, "012345", "012345"),
            (formatos.milhar, "26.714 e 26.715", "26.714 e 26.715"),
        ):
            with self.subTest(entrada):
                self.assertEqual(funcao(entrada), saida)

    def test_numero_nao_aceita_letra(self):
        for entrada, saida in (("26714", "26.714"), ("26.714", "26.714"),
                               (" 0181515 ", "181.515"), ("7", "7")):
            self.assertEqual(formatos.numero(entrada), saida)
        for entrada in ("88d", "181.515ddddd", "T-6", "26.714 e 26.715", "0", ".", "-5"):
            with self.subTest(entrada), self.assertRaises(ValidationError):
                formatos.numero(entrada)

    def test_recusa_incompleto(self):
        for funcao, entrada in ((formatos.cnpj, "1122233300018"), (formatos.cns, "12345"),
                                (formatos.cnpj, "112223330001AB"), (formatos.cns, "1234567")):
            with self.subTest(entrada), self.assertRaises(ValidationError):
                funcao(entrada)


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
        for termo in ("fulana", "26.714", "26714", "187.491", "187491"):
            with self.subTest(termo):
                self.assertContains(self.client.get(reverse("lista"), {"q": termo}), "Beltrano")

    def test_minhas_guias_soma_aos_outros_filtros(self):
        def lista(quem, **filtros):
            self.client.force_login(quem)
            r = self.client.get(reverse("lista"), filtros)
            return {g.pk for g in r.context["pagina"]}, r

        enviada, paga = self.guia(), self.guia(Etapa.PAGA)
        servidor = Usuario.objects.create(
            username="s", instituicao=self.morrinhos, trocar_senha=False
        )
        fluxo.recebe(recebida := self.guia(), servidor)
        todas = {enviada.pk, paga.pk, recebida.pk}
        self.assertEqual(lista(self.cartorio, minhas=1)[0], todas)
        self.assertEqual(lista(self.comum)[0], todas)
        self.assertEqual(lista(self.comum, minhas=1)[0], set())
        self.assertEqual(lista(self.prefeitura, minhas=1)[0], {paga.pk})
        self.assertEqual(lista(servidor, minhas=1)[0], {recebida.pk})
        self.assertEqual(lista(servidor, minhas=1, etapa="paga")[0], set())
        vistas, r = lista(self.prefeitura, minhas=1, etapa="paga", q="fulana")
        self.assertEqual(vistas, {paga.pk})
        self.assertContains(r, "?minhas=1&amp;etapa=recebida&amp;q=fulana")
        self.assertContains(r, "?etapa=paga&amp;q=fulana")  # o que desliga o filtro
        self.assertEqual(dict((v, n) for v, _, n in r.context["abas"])["enviada"], 0)
        # Quem deu andamento em mais de um passo não faz a guia repetir.
        self.assertEqual(len(r.context["pagina"].object_list), 1)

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


class Exemplos(Base):
    def test_so_as_guias_de_exemplo_saem(self):
        autor = Usuario.objects.create(username="cartorio-teste", instituicao=self.casa)
        self.assertFalse(tira_exemplos())
        minha = self.guia(Etapa.PAGA)
        exemplo = self.guia(Etapa.PAGA)
        parecida = self.guia()
        # Mesmo protocolo, mas não é a da semente.
        Guia.objects.filter(pk=parecida.pk).update(protocolo="900.002", criada_por=autor)
        Guia.objects.filter(pk=exemplo.pk).update(
            protocolo="900.004", adquirente="Compradora Quatro (fictício)"
        )
        self.assertTrue(tira_exemplos())
        self.assertEqual(set(Guia.objects.all()), {minha, parecida})
        self.assertEqual(minha.anexos.count(), 3)


class Demonstracao(TestCase):
    """Duas cópias do site, em processos e discos separados, com o mesmo cache."""

    COPIA = """
import os, re, sys
from config.wsgi import application
from django.test import Client
from guias.management.commands.semeia_teste import OUTRAS_SENHAS
from guias.tests import pdf
k = {"secure": True, "HTTP_HOST": "x.vercel.app"}
def entra(login, senha):
    c = Client()
    r = c.post("/entrar/", {"username": login, "password": senha}, **k)
    print("ENTROU" if r.status_code == 302 else "RECUSADO", login)
    return c
if len(sys.argv) == 1:
    c = entra("Eduardo", OUTRAS_SENHAS["Eduardo"])
    r = c.post("/instituicoes/nova/cartorio/",
               {"cnpj": "11222333000181", "cns": "123456", "nome": "Novo"}, **k)
    r = c.post(r["Location"], {"first_name": "T", "last_name": "T",
                               "username": "teste", "administra": "propria"}, **k)
    grande = pdf("g")
    grande.seek(0, 2); grande.write(os.urandom(3_000_000)); grande.seek(0)
    c.post("/guias/nova/", {"protocolo": "1234", "servico": "contrato", "matricula": "1",
        "adquirente": "a", "transmitente": "b", "arquivo": grande}, **k)
    print("SENHA", re.search("<code>(.*?)</code>", r.content.decode())[1])
else:
    entra("teste", sys.argv[1])
    c = entra("Eduardo", OUTRAS_SENHAS["Eduardo"])
    r = c.get("/guias/1/", **k)
    print("GUIA", r.status_code)
    r = c.get(re.search("/anexos/[0-9]+/", r.content.decode())[0], **k)
    print("ANEXO", len(b"".join(r.streaming_content)) if r.streaming else r.status_code)
print("ESTADO", r.headers["X-Demonstracao"].split()[1])
"""

    def setUp(self):
        guardados = self.guardados = {}

        class Falso(BaseHTTPRequestHandler):
            def responde(self, codigo, corpo=b""):
                self.send_response(codigo)
                self.send_header("Content-Length", str(len(corpo)))
                self.end_headers()
                self.wfile.write(corpo)

            def do_GET(self):
                corpo = guardados.get(self.path)
                self.responde(200, corpo) if corpo else self.responde(404)

            def do_POST(self):
                corpo = self.rfile.read(int(self.headers["Content-Length"]))
                if len(corpo) > 2_000_000:
                    return self.responde(413)
                guardados[self.path] = corpo
                self.responde(200)

            def log_message(self, *args):
                pass

        servidor = HTTPServer(("127.0.0.1", 0), Falso)
        self.addCleanup(servidor.server_close)
        self.addCleanup(servidor.shutdown)
        threading.Thread(target=servidor.serve_forever, daemon=True).start()
        self.cache = {
            "RUNTIME_CACHE_ENDPOINT": f"http://127.0.0.1:{servidor.server_port}/c/",
            "RUNTIME_CACHE_HEADERS": json.dumps({"x": "y"}),
        }

    def copia(self, *args, **ambiente):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as pasta:
            limpo = {c: v for c, v in os.environ.items()
                     if c not in ("POSTGRES_URL", "DJANGO_SETTINGS_MODULE")}
            saida = subprocess.run(
                [sys.executable, "-c", self.COPIA, *args], cwd=settings.BASE_DIR,
                capture_output=True, text=True, encoding="utf-8", timeout=60,
                env=limpo | {"VERCEL": "1", "PYTHONIOENCODING": "utf-8", "TEMP": pasta,
                             "TMP": pasta, "TMPDIR": pasta} | ambiente,
            )
        self.assertEqual(saida.returncode, 0, saida.stderr)
        return dict(li.split(" ", 1) for li in saida.stdout.splitlines()
                    if li.split(" ")[0].isupper()), saida.stdout

    def test_o_que_se_cria_numa_copia_vale_na_outra(self):
        primeira, _ = self.copia(**self.cache)
        segunda, tudo = self.copia(primeira["SENHA"], **self.cache)
        self.assertIn("ENTROU teste", tudo)
        self.assertIn("ENTROU Eduardo", tudo)
        self.assertEqual(segunda["GUIA"], "200")
        self.assertGreater(int(segunda["ANEXO"]), 3_000_000)
        self.assertNotIn("Criados", tudo)  # a segunda não semeou por cima

    def test_sem_cache_continua_funcionando_isolada(self):
        dados, tudo = self.copia()
        self.assertIn("ENTROU Eduardo", tudo)
        self.assertEqual(dados["ESTADO"], "isolada")
