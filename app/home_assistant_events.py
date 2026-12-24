import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp

from app.home_assistant import conectar_websocket, url_websocket

logger = logging.getLogger(__name__)

AlertCallback = Callable[[str, str, str, dict[str, Any]], Awaitable[bool]]
INTERVALO_ANTISPAM_ALERTA = 60


class HomeAssistantAlertas:
    def __init__(
        self,
        base_url: str,
        token: str,
        entidades: tuple[str, ...],
        notificar: AlertCallback,
    ) -> None:
        if not entidades:
            raise ValueError("Configure entidades para ativar alertas Home Assistant.")

        self.url = url_websocket(base_url)
        self.token = token
        self.entidades = set(entidades)
        self.notificar = notificar
        # ponytail: fixed per-entity cooldown; make configurable only if real alerts need it.
        self._ultimo_alerta: dict[str, float] = {}

    async def executar(self) -> None:
        espera = 5
        while True:
            try:
                await self._escutar()
            except asyncio.CancelledError:
                raise
            except (aiohttp.ClientError, asyncio.TimeoutError, PermissionError, ValueError) as erro:
                logger.warning(
                    "Conexão de alertas Home Assistant interrompida | erro=%s | próxima_tentativa=%ds",
                    type(erro).__name__,
                    espera,
                )
                await asyncio.sleep(espera)
                espera = min(espera * 2, 300)
            else:
                espera = 5

    async def _escutar(self) -> None:
        timeout = aiohttp.ClientTimeout(total=None, sock_connect=10)
        async with aiohttp.ClientSession(timeout=timeout) as sessao:
            async with await conectar_websocket(sessao, self.url, self.token) as socket:
                await socket.send_json(
                    {
                        "id": 1,
                        "type": "subscribe_entities",
                        "entity_ids": sorted(self.entidades),
                    }
                )
                confirmacao = await socket.receive_json()
                if (
                    confirmacao.get("type") != "result"
                    or confirmacao.get("id") != 1
                    or not confirmacao.get("success")
                ):
                    raise ValueError("Home Assistant recusou a inscrição de alertas.")

                estados: dict[str, dict[str, Any]] = {}
                async for mensagem in socket:
                    if mensagem.type == aiohttp.WSMsgType.ERROR:
                        raise aiohttp.ClientError("WebSocket do Home Assistant falhou.")
                    if mensagem.type != aiohttp.WSMsgType.TEXT:
                        continue

                    conteudo = mensagem.json()
                    if conteudo.get("type") != "event" or conteudo.get("id") != 1:
                        continue
                    evento = conteudo.get("event")
                    if not isinstance(evento, dict):
                        continue

                    for entidade, estado in evento.get("a", {}).items():
                        if entidade in self.entidades and isinstance(estado, dict):
                            estados[entidade] = estado

                    for entidade, alteracoes in evento.get("c", {}).items():
                        if entidade not in self.entidades or not isinstance(alteracoes, dict):
                            continue

                        anterior = estados.get(entidade, {})
                        atual = dict(anterior)
                        novos_valores = alteracoes.get("+", {})
                        removidos = alteracoes.get("-", [])
                        if isinstance(novos_valores, dict):
                            atual.update(novos_valores)
                        if isinstance(removidos, list):
                            for chave in removidos:
                                atual.pop(chave, None)

                        estado_anterior = anterior.get("s")
                        estado_atual = atual.get("s")
                        atributos = atual.get("a")
                        if not isinstance(atributos, dict):
                            atributos = {}

                        if (
                            estado_anterior != estado_atual
                            and isinstance(estado_atual, str)
                            and self._deve_alertar(
                                entidade,
                                estado_anterior,
                                estado_atual,
                                atributos,
                            )
                            and self._fora_do_cooldown(entidade)
                        ):
                            enviado = await self.notificar(
                                entidade,
                                estado_anterior if isinstance(estado_anterior, str) else "desconhecido",
                                estado_atual,
                                atributos,
                            )
                            if enviado:
                                self._ultimo_alerta[entidade] = time.monotonic()

                        estados[entidade] = atual

                    for entidade in evento.get("r", []):
                        estados.pop(entidade, None)

                raise aiohttp.ClientError("WebSocket do Home Assistant foi fechado.")

    def _deve_alertar(
        self,
        entidade: str,
        anterior: str | None,
        atual: str,
        atributos: dict[str, Any],
    ) -> bool:
        if atual == "unavailable":
            return anterior != "unavailable"
        if entidade.startswith("binary_sensor."):
            return atual == "on" and anterior != "on"
        if (
            entidade.startswith("sensor.")
            and atributos.get("device_class") == "battery"
        ):
            try:
                valor = float(atual)
            except ValueError:
                return False
            try:
                valor_anterior = float(anterior) if anterior is not None else 100.0
            except ValueError:
                valor_anterior = 100.0
            return valor <= 20 and valor_anterior > 20
        return False

    def _fora_do_cooldown(self, entidade: str) -> bool:
        agora = time.monotonic()
        ultimo = self._ultimo_alerta.get(entidade, float("-inf"))
        return agora - ultimo >= INTERVALO_ANTISPAM_ALERTA
