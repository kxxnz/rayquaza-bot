import time

import discord
from discord.ext import commands


class ComandosGerais(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot
        self._iniciado_em = time.monotonic()

    @commands.command(name="ping", help="Mostra a latência da conexão com o Discord.")
    async def ping(self, contexto: commands.Context) -> None:
        latencia = round(self.bot.latency * 1000)  # Converter para milissegundos

        await contexto.send(f"Pong! Latência: {latencia}ms")

    @commands.command(name="status", help="Mostra o estado e o tempo online do bot.")
    async def status(self, contexto: commands.Context) -> None:
        segundos = int(time.monotonic() - self._iniciado_em)
        dias, restante = divmod(segundos, 86_400)
        horas, restante = divmod(restante, 3_600)
        minutos = restante // 60
        uptime = f"{dias}d {horas}h {minutos}min"

        embed = discord.Embed(
            title="📡 Status do Rayquaza",
            description="Resumo da conexão atual do bot.",
            color=discord.Color.blurple(),
        )
        embed.add_field(
            name="Conexão",
            value="🟢 Online" if self.bot.is_ready() else "🔴 Offline",
            inline=True,
        )
        embed.add_field(
            name="Latência",
            value=f"{round(self.bot.latency * 1000)} ms",
            inline=True,
        )
        embed.add_field(name="Servidores", value=str(len(self.bot.guilds)), inline=True)
        embed.add_field(name="Tempo online", value=uptime, inline=False)

        await contexto.send(embed=embed)

    @commands.command(name="sobre", help="Apresenta o Rayquaza.")
    async def sobre(self, contexto: commands.Context) -> None:
        embed = discord.Embed(
            title="Sobre o Rayquaza",
            description="Automações, integrações e utilidades para o Discord.",
            color=discord.Color.blurple(),
        )
        embed.add_field(
            name="O que eu faço",
            value="⚙️ Automações\n🔗 Integrações\n🧰 Utilidades",
            inline=False,
        )
        embed.set_footer(text="Rayquaza • Bot para Discord")

        await contexto.send(embed=embed)

    @commands.command(
        name="pfp", help="Exibe seu avatar ou o avatar de outro usuário."
    )
    async def pfp(
        self, contexto: commands.Context, usuario_informado: str | None = None
    ) -> None:
        usuario = contexto.author

        if usuario_informado:
            usuario = await self.buscar_usuario(contexto, usuario_informado)

            if usuario is None:
                await contexto.reply(
                    "Não foi possível encontrar esse usuário.",
                    mention_author=False,
                )
                return

        avatar = usuario.display_avatar.replace(size=1024)

        embed = discord.Embed(
            title=f"Avatar de {usuario.display_name}",
            description="Imagem em alta resolução",
            color=discord.Color.blurple(),
        )

        embed.set_image(url=avatar.url)
        embed.set_footer(text="Use o botão abaixo para abrir ou baixar a imagem.")

        view = discord.ui.View()

        view.add_item(
            discord.ui.Button(
                label="Abrir ou baixar imagem",
                style=discord.ButtonStyle.link,
                url=avatar.url,
                emoji="📥",
            )
        )

        await contexto.reply(embed=embed, view=view, mention_author=False)

    async def buscar_usuario(
        self, contexto: commands.Context, valor: str
    ) -> discord.User | discord.Member | None:
        try:
            return await commands.MemberConverter().convert(contexto, valor)
        except commands.MemberNotFound:
            pass

        usuario_id = valor.replace("<@", "").replace("!", "").replace(">", "")

        if not usuario_id.isdigit():
            return None

        try:
            return await self.bot.fetch_user(int(usuario_id))
        except (discord.NotFound, discord.HTTPException):
            return None


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(ComandosGerais(bot))
