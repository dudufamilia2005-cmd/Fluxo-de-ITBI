from unittest.mock import Mock, patch

from django.test import override_settings
from django.urls import reverse

from . import tri7
from .models import Guia
from .tests import Base


@override_settings(DEMO=False)
class ConsultaTri7(Base):
    def setUp(self):
        self.config = tri7.ConexaoTri7.objects.create(
            cartorio=self.casa, url="https://teste-v2-api.tri7-gsti.com.br", credenciais=b"teste")
        self.client.force_login(self.comum)
        self.url = reverse("protocolo")
        self.item = {"situacao": "Ativo", "natureza": "Compra e Venda",
                     "folios": [{"tipo_registro": "Matrícula", "numero": 2500}]}
        self.p = {"numero_protocolo": 1234, "tipo_protocolo": "protocolo",
                  "situacao": "Ativo", "titulo": "Escritura de compra e venda",
                  "itens": [self.item], "adquirente": {"nome": "Ana"},
                  "transmitente": {"nome": "José"}}
        self.m = {"numero_matricula": 2500, "atos": [], "inscricoes_municipais": ["01.02"]}

    @patch("guias.tri7.consultar")
    def test_consulta_sem_envio(self, consulta):
        consulta.return_value = {"campos": {"adquirente": "Ana"}}
        self.assertContains(self.client.get(reverse("nova")), "Buscar na Tri7")
        r = self.client.post(self.url, {"protocolo": "1.234"})
        consulta.assert_called_once_with(self.config, 1234, None)
        self.assertEqual(r.json(), consulta.return_value)
        self.assertIn("no-store", r["Cache-Control"])
        self.assertFalse(Guia.objects.exists())

    @patch("guias.tri7.consultar")
    def test_acesso(self, consulta):
        self.assertEqual(self.client.get(self.url).status_code, 405)
        for numero in ["0", "123A", "1.2", ""]:
            self.assertEqual(self.client.post(self.url, {"protocolo": numero}).status_code, 400)
        with override_settings(DEMO=True):
            self.assertEqual(self.client.post(self.url).status_code, 403)
        for usuario in (self.vizinho, self.prefeitura):
            self.client.force_login(usuario)
            self.assertEqual(self.client.post(self.url, {"protocolo": "1234"}).status_code, 403)
        consulta.assert_not_called()

    def test_ato_confirmado(self):
        ato = {"ato_id": 9, "numero_matricula": 2500, "situacao": "registrado",
               "origem": {"numero_protocolo": 1234, "natureza": "Compra e Venda"},
               "pessoas": [{"tipo_vinculo": "Adquirente", "nome": "Ana"},
                           {"tipo_vinculo": "Comprador", "nome": "Bia"},
                           {"tipo_vinculo": "Vendedor", "nome": "José"}]}
        self.m["atos"] = [ato]
        buscar = Mock(side_effect=[self.p, self.m, ato])
        dados = tri7.extrair(buscar, 1234, None)
        self.assertEqual(dados["campos"], {"matricula": "2.500", "servico": "escritura",
                                             "adquirente": "Ana e Bia", "transmitente": "José",
                                             "inscricao": "01.02"})

    def test_varias_matriculas_sem_misturar_partes(self):
        self.item["folios"].append({"tipo_registro": "Matrícula", "numero": 3})
        buscar = Mock(return_value=self.p)
        self.assertEqual(tri7.extrair(buscar, 1234, None)["matriculas"], ["2.500", "3"])
        with self.assertRaises(tri7.ErroTri7):
            tri7.extrair(buscar, 1234, 4)
        self.m["inscricoes_municipais"] = ["1", "2"]
        dados = tri7.extrair(Mock(side_effect=[self.p, self.m]), 1234, 2500)
        self.assertEqual(dados["campos"], {"matricula": "2.500", "servico": "escritura"})

    def test_cabecalho_e_cancelamento(self):
        dados = tri7.extrair(Mock(side_effect=[self.p, self.m]), 1234, None)
        self.assertEqual(dados["campos"]["transmitente"], "José")
        self.p["situacao"] = "Cancelado"
        with self.assertRaises(tri7.ErroTri7):
            tri7.extrair(Mock(return_value=self.p), 1234, None)

    @patch("guias.tri7.credenciais", return_value=("id", "secret"))
    @patch("guias.tri7.httpx2.Client")
    def test_falha_sem_expor_resposta(self, cliente, credenciais):
        cliente.return_value.__enter__.return_value.post.return_value = tri7.httpx2.Response(
            403, text="detalhes internos")
        r = self.client.post(self.url, {"protocolo": "1234"})
        self.assertEqual(r.status_code, 503)
        self.assertNotIn("detalhes internos", r.json()["erro"])


@override_settings(DEMO=False)
class MenuConexao(Base):
    def setUp(self):
        self.client.force_login(self.cartorio)
        self.url = reverse("conexao")
        self.dados = {"url": "https://teste-v2-api.tri7-gsti.com.br/",
                      "cliente": "conta-teste", "segredo": "segredo-ficticio"}

    @patch("guias.tri7.httpx2.Client")
    def test_primeiro_acesso_troca_e_desconexao(self, cliente):
        api = cliente.return_value.__enter__.return_value
        api.post.return_value = tri7.httpx2.Response(200, json={"access_token": "token"})
        self.assertContains(self.client.get(reverse("nova")), "Conectar à Tri7")
        self.assertContains(self.client.get(self.url), "Testar e conectar")
        cliente.assert_not_called()
        r = self.client.post(self.url, self.dados, follow=True)
        self.assertContains(r, "Desconectar")
        self.assertNotContains(r, self.dados["segredo"])
        api.post.assert_called_once_with("/v1/auth/token", auth=("conta-teste", "segredo-ficticio"),
                                         data={"grant_type": "client_credentials"})
        config = tri7.conexao(self.comum)
        self.assertNotIn(b"segredo-ficticio", config.credenciais)
        self.assertEqual(tri7.credenciais(config), ("conta-teste", "segredo-ficticio"))
        self.assertIsNone(tri7.conexao(self.vizinho))
        self.assertContains(self.client.get(reverse("nova")), "Buscar na Tri7")
        api.post.return_value = tri7.httpx2.Response(401)
        r = self.client.post(self.url, self.dados | {"segredo": "outra-chave"})
        self.assertContains(r, "recusou o acesso")
        self.assertNotContains(r, "outra-chave")
        self.assertEqual(tri7.conexao(self.comum).credenciais, config.credenciais)
        self.client.post(self.url, {"acao": "desconectar"})
        self.assertIsNone(tri7.conexao(self.cartorio))
        self.assertNotContains(self.client.get(reverse("nova")), "Buscar na Tri7")

    @override_settings(DEMO=True)
    @patch("guias.tri7.httpx2.Client")
    def test_conexao_temporaria(self, cliente):
        self.client.force_login(self.comum)
        self.assertContains(self.client.get(reverse("lista")), self.url)
        self.assertContains(self.client.get(self.url), "Conectar para esta página")
        api = cliente.return_value.__enter__.return_value
        api.headers = {}
        api.post.return_value = tri7.httpx2.Response(200, json={"access_token": "temporario"})
        r = self.client.post(self.url, self.dados | {"modo": "temporario"})
        self.assertEqual(r.json(), {"token": "temporario", "url": self.dados["url"].rstrip("/")})
        self.assertIn("no-store", r["Cache-Control"])
        self.assertFalse(tri7.ConexaoTri7.objects.exists())
        self.assertNotIn("temporario", str(dict(self.client.session)))
        api.get.return_value = tri7.httpx2.Response(200, json={
            "numero_protocolo": 42, "tipo_protocolo": "protocolo", "situacao": "Ativo",
            "itens": [], "titulo": "", "adquirente": {"nome": "Ana"}})
        dados = r.json() | {"protocolo": "42"}
        consulta = reverse("protocolo")
        self.assertEqual(self.client.post(consulta, dados).json()["campos"]["adquirente"], "Ana")
        api.post.assert_called_once()
        self.assertEqual(self.client.post(consulta, {"protocolo": "42"}).status_code, 403)
        self.assertEqual(self.client.post(consulta, dados | {"url": "https://example.org"}).status_code, 403)
        self.client.force_login(self.prefeitura)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(consulta, dados).status_code, 403)

    @patch("guias.tri7.httpx2.Client")
    def test_restricoes(self, cliente):
        self.assertEqual(self.client.post(self.url, self.dados | {"modo": "temporario"}).status_code, 403)
        for url in ["http://localhost", "https://teste-v2-api.tri7-gsti.com.br.exemplo.org"]:
            self.assertContains(self.client.post(self.url, self.dados | {"url": url}),
                                "Use o endereço HTTPS")
        with override_settings(DEMO=True):
            self.assertEqual(self.client.post(self.url, self.dados).status_code, 403)
        for usuario in (self.comum, self.prefeitura):
            self.client.force_login(usuario)
            self.assertNotContains(self.client.get(reverse("lista")), self.url)
            self.assertEqual(self.client.post(self.url, self.dados).status_code, 403)
        cliente.assert_not_called()
