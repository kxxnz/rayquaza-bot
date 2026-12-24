from __future__ import annotations

import asyncio
import json
import math
from pathlib import Path
from threading import Lock
from typing import Any
from urllib.parse import urlsplit

import aiohttp


EstadoHomeAssistant = dict[str, Any]


def url_websocket(base_url: str) -> str:
    partes = urlsplit(base_url)
    esquema = "wss" if partes.scheme == "https" else "ws"
    return f"{esquema}://{partes.netloc}/api/websocket"


async def autenticar_websocket(socket: aiohttp.ClientWebSocketResponse, token: str) -> None:
    mensagem = await socket.receive_json()
    if mensagem.get("type") != "auth_required":
        raise ValueError("Resposta de autenticação WebSocket inválida.")

    await socket.send_json({"type": "auth", "access_token": token})
    mensagem = await socket.receive_json()
    if mensagem.get("type") != "auth_ok":
        raise PermissionError("O Home Assistant recusou o token WebSocket.")


async def solicitar_websocket(
    socket: aiohttp.ClientWebSocketResponse,
    comando_id: int,
    tipo: str,
) -> Any:
    await socket.send_json({"id": comando_id, "type": tipo})
    resposta = await socket.receive_json()

    if resposta.get("type") != "result" or resposta.get("id") != comando_id:
        raise ValueError(f"Resposta inválida para o comando {tipo}.")
    if not resposta.get("success"):
        erro = resposta.get("error")
        mensagem = erro.get("message", "erro desconhecido") if isinstance(erro, dict) else "erro desconhecido"
        raise ValueError(f"Home Assistant recusou {tipo}: {mensagem}")

    return resposta.get("result")


def filtrar_dispositivos(
    estados: list[EstadoHomeAssistant],
) -> list[EstadoHomeAssistant]:
    return [
        estado
        for estado in estados
        if isinstance(estado.get("entity_id"), str)
        and estado["entity_id"].split(".", 1)[0] in {"light", "switch"}
    ]


def filtrar_climas(estados: list[EstadoHomeAssistant]) -> list[EstadoHomeAssistant]:
    return [
        estado
        for estado in estados
        if isinstance(estado.get("entity_id"), str)
        and estado["entity_id"].startswith("climate.")
    ]


def filtrar_ventiladores(
    estados: list[EstadoHomeAssistant],
) -> list[EstadoHomeAssistant]:
    return [
        estado
        for estado in estados
        if isinstance(estado.get("entity_id"), str)
        and estado["entity_id"].startswith("fan.")
    ]


def filtrar_sensores_energia(
    estados: list[EstadoHomeAssistant],
) -> list[EstadoHomeAssistant]:
    classes_energia = {"energy", "power", "temperature"}
    unidades_energia = {"W", "kW", "Wh", "kWh", "MWh", "°C", "°F"}
    sensores = []

    for estado in estados:
        entidade = estado.get("entity_id")
        atributos = estado.get("attributes")
        if not isinstance(entidade, str) or not entidade.startswith("sensor."):
            continue
        if not isinstance(atributos, dict):
            continue
        if (
            atributos.get("device_class") in classes_energia
            or atributos.get("unit_of_measurement") in unidades_energia
        ):
            sensores.append(estado)

    return sensores


def filtrar_presencas(estados: list[EstadoHomeAssistant]) -> list[EstadoHomeAssistant]:
    return [
        estado
        for estado in estados
        if isinstance(estado.get("entity_id"), str)
        and estado["entity_id"].split(".", 1)[0] in {"person", "device_tracker"}
    ]


def filtrar_cenas_so_de_luzes(
    estados: list[EstadoHomeAssistant],
) -> list[EstadoHomeAssistant]:
    cenas = []

    for estado in estados:
        entidade = estado.get("entity_id")
        atributos = estado.get("attributes")
        alvos = atributos.get("entity_id") if isinstance(atributos, dict) else None

        if (
            isinstance(entidade, str)
            and entidade.startswith("scene.")
            and isinstance(alvos, list)
            and alvos
            and all(
                isinstance(alvo, str) and alvo.startswith("light.")
                for alvo in alvos
            )
        ):
            cenas.append(estado)

    return cenas


class HomeAssistantClient:
    SERVICOS_PERMITIDOS = {
        ("light", "turn_on"),
        ("light", "turn_off"),
        ("switch", "turn_on"),
        ("switch", "turn_off"),
        ("scene", "turn_on"),
        ("climate", "turn_on"),
        ("climate", "turn_off"),
        ("climate", "set_temperature"),
        ("fan", "turn_on"),
        ("fan", "turn_off"),
    }

    def __init__(self, base_url: str, token: str) -> None:
        parsed_url = urlsplit(base_url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            raise ValueError("HOME_ASSISTANT_URL deve ser uma URL HTTP(S) válida.")
        if parsed_url.username or parsed_url.password:
            raise ValueError("Use HOME_ASSISTANT_TOKEN, não credenciais na URL.")
        if not token:
            raise ValueError("HOME_ASSISTANT_TOKEN não foi configurado.")

        self.base_url = f"{parsed_url.scheme}://{parsed_url.netloc}"
        self.websocket_url = url_websocket(self.base_url)
        self.token = token
        self.headers = {"Authorization": f"Bearer {token}"}
        self.timeout = aiohttp.ClientTimeout(total=10)

    async def listar_estados(self) -> list[EstadoHomeAssistant]:
        async with aiohttp.ClientSession(
            headers=self.headers,
            timeout=self.timeout,
        ) as sessao:
            async with sessao.get(f"{self.base_url}/api/states") as resposta:
                resposta.raise_for_status()
                estados = await resposta.json()

        if not isinstance(estados, list) or not all(
            isinstance(estado, dict) for estado in estados
        ):
            raise ValueError("Home Assistant retornou estados em formato inválido.")

        return estados

    async def listar_areas_por_entidade(self) -> dict[str, str]:
        comandos = (
            "config/area_registry/list",
            "config/device_registry/list",
            "config/entity_registry/list_for_display",
        )
        timeout = aiohttp.ClientTimeout(total=15)
        async with aiohttp.ClientSession(timeout=timeout) as sessao:
            async with sessao.ws_connect(self.websocket_url, heartbeat=20) as socket:
                await autenticar_websocket(socket, self.token)
                resultados = [
                    await solicitar_websocket(socket, indice, comando)
                    for indice, comando in enumerate(comandos, start=1)
                ]

        areas, dispositivos, registro_entidades = resultados
        if not isinstance(areas, list) or not isinstance(dispositivos, list):
            raise ValueError("Registro de áreas ou dispositivos do Home Assistant inválido.")
        if not isinstance(registro_entidades, dict) or not isinstance(
            registro_entidades.get("entities"), list
        ):
            raise ValueError("Registro de entidades do Home Assistant inválido.")

        nomes_areas = {
            area["area_id"]: area["name"]
            for area in areas
            if isinstance(area, dict)
            and isinstance(area.get("area_id"), str)
            and isinstance(area.get("name"), str)
        }
        areas_dispositivos = {
            dispositivo["id"]: dispositivo["area_id"]
            for dispositivo in dispositivos
            if isinstance(dispositivo, dict)
            and isinstance(dispositivo.get("id"), str)
            and isinstance(dispositivo.get("area_id"), str)
        }

        areas_entidades = {}
        for entidade in registro_entidades["entities"]:
            if not isinstance(entidade, dict) or not isinstance(entidade.get("ei"), str):
                continue
            area_id = entidade.get("ai") or areas_dispositivos.get(entidade.get("di"))
            if area_id in nomes_areas:
                areas_entidades[entidade["ei"]] = nomes_areas[area_id]

        return areas_entidades

    async def chamar_servico(
        self,
        dominio: str,
        servico: str,
        entidade: str,
        dados: dict[str, int | float | list[int]] | None = None,
    ) -> None:
        if (dominio, servico) not in self.SERVICOS_PERMITIDOS:
            raise ValueError("Ação Home Assistant não permitida.")

        if not entidade.startswith(f"{dominio}."):
            raise ValueError("Entidade não permitida para esta ação.")

        payload: dict[str, Any] = {"entity_id": entidade}
        if dados:
            if dominio == "light" and servico == "turn_on":
                if set(dados) - {"brightness_pct", "rgb_color"}:
                    raise ValueError("Parâmetro de luz não permitido.")

                brilho = dados.get("brightness_pct")
                if brilho is not None and (
                    type(brilho) is not int or not 1 <= brilho <= 100
                ):
                    raise ValueError("Brilho deve estar entre 1 e 100.")

                cor = dados.get("rgb_color")
                if cor is not None and (
                    not isinstance(cor, list)
                    or len(cor) != 3
                    or any(type(canal) is not int or not 0 <= canal <= 255 for canal in cor)
                ):
                    raise ValueError("A cor RGB deve conter três valores entre 0 e 255.")
            elif dominio == "climate" and servico == "set_temperature":
                temperatura = dados.get("temperature")
                if (
                    set(dados) != {"temperature"}
                    or isinstance(temperatura, bool)
                    or not isinstance(temperatura, (int, float))
                    or not math.isfinite(temperatura)
                    or not 0 <= temperatura <= 120
                ):
                    raise ValueError("Temperatura deve ficar entre 0 e 120 graus.")
            else:
                raise ValueError("Dados extras não permitidos para esta ação.")

            payload.update(dados)

        url = f"{self.base_url}/api/services/{dominio}/{servico}"
        async with aiohttp.ClientSession(
            headers=self.headers,
            timeout=self.timeout,
        ) as sessao:
            async with sessao.post(url, json=payload) as resposta:
                resposta.raise_for_status()
                await resposta.read()


class FavoritosHomeAssistant:
    def __init__(
        self,
        caminho: Path = Path("data/home_assistant_favorites.json"),
    ) -> None:
        self.caminho = caminho
        self._lock = Lock()

    def listar(self, usuario_id: int) -> set[str]:
        with self._lock:
            dados = self._ler()
            return set(dados.get(str(usuario_id), set()))

    def alternar(self, usuario_id: int, entidade: str) -> set[str]:
        if not entidade.startswith("scene."):
            raise ValueError("Somente cenas podem ser favoritas.")

        with self._lock:
            dados = self._ler()
            favoritos = dados.setdefault(str(usuario_id), set())
            if entidade in favoritos:
                favoritos.remove(entidade)
            else:
                favoritos.add(entidade)

            self.caminho.parent.mkdir(parents=True, exist_ok=True)
            temporario = self.caminho.with_suffix(self.caminho.suffix + ".tmp")
            temporario.write_text(
                json.dumps(
                    {usuario: sorted(itens) for usuario, itens in dados.items()},
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            temporario.replace(self.caminho)
            return set(favoritos)

    def _ler(self) -> dict[str, set[str]]:
        if not self.caminho.exists():
            return {}

        try:
            dados = json.loads(self.caminho.read_text(encoding="utf-8"))
        except json.JSONDecodeError as erro:
            raise ValueError("Arquivo de favoritos está inválido.") from erro

        if not isinstance(dados, dict) or any(
            not isinstance(usuario, str)
            or not isinstance(itens, list)
            or any(not isinstance(item, str) or not item.startswith("scene.") for item in itens)
            for usuario, itens in dados.items()
        ):
            raise ValueError("Arquivo de favoritos está em formato inválido.")

        return {usuario: set(itens) for usuario, itens in dados.items()}


async def conectar_websocket(
    sessao: aiohttp.ClientSession,
    url: str,
    token: str,
) -> aiohttp.ClientWebSocketResponse:
    socket = await sessao.ws_connect(url, heartbeat=25)
    try:
        await autenticar_websocket(socket, token)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, PermissionError):
        await socket.close()
        raise
    return socket
