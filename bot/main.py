import discord
import asyncio
import os

from discord.ext import commands
from dotenv import load_dotenv
from discord.app_commands import AppCommandError
from discord import Embed, Color, app_commands
import traceback
from util.log_manager import setup_logging, get_logger

load_dotenv()
CLIENT_KEY = os.getenv("CLIENT_KEY")
APPLICATION_ID = os.getenv("APPLICATION_ID")

class MyBot(commands.Bot):
    def __init__(self):
        super().__init__(
            command_prefix=".",
            intents=discord.Intents.all(),
            application_id=APPLICATION_ID,
        )
        self.listener_errors = 0  # Reported (and reset) by the daily tracking report

    async def setup_hook(self):
        cog_count, cogs_loaded = await self.load_cogs()
        await self.tree.sync()

    async def load_cogs(self):
        log = get_logger(__name__)
        count = 0
        success = 0
        for filename in os.listdir("bot/cogs"):
            log.info(f"Attempting to load cog: {filename}")
            if filename.endswith(".py") and "__init__" not in filename:
                count += 1
                try:
                    await self.load_extension(f"cogs.{filename[:-3]}")
                    success += 1
                except Exception:
                    log.exception(f"Failed to load cog: {filename}")
                
        log.info(f"Successfully loaded {success}/{count} cogs.")
        return count, success

    async def on_error(self, event_method, *args, **kwargs):
        self.listener_errors += 1
        get_logger(__name__).exception(f"LISTENER_FAILED: {event_method}")


client = MyBot()


@client.tree.error
async def on_app_command_error(
    interaction: discord.Interaction, error: AppCommandError
):
    if isinstance(error, app_commands.errors.CommandOnCooldown):
        await interaction.response.send_message(
            embed=Embed(
                description="This command is currently on cooldown, as it can only be used once every 2 minutes.",
                color=Color.red(),
            ),
            ephemeral=True,
        )
    elif isinstance(error, app_commands.errors.MissingPermissions):
        await interaction.response.send_message(
            embed=Embed(description="Only admins can use this command.", color=Color.red()),
            ephemeral=True,
        )
    else:
        error = getattr(error, "original", error)
        name = interaction.command.qualified_name if interaction.command else "unknown"
        get_logger(__name__).error(f"COMMAND_FAILED: /{name}", exc_info=error)
        if not interaction.response.is_done():
            await interaction.response.send_message(
                embed=Embed(
                    description="Something went wrong while running this command.",
                    color=Color.red(),
                ),
                ephemeral=True,
            )


async def main():
    setup_logging("bot/logs/bot.log")
    async with client:
        await client.start(CLIENT_KEY)


asyncio.run(main())
