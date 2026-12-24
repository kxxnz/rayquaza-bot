import os
from dataclasses import dataclass

from dotenv import load_dotenv


load_dotenv()


@dataclass(frozen=True)
class Configuracoes:
    bot_token: str
    command_prefix: str
    api_host: str
    api_port: int
    api_token: str
    notification_channel_id: int
    ticket_panel_channel_id: int
    ticket_category_id: int
    home_assistant_url: str | None
    home_assistant_token: str | None
    home_assistant_alert_channel_id: int | None
    home_assistant_alert_entities: tuple[str, ...]
    home_assistant_arrival_scene: str | None
    home_assistant_departure_scene: str | None


def obter_id_canal_opcional(nome: str) -> int | None:
    valor = os.getenv(nome)
    if valor is None or not valor.strip():
        return None

    try:
        canal_id = int(valor)
    except ValueError as erro:
        raise ValueError(f"A variável '{nome}' deve ser um ID numérico.") from erro
    if canal_id <= 0:
        raise ValueError(f"A variável '{nome}' deve ser um ID positivo.")
    return canal_id


def obter_entidades_alerta() -> tuple[str, ...]:
    valor = os.getenv("HOME_ASSISTANT_ALERT_ENTITIES", "")
    entidades = tuple(dict.fromkeys(item.strip() for item in valor.split(",") if item.strip()))
    if any(
        not entidade.startswith(("binary_sensor.", "sensor."))
        for entidade in entidades
    ):
        raise ValueError(
            "HOME_ASSISTANT_ALERT_ENTITIES aceita somente IDs binary_sensor.* ou sensor.*."
        )
    return entidades


def obter_cena_opcional(nome: str) -> str | None:
    valor = os.getenv(nome)
    if valor is None or not valor.strip():
        return None
    cena = valor.strip()
    if not cena.startswith("scene."):
        raise ValueError(f"A variável '{nome}' deve ser um ID scene.*.")
    return cena


def carregar_as_configuracoes() -> Configuracoes:
    bot_token = os.getenv("BOT_TOKEN")
    api_host = os.getenv("API_HOST")
    api_port = int(os.getenv("API_PORT", ""))
    api_token = os.getenv("API_TOKEN")
    notification_channel_id = int(os.getenv("CANAL_DE_PROMOCOES_DE_VOO", ""))
    ticket_panel_channel_id = int(os.getenv("TICKET_PANEL_CHANNEL_ID", ""))
    ticket_category_id = int(os.getenv("TICKET_CATEGORY_ID", ""))
    home_assistant_url = os.getenv("HOME_ASSISTANT_URL") or None
    home_assistant_token = os.getenv("HOME_ASSISTANT_TOKEN") or None

    if not bot_token:
        raise ValueError("O token do bot nao foi configurado/encontrado.")
    if not api_host:
        raise ValueError("O host da API nao foi configurado/encontrado.")
    if not api_port:
        raise ValueError("A porta da API nao foi configurada/encontrada.")
    if not api_token:
        raise ValueError("O token da API nao foi configurado/encontrado.")
    if not notification_channel_id:
        raise ValueError(
            "O ID do canal de notificacoes nao foi configurado/encontrado."
        )
    if not ticket_panel_channel_id:
        raise ValueError("O ID do canal de ticket nao foi configurado/encontrado.")
    if not ticket_category_id:
        raise ValueError("O ID da categoria de ticket nao foi configurado/encontrado.")
    if bool(home_assistant_url) != bool(home_assistant_token):
        raise ValueError(
            "HOME_ASSISTANT_URL e HOME_ASSISTANT_TOKEN devem ser configurados juntos."
        )

    return Configuracoes(
        bot_token=bot_token,
        command_prefix=".",
        api_host=api_host,
        api_port=api_port,
        api_token=api_token,
        notification_channel_id=notification_channel_id,
        ticket_category_id=ticket_category_id,
        ticket_panel_channel_id=ticket_panel_channel_id,
        home_assistant_url=home_assistant_url,
        home_assistant_token=home_assistant_token,
        home_assistant_alert_channel_id=obter_id_canal_opcional(
            "HOME_ASSISTANT_ALERT_CHANNEL_ID"
        ),
        home_assistant_alert_entities=obter_entidades_alerta(),
        home_assistant_arrival_scene=obter_cena_opcional(
            "HOME_ASSISTANT_ARRIVAL_SCENE"
        ),
        home_assistant_departure_scene=obter_cena_opcional(
            "HOME_ASSISTANT_DEPARTURE_SCENE"
        ),
    )


configuracoes = carregar_as_configuracoes()
