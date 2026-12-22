import unittest
from unittest.mock import AsyncMock, Mock

from aiohttp.test_utils import TestClient, TestServer

from app.api.server import RayquazaAPI


class TestAutenticacaoEEmbeds(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.canal = Mock()
        self.canal.send = AsyncMock()
        self.bot = Mock()
        self.bot.is_ready.return_value = True
        self.bot.get_channel.return_value = self.canal
        self.api = RayquazaAPI(
            bot=self.bot,
            host="127.0.0.1",
            port=8080,
            notification_channel_id=123,
            api_token="token-correto",
        )
        self.cliente = TestClient(TestServer(self.api.criar_aplicacao()))
        await self.cliente.start_server()

    async def asyncTearDown(self) -> None:
        await self.cliente.close()

    async def test_todas_as_rotas_exigem_token_bearer(self) -> None:
        rotas = (
            ("GET", "/health"),
            ("GET", "/ready"),
            ("POST", "/notificacoes/teste"),
            ("POST", "/notificacoes/promocoes-de-voo"),
        )

        for metodo, caminho in rotas:
            resposta = await self.cliente.request(metodo, caminho, json={})
            self.assertEqual(resposta.status, 401, caminho)
            self.assertEqual(resposta.headers["WWW-Authenticate"], "Bearer")

    async def test_rotas_autenticadas_respondem_e_embed_tem_link_clicavel(self) -> None:
        headers = {"Authorization": "Bearer token-correto"}

        resposta = await self.cliente.get("/health", headers=headers)
        self.assertEqual(resposta.status, 200)
        resposta = await self.cliente.get("/ready", headers=headers)
        self.assertEqual(resposta.status, 200)

        resposta = await self.cliente.post(
            "/notificacoes/teste",
            headers=headers,
            json={"mensagem": "Teste autenticado"},
        )
        self.assertEqual(resposta.status, 200)

        link = "https://www.google.com/travel/flights"
        resposta = await self.cliente.post(
            "/notificacoes/promocoes-de-voo",
            headers=headers,
            json={
                "origem": "IGU",
                "destino": "LIS",
                "preco": 1234.5,
                "moeda": "BRL",
                "companhia": "Companhia",
                "numero_voo": "AB123",
                "quantidade_escalas": 0,
                "duracao_minutos": 600,
                "horario_saida": "2027-01-01 10:00",
                "horario_chegada": "2027-01-01 20:00",
                "link": link,
            },
        )
        self.assertEqual(resposta.status, 200)

        embed = self.canal.send.await_args_list[-1].kwargs["embed"]
        self.assertEqual(embed.title, "✈️ IGU → LIS")
        self.assertEqual(embed.url, link)
        self.assertIn("R$ 1.234,50", embed.description)


if __name__ == "__main__":
    unittest.main()
