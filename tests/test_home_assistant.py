import os
import unittest
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from app.home_assistant import (
    HomeAssistantClient,
    filtrar_cenas_so_de_luzes,
    filtrar_dispositivos,
)


class TestHomeAssistantClient(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.requests: list[tuple[str, str | None, dict | None]] = []

        async def listar_estados(request: web.Request) -> web.Response:
            self.requests.append(("GET", request.headers.get("Authorization"), None))
            return web.json_response(
                [
                    {"entity_id": "light.sala", "state": "on"},
                    {"entity_id": "switch.tomada", "state": "on"},
                    {
                        "entity_id": "scene.noite",
                        "attributes": {"entity_id": ["light.sala"]},
                    },
                    {
                        "entity_id": "scene.casa",
                        "attributes": {"entity_id": ["light.sala", "lock.porta"]},
                    },
                ]
            )

        async def chamar_servico(request: web.Request) -> web.Response:
            self.requests.append(
                (
                    request.path,
                    request.headers.get("Authorization"),
                    await request.json(),
                )
            )
            return web.json_response([])

        aplicacao = web.Application()
        aplicacao.router.add_get("/api/states", listar_estados)
        aplicacao.router.add_post(
            "/api/services/{dominio}/{servico}", chamar_servico
        )
        self.cliente_http = TestClient(TestServer(aplicacao))
        await self.cliente_http.start_server()
        base_url = str(self.cliente_http.make_url("/")).rstrip("/")
        self.cliente = HomeAssistantClient(base_url, "token-de-teste")

    async def asyncTearDown(self) -> None:
        await self.cliente_http.close()

    async def test_lista_luzes_e_tomadas_e_filtra_cenas_com_outros_dispositivos(
        self,
    ) -> None:
        estados = await self.cliente.listar_estados()

        self.assertEqual(
            [
                estado["entity_id"]
                for estado in filtrar_dispositivos(estados)
            ],
            ["light.sala", "switch.tomada"],
        )
        self.assertEqual(
            [estado["entity_id"] for estado in filtrar_cenas_so_de_luzes(estados)],
            ["scene.noite"],
        )
        self.assertEqual(self.requests[0][1], "Bearer token-de-teste")

    async def test_chama_servicos_de_luz_e_switch_com_bearer(self) -> None:
        await self.cliente.chamar_servico(
            "light",
            "turn_on",
            "light.sala",
            {"brightness_pct": 45, "rgb_color": [1, 2, 3]},
        )

        self.assertEqual(
            self.requests[-1],
            (
                "/api/services/light/turn_on",
                "Bearer token-de-teste",
                {
                    "entity_id": "light.sala",
                    "brightness_pct": 45,
                    "rgb_color": [1, 2, 3],
                },
            ),
        )

        await self.cliente.chamar_servico(
            "switch", "turn_off", "switch.tomada"
        )
        self.assertEqual(
            self.requests[-1],
            (
                "/api/services/switch/turn_off",
                "Bearer token-de-teste",
                {"entity_id": "switch.tomada"},
            ),
        )

        with self.assertRaises(ValueError):
            await self.cliente.chamar_servico(
                "lock", "unlock", "lock.porta"
            )

    async def test_botao_do_painel_chama_servico_do_switch_selecionado(self) -> None:
        with patch.dict(
            os.environ,
            {
                "BOT_TOKEN": "test-token",
                "API_HOST": "127.0.0.1",
                "API_PORT": "8080",
                "API_TOKEN": "test-token",
                "CANAL_DE_PROMOCOES_DE_VOO": "1",
                "TICKET_PANEL_CHANNEL_ID": "2",
                "TICKET_CATEGORY_ID": "3",
            },
        ):
            from app.commands.casa import BotaoDispositivo, PainelCasa

        painel = PainelCasa(
            self.cliente,
            123,
            [{"entity_id": "switch.tomada", "state": "off"}],
        )
        painel._executar_servico = AsyncMock()
        botao_ligar = next(
            item
            for item in painel.children
            if isinstance(item, BotaoDispositivo) and item.servico == "turn_on"
        )
        interacao = Mock()

        await botao_ligar.callback(interacao)

        painel._executar_servico.assert_awaited_once_with(
            interacao,
            "switch",
            "turn_on",
            "switch.tomada",
        )


if __name__ == "__main__":
    unittest.main()
