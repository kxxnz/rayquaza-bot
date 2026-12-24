import asyncio
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch
from pathlib import Path

import discord
import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from app.home_assistant import (
    HomeAssistantClient,
    FavoritosHomeAssistant,
    filtrar_cenas_so_de_luzes,
    filtrar_climas,
    filtrar_dispositivos,
    filtrar_presencas,
    filtrar_sensores_energia,
    filtrar_ventiladores,
)
from app.home_assistant_events import HomeAssistantAlertas


class TestHomeAssistantClient(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.requests: list[tuple[str, str | None, dict | None]] = []

        async def listar_estados(request: web.Request) -> web.Response:
            self.requests.append(("GET", request.headers.get("Authorization"), None))
            return web.json_response(
                [
                    {
                        "entity_id": "light.sala",
                        "state": "on",
                        "attributes": {"friendly_name": "Luz da sala"},
                    },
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

    async def test_mapeia_areas_de_entidades_e_dispositivos(self) -> None:
        comandos_recebidos = []

        async def websocket(request: web.Request) -> web.WebSocketResponse:
            socket = web.WebSocketResponse()
            await socket.prepare(request)
            await socket.send_json({"type": "auth_required"})
            autenticacao = await socket.receive_json()
            self.assertEqual(autenticacao["access_token"], "token-de-teste")
            await socket.send_json({"type": "auth_ok"})

            resultados = {
                "config/area_registry/list": [
                    {"area_id": "cozinha", "name": "Cozinha"},
                    {"area_id": "sala", "name": "Sala"},
                ],
                "config/device_registry/list": [
                    {"id": "device-cozinha", "area_id": "cozinha"}
                ],
                "config/entity_registry/list_for_display": {
                    "entities": [
                        {"ei": "light.sala", "ai": "sala"},
                        {"ei": "switch.cafeteira", "di": "device-cozinha"},
                    ]
                },
            }
            for _ in resultados:
                comando = await socket.receive_json()
                comandos_recebidos.append(comando["type"])
                await socket.send_json(
                    {
                        "id": comando["id"],
                        "type": "result",
                        "success": True,
                        "result": resultados[comando["type"]],
                    }
                )
            await socket.close()
            return socket

        aplicacao = web.Application()
        aplicacao.router.add_get("/api/websocket", websocket)
        servidor = TestServer(aplicacao)
        await servidor.start_server()
        try:
            cliente = HomeAssistantClient(
                str(servidor.make_url("/")).rstrip("/"),
                "token-de-teste",
            )
            areas = await cliente.listar_areas_por_entidade()
        finally:
            await servidor.close()

        self.assertEqual(
            areas,
            {"light.sala": "Sala", "switch.cafeteira": "Cozinha"},
        )
        self.assertEqual(
            comandos_recebidos,
            [
                "config/area_registry/list",
                "config/device_registry/list",
                "config/entity_registry/list_for_display",
            ],
        )

    def test_favoritos_persistem_por_usuario(self) -> None:
        with tempfile.TemporaryDirectory() as diretorio:
            armazenamento = FavoritosHomeAssistant(
                Path(diretorio) / "favorites.json"
            )
            self.assertEqual(armazenamento.listar(123), set())
            self.assertEqual(
                armazenamento.alternar(123, "scene.noite"),
                {"scene.noite"},
            )
            self.assertEqual(
                armazenamento.alternar(456, "scene.sair"),
                {"scene.sair"},
            )
            armazenamento_reiniciado = FavoritosHomeAssistant(
                Path(diretorio) / "favorites.json"
            )
            self.assertEqual(
                armazenamento_reiniciado.listar(123),
                {"scene.noite"},
            )
            self.assertEqual(
                armazenamento_reiniciado.alternar(123, "scene.noite"),
                set(),
            )

    async def test_alertas_so_notificam_transicao_de_entidade_permitida(self) -> None:
        async def websocket(request: web.Request) -> web.WebSocketResponse:
            socket = web.WebSocketResponse()
            await socket.prepare(request)
            await socket.send_json({"type": "auth_required"})
            await socket.receive_json()
            await socket.send_json({"type": "auth_ok"})
            inscricao = await socket.receive_json()
            self.assertEqual(
                inscricao,
                {
                    "id": 1,
                    "type": "subscribe_entities",
                    "entity_ids": ["binary_sensor.porta"],
                },
            )
            await socket.send_json(
                {"id": 1, "type": "result", "success": True, "result": None}
            )
            await socket.send_json(
                {
                    "id": 1,
                    "type": "event",
                    "event": {
                        "a": {
                            "binary_sensor.porta": {
                                "s": "off",
                                "a": {"friendly_name": "Porta", "device_class": "door"},
                            }
                        }
                    },
                }
            )
            await socket.send_json(
                {
                    "id": 1,
                    "type": "event",
                    "event": {
                        "c": {"binary_sensor.porta": {"+": {"s": "on"}}}
                    },
                }
            )
            await socket.send_json(
                {
                    "id": 1,
                    "type": "event",
                    "event": {"c": {"binary_sensor.porta": {"+": {"s": "off"}}}},
                }
            )
            await socket.send_json(
                {
                    "id": 1,
                    "type": "event",
                    "event": {"c": {"binary_sensor.porta": {"+": {"s": "on"}}}},
                }
            )
            await socket.send_json(
                {
                    "id": 1,
                    "type": "event",
                    "event": {"c": {"binary_sensor.nao_permitido": {"+": {"s": "on"}}}},
                }
            )
            await socket.close()
            return socket

        aplicacao = web.Application()
        aplicacao.router.add_get("/api/websocket", websocket)
        servidor = TestServer(aplicacao)
        await servidor.start_server()
        notificar = AsyncMock()
        notificar.return_value = True
        listener = HomeAssistantAlertas(
            str(servidor.make_url("/")).rstrip("/"),
            "token-de-teste",
            ("binary_sensor.porta",),
            notificar,
        )
        try:
            with self.assertRaises(aiohttp.ClientError):
                await listener._escutar()
        finally:
            await servidor.close()

        notificar.assert_awaited_once_with(
            "binary_sensor.porta",
            "off",
            "on",
            {"friendly_name": "Porta", "device_class": "door"},
        )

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

        await self.cliente.chamar_servico(
            "climate",
            "set_temperature",
            "climate.sala",
            {"temperature": 21.5},
        )
        self.assertEqual(
            self.requests[-1],
            (
                "/api/services/climate/set_temperature",
                "Bearer token-de-teste",
                {"entity_id": "climate.sala", "temperature": 21.5},
            ),
        )
        with self.assertRaises(ValueError):
            await self.cliente.chamar_servico(
                "climate",
                "set_temperature",
                "climate.sala",
                {"temperature": 121},
            )

    def test_filtra_clima_energia_e_presenca(self) -> None:
        estados = [
            {"entity_id": "climate.sala", "state": "heat"},
            {"entity_id": "fan.quarto", "state": "off"},
            {
                "entity_id": "sensor.potencia",
                "state": "340",
                "attributes": {"device_class": "power", "unit_of_measurement": "W"},
            },
            {
                "entity_id": "sensor.temperatura",
                "state": "21",
                "attributes": {
                    "device_class": "temperature",
                    "unit_of_measurement": "°C",
                },
            },
            {"entity_id": "person.joao", "state": "home"},
            {"entity_id": "sensor.umidade", "state": "50"},
        ]

        self.assertEqual(
            [item["entity_id"] for item in filtrar_climas(estados)],
            ["climate.sala"],
        )
        self.assertEqual(
            [item["entity_id"] for item in filtrar_ventiladores(estados)],
            ["fan.quarto"],
        )
        self.assertEqual(
            [item["entity_id"] for item in filtrar_sensores_energia(estados)],
            ["sensor.potencia", "sensor.temperatura"],
        )
        self.assertEqual(
            [item["entity_id"] for item in filtrar_presencas(estados)],
            ["person.joao"],
        )

    def test_configuracao_de_alertas_exige_allowlist_de_sensores(self) -> None:
        ambiente = {
            "BOT_TOKEN": "test-token",
            "API_HOST": "127.0.0.1",
            "API_PORT": "8080",
            "API_TOKEN": "test-token",
            "CANAL_DE_PROMOCOES_DE_VOO": "1",
            "TICKET_PANEL_CHANNEL_ID": "2",
            "TICKET_CATEGORY_ID": "3",
            "HOME_ASSISTANT_URL": "http://home-assistant.test",
            "HOME_ASSISTANT_TOKEN": "test-token",
            "HOME_ASSISTANT_ALERT_CHANNEL_ID": "456",
            "HOME_ASSISTANT_ALERT_ENTITIES": "binary_sensor.porta,sensor.bateria",
            "HOME_ASSISTANT_ARRIVAL_SCENE": "scene.cheguei",
        }
        with patch.dict(os.environ, ambiente):
            from app.config import carregar_as_configuracoes

            configuracoes = carregar_as_configuracoes()

        self.assertEqual(configuracoes.home_assistant_alert_channel_id, 456)
        self.assertEqual(
            configuracoes.home_assistant_alert_entities,
            ("binary_sensor.porta", "sensor.bateria"),
        )
        self.assertEqual(
            configuracoes.home_assistant_arrival_scene,
            "scene.cheguei",
        )

        with patch.dict(
            os.environ,
            {**ambiente, "HOME_ASSISTANT_ALERT_ENTITIES": "light.sala"},
        ):
            with self.assertRaisesRegex(ValueError, "binary_sensor"):
                carregar_as_configuracoes()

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
            from app.commands.casa import BotaoAcaoSelecionado, PainelCasa

        painel = PainelCasa(
            self.cliente,
            123,
            [{"entity_id": "switch.tomada", "state": "off"}],
        )
        painel._executar_servico = AsyncMock()
        botao = next(
            item
            for item in painel.children
            if isinstance(item, BotaoAcaoSelecionado)
        )
        interacao = Mock()

        await botao.callback(interacao)

        painel._executar_servico.assert_awaited_once_with(
            interacao,
            "switch",
            "turn_on",
            "switch.tomada",
        )

    async def test_painel_pagina_todos_os_dispositivos_sem_perder_selecao(
        self,
    ) -> None:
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
            from app.commands.casa import (
                ITENS_POR_PAGINA,
                BotaoPaginacao,
                PainelCasa,
                SeletorDispositivo,
            )

        estados = [
            {
                "entity_id": f"light.lampada_{indice:02}",
                "state": "on" if indice % 2 else "off",
                "attributes": {"friendly_name": f"Lâmpada {indice:02}"},
            }
            for indice in range(53)
        ]
        painel = PainelCasa(self.cliente, 123, estados)
        encontrados = []
        botao_proxima = next(
            item
            for item in painel.children
            if isinstance(item, BotaoPaginacao) and item.direcao == 1
        )
        interacao = Mock()
        interacao.user.id = 123
        interacao.response.edit_message = AsyncMock()
        await botao_proxima.callback(interacao)
        self.assertEqual(painel.pagina, 1)
        interacao.response.edit_message.assert_awaited_once()

        for pagina in range(painel._total_paginas()):
            painel.pagina = pagina
            painel._criar_componentes()
            seletor = next(
                item
                for item in painel.children
                if isinstance(item, SeletorDispositivo)
            )
            itens_da_pagina = painel._itens_da_pagina()
            embed = painel.criar_embed()
            encontrados.extend(
                itens_da_pagina[int(opcao.value)]["entity_id"]
                for opcao in seletor.options
            )
            rodape = embed.footer.text or ""

            self.assertLessEqual(len(seletor.options), ITENS_POR_PAGINA)
            self.assertEqual(len(seletor.options), len(itens_da_pagina))
            for opcao in seletor.options:
                entidade = itens_da_pagina[int(opcao.value)]["entity_id"]
                self.assertIn(f"`{entidade}`", embed.description or "")
            self.assertIn(f"Itens {pagina * ITENS_POR_PAGINA + 1} a", rodape)
            linhas = [child.row for child in painel.children if child.row is not None]
            self.assertLessEqual(
                max(linhas),
                4,
            )
            self.assertLessEqual(
                sum(row == 4 for row in linhas),
                5,
            )

        self.assertEqual(len(encontrados), 53)
        self.assertEqual(len(set(encontrados)), 53)
        resumo = painel.criar_embed().fields[0].value or ""
        self.assertEqual(resumo.splitlines()[0], "Luzes: 26/53 ligadas")

    async def test_botao_de_cena_ativa_a_cena_selecionada(self) -> None:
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
            from app.commands.casa import BotaoAcaoSelecionado, PainelCasa

        cena = {
            "entity_id": "scene.noite",
            "state": "scening",
            "attributes": {"entity_id": ["light.sala"]},
        }
        painel = PainelCasa(self.cliente, 123, [cena])
        interacao = Mock()
        interacao.user.id = 123
        interacao.response.edit_message = AsyncMock()
        await painel.mudar_categoria(interacao, "scene")
        painel._executar_servico = AsyncMock()
        botao = next(
            item
            for item in painel.children
            if isinstance(item, BotaoAcaoSelecionado)
        )

        await botao.callback(interacao)

        painel._executar_servico.assert_awaited_once_with(
            interacao,
            "scene",
            "turn_on",
            "scene.noite",
        )

    async def test_categoria_filtra_entidades_sem_ocultar_dispositivos(self) -> None:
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
            from app.commands.casa import PainelCasa

        estados = [
            {
                "entity_id": "light.sala",
                "state": "on",
                "attributes": {"friendly_name": "Luz da sala"},
            },
            {"entity_id": "switch.tomada", "state": "off"},
        ]
        painel = PainelCasa(self.cliente, 123, estados)
        interacao = Mock()
        interacao.user.id = 123
        interacao.response.edit_message = AsyncMock()

        await painel.mudar_categoria(interacao, "switch")

        self.assertEqual(painel.categoria, "switch")
        self.assertEqual(
            [item["entity_id"] for item in painel._itens_filtrados()],
            ["switch.tomada"],
        )

    async def test_polling_edita_embed_somente_apos_mudanca_de_estado(self) -> None:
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
            from app.commands.casa import PainelCasa

        desligada = {"entity_id": "light.sala", "state": "off"}
        ligada = {"entity_id": "light.sala", "state": "on"}
        painel = PainelCasa(self.cliente, 123, [desligada])
        painel.message = Mock()
        painel.message.edit = AsyncMock()
        self.cliente.listar_estados = AsyncMock(return_value=[ligada])

        self.assertTrue(await painel._poll_once())
        embed = painel.message.edit.await_args.kwargs["embed"]
        self.assertIn("Ligado", embed.description)

        self.assertFalse(await painel._poll_once())
        painel.message.edit.assert_awaited_once()

    async def test_timeout_interrompe_polling_e_desativa_componentes(self) -> None:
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
            from app.commands.casa import PainelCasa

        painel = PainelCasa(
            self.cliente,
            123,
            [{"entity_id": "light.sala", "state": "off"}],
        )
        mensagem = Mock()
        mensagem.edit = AsyncMock()
        painel.iniciar_polling(mensagem)
        await asyncio.sleep(0)
        task = painel._poll_task

        await painel.on_timeout()

        self.assertIsNotNone(task)
        assert task is not None
        self.assertTrue(task.cancelled())
        self.assertTrue(
            all(
                item.disabled
                for item in painel.children
                if isinstance(item, (discord.ui.Button, discord.ui.Select))
            )
        )
        mensagem.edit.assert_awaited_once()
        self.assertIs(mensagem.edit.await_args.kwargs["view"], painel)
        embed = mensagem.edit.await_args.kwargs["embed"]
        self.assertIn("Painel expirado", embed.footer.text or "")

    async def test_painel_grupa_por_area_e_exibe_clima_e_energia(self) -> None:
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
            from app.commands.casa import PainelCasa

        estados = [
            {
                "entity_id": "light.sala",
                "state": "on",
                "attributes": {"friendly_name": "Luz da sala"},
            },
            {
                "entity_id": "climate.quarto",
                "state": "heat",
                "attributes": {
                    "friendly_name": "Termostato",
                    "min_temp": 16,
                    "max_temp": 30,
                    "target_temp_step": 0.5,
                    "temperature_unit": "°C",
                    "current_temperature": 20,
                    "temperature": 21,
                },
            },
            {
                "entity_id": "sensor.potencia",
                "state": "340",
                "attributes": {
                    "device_class": "power",
                    "unit_of_measurement": "W",
                },
            },
        ]
        painel = PainelCasa(
            self.cliente,
            123,
            estados,
            areas_por_entidade={
                "light.sala": "Sala",
                "climate.quarto": "Quarto",
            },
        )
        painel.categoria = "area"
        painel._criar_componentes()
        embed = painel.criar_embed()
        descricao = embed.description or ""

        self.assertEqual(
            [item["entity_id"] for item in painel._itens_filtrados()],
            ["climate.quarto", "light.sala"],
        )
        self.assertIn("Quarto / Termostato", descricao)
        self.assertIn("Sala / Luz da sala", descricao)
        self.assertEqual(len(painel.climas), 1)
        self.assertEqual(len(painel.sensores_energia), 1)

    async def test_cenas_favoritas_persistem_quando_marcadas_no_painel(self) -> None:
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
            from app.commands.casa import BotaoFavorito, PainelCasa

        with tempfile.TemporaryDirectory() as diretorio:
            armazenamento = FavoritosHomeAssistant(
                Path(diretorio) / "favorites.json"
            )
            painel = PainelCasa(
                self.cliente,
                123,
                [
                    {
                        "entity_id": "scene.noite",
                        "state": "scening",
                        "attributes": {"entity_id": ["light.sala"]},
                    }
                ],
                armazenamento_favoritos=armazenamento,
            )
            painel.categoria = "scene"
            painel._criar_componentes()
            botao = next(
                item for item in painel.children if isinstance(item, BotaoFavorito)
            )
            interacao = Mock()
            interacao.user.id = 123
            interacao.response.defer = AsyncMock()
            interacao.edit_original_response = AsyncMock()

            await botao.callback(interacao)

            self.assertEqual(armazenamento.listar(123), {"scene.noite"})
            self.assertTrue(interacao.edit_original_response.await_count)

    async def test_rotina_de_presenca_e_manual_e_so_chama_cena_configurada(
        self,
    ) -> None:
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
            from app.commands.casa import BotaoRotina, PainelCasa

        painel = PainelCasa(
            self.cliente,
            123,
            [
                {"entity_id": "person.joao", "state": "home"},
                {
                    "entity_id": "scene.cheguei",
                    "state": "scening",
                    "attributes": {"entity_id": ["light.sala"]},
                },
            ],
            cena_chegada="scene.cheguei",
        )
        painel.categoria = "presence"
        painel._criar_componentes()
        painel._executar_servico = AsyncMock()
        interacao = Mock()
        interacao.user.id = 123
        botao = next(
            item
            for item in painel.children
            if isinstance(item, BotaoRotina)
        )

        await botao.callback(interacao)

        painel._executar_servico.assert_awaited_once_with(
            interacao,
            "scene",
            "turn_on",
            "scene.cheguei",
        )

    async def test_setpoint_clima_respeita_limites_do_termostato(self) -> None:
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
            from app.commands.casa import ModalTemperatura, PainelCasa

        clima = {
            "entity_id": "climate.sala",
            "state": "heat",
            "attributes": {
                "min_temp": 16,
                "max_temp": 28,
                "target_temp_step": 0.5,
                "temperature_unit": "°C",
            },
        }
        painel = PainelCasa(self.cliente, 123, [clima])
        painel._executar_servico = AsyncMock()
        modal = ModalTemperatura(painel, clima)
        modal.entrada._value = "24.5"
        interacao = Mock()
        interacao.user.id = 123

        await modal.on_submit(interacao)

        painel._executar_servico.assert_awaited_once_with(
            interacao,
            "climate",
            "set_temperature",
            "climate.sala",
            {"temperature": 24.5},
        )

        modal_fora_dos_limites = ModalTemperatura(painel, clima)
        modal_fora_dos_limites.entrada._value = "29"
        interacao_invalida = Mock()
        interacao_invalida.user.id = 123
        interacao_invalida.response.send_message = AsyncMock()
        await modal_fora_dos_limites.on_submit(interacao_invalida)
        interacao_invalida.response.send_message.assert_awaited_once()
        self.assertEqual(painel._executar_servico.await_count, 1)


if __name__ == "__main__":
    unittest.main()
