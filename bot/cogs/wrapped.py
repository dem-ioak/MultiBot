import discord
from discord import ButtonStyle, Embed, Color, app_commands
from discord.ext import commands
from discord.ui import Button, View, DynamicItem
from pymongo.errors import DuplicateKeyError
import asyncio
import os
import time

from util.constants import USERS, BOT_STATE, FORBIDDEN_COMMAND, MY_USER_ID
from util.helper_functions import run_db, user_defaults
from util.log_manager import get_logger

# The only things that need changing for a new year: this, and the two server maps below
WRAPPED_YEAR = 2026
WRAPPED_DIR = f"Wrapped{WRAPPED_YEAR}"

SENT_FIELD = f"sent_wrapped_{WRAPPED_YEAR}"
ANNOUNCED_FIELD = f"announced_wrapped_{WRAPPED_YEAR}"
# Until /announce runs, only MY_USER_ID can open a Wrapped, so it can be tested without anyone seeing it early
RELEASE_ID = f"wrapped_{WRAPPED_YEAR}_released"

# Display names, for servers that should be called something other than their Discord name
SERVER_NAMES = {
    1118721668970467428: "DA SUPA SERVER",
    529893177524617221: "DAMNIT",
}

# Where the 📨 Share button posts someone's summary card
SHARE_CHANNELS = {
    1118721668970467428: 1586185053300461692,  # SUPA #wrapped-2026
    529893177524617221: 1586185050003865620,  # DAMNIT #wrapped-2026
}

# Built by the wrapped scripts: WRAPPED_DIR/<server id>/<user id>/
VIDEO_FILE = "wrapped.mp4"
CARD_FILE = "card.png"

# Discord allows up to 10 attachments in one message
MAX_VIDEOS = 10
OPEN_COOLDOWN = 60
ANNOUNCE_DELAY = 1

WRAPPED_ALREADY_SENT = Embed(description="You've already shared your wrapped!", color = Color.red())
NOT_ELIGIBLE = Embed(description=f"Sorry, but you're not eligible for a {WRAPPED_YEAR} Wrapped in any Yeat Bot server. This is because there was not enough activity to create one.",
                     color = Color.red())
NOT_RELEASED = Embed(description=f"{WRAPPED_YEAR} Wrapped isn't out yet. You'll get a DM when it is!", color = Color.red())
NO_LONGER_AVAILABLE = Embed(description="This wrapped is no longer available.", color = Color.red())
SHARE_FAILED = Embed(description="Your wrapped could not be shared right now. Please try again later.", color = Color.red())
DMS_CLOSED = Embed(description="I could not DM you your wrapped. Allow direct messages from server members, then try again.", color = Color.red())
WRAPPED_SENT = Embed(description=f"✅ Your WRAPPED {WRAPPED_YEAR} has been sent to your DMs!", color = Color.green())

# When each user's wrapped was last delivered by /wrapped, to enforce OPEN_COOLDOWN
last_opened = {}


def get_server_name(client, server_id):
    if server_id in SERVER_NAMES:
        return SERVER_NAMES[server_id]

    server = client.get_guild(server_id)
    return server.name if server else "SERVER"


def get_file_path(server_id, user_id, file_name):
    return f"{WRAPPED_DIR}/{server_id}/{user_id}/{file_name}"


def eligibility_check(user_id, server_id):
    return all(
        os.path.exists(get_file_path(server_id, user_id, file_name))
        for file_name in (VIDEO_FILE, CARD_FILE)
    )


def get_wrapped_servers():
    """Every server that has wrapped data, sorted to guarantee order is preserved"""
    if not os.path.isdir(WRAPPED_DIR):
        return []
    return sorted(int(name) for name in os.listdir(WRAPPED_DIR) if name.isdigit())


def get_user_servers(user_id):
    """The servers this user has a wrapped for"""
    return [s for s in get_wrapped_servers() if eligibility_check(user_id, s)][:MAX_VIDEOS]


async def is_released():
    return bool(await run_db(BOT_STATE.find_one, {"_id": RELEASE_ID}))


async def can_open(user_id):
    return user_id == MY_USER_ID or await is_released()


def get_welcome(client, server_ids):
    names = [f"**{get_server_name(client, s)}**" for s in server_ids]
    where = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    videos = "Your video is" if len(names) == 1 else "Your videos are"
    places = "the server" if len(names) == 1 else "each server"
    return (
        f"# 🎉 WELCOME TO WRAPPED {WRAPPED_YEAR}\n"
        f"Your year on Discord: who you were in calls with, how you talk, and more. "
        f"{videos} below, for {where}.\n\n"
        f"When you're done watching, hit 📨 to share your summary card with {places}.\n"
        f"-# Developed by **@.demetri** · Powered by <@762465131736989696> · Lost this message? Run **/wrapped** to get it again."
    )


async def send_wrapped(client, user, server_ids):
    """DMs the user one message with every video of theirs and a Share button. Raises discord.HTTPException on failure"""
    files = [
        discord.File(
            get_file_path(server_id, user.id, VIDEO_FILE),
            filename=f"{get_server_name(client, server_id).replace(' ', '_')}_WRAPPED_{WRAPPED_YEAR}.mp4",
        )
        for server_id in server_ids
    ]
    view = View(timeout=None)
    view.add_item(ShareWrappedButton())
    await user.send(
        get_welcome(client, server_ids),
        files=files,
        view=view,
        allowed_mentions=discord.AllowedMentions.none(),
    )


# The button carries no state and belongs to whoever clicks it, so it never times out and keeps working after the bot restarts
class ShareWrappedButton(DynamicItem[Button], template=r"wrapped:share(?::\d+)?"):
    def __init__(self):
        super().__init__(
            Button(style=ButtonStyle.green, emoji="📨", label="Share my Wrapped", custom_id="wrapped:share")
        )

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls()

    async def share_to(self, interaction, server_id, log):
        """Posts the user's card in one server. Returns the channel on success, "sent" if already shared, None on failure"""
        channel = interaction.client.get_channel(SHARE_CHANNELS.get(server_id))
        card_path = get_file_path(server_id, interaction.user.id, CARD_FILE)
        if channel is None or not os.path.exists(card_path):
            return None

        # Claim the share in one step, so two quick clicks cannot both get through.
        # If it was already claimed nothing matches, and the upsert collides with the existing user
        primary_key = {"guild_id": server_id, "user_id": interaction.user.id}
        try:
            await run_db(
                USERS.update_one,
                {"_id": primary_key, SENT_FIELD: {"$ne": True}},
                {"$set": {SENT_FIELD: True}, "$setOnInsert": user_defaults()},
                upsert=True,
            )
        except DuplicateKeyError:
            return "sent"

        server_name = get_server_name(interaction.client, server_id)
        embed = Embed(title = f"{server_name} WRAPPED {WRAPPED_YEAR}")
        embed.color = Color.blurple()
        embed.description = f"{interaction.user.mention} shared their wrapped!"
        embed.set_image(url="attachment://" + CARD_FILE)
        try:
            await channel.send(embed = embed, file = discord.File(card_path, filename=CARD_FILE))
        except discord.HTTPException:
            # Nothing was posted, so give them their share back
            log.exception(f"Failed to share wrapped to server {server_id}")
            await run_db(USERS.update_one, {"_id": primary_key}, {"$set": {SENT_FIELD: False}})
            return None

        log.info(f"Shared {server_name} WRAPPED {WRAPPED_YEAR}")
        return channel

    async def callback(self, interaction: discord.Interaction):
        log = get_logger(__name__, user=interaction.user.name)
        await interaction.response.defer(ephemeral=True)

        server_ids = [s for s in get_user_servers(interaction.user.id) if s in SHARE_CHANNELS]
        if not server_ids:
            await interaction.followup.send(embed=NO_LONGER_AVAILABLE, ephemeral=True)
            return

        shared, already, failed = [], 0, 0
        for server_id in server_ids:
            result = await self.share_to(interaction, server_id, log)
            if result == "sent":
                already += 1
            elif result is None:
                failed += 1
            else:
                shared.append(f"{result.mention} ({get_server_name(interaction.client, server_id)})")

        if shared:
            text = "✅ Shared in " + " and ".join(shared) + "!"
            if failed:
                text += "\nOne of the servers didn't go through. Hit 📨 again in a bit to retry it."
            await interaction.followup.send(text, ephemeral=True)
        elif failed:
            await interaction.followup.send(embed=SHARE_FAILED, ephemeral=True)
        else:
            await interaction.followup.send(embed=WRAPPED_ALREADY_SENT, ephemeral=True)


class Wrapped(commands.Cog):
    def __init__(self, client):
        self.client = client

    @app_commands.command(description="Get your Wrapped videos in your DMs")
    async def wrapped(self, interaction: discord.Interaction):
        # This can be ran from DMs, where there is no server
        server_name = interaction.guild.name if interaction.guild else "DM"
        log = get_logger(__name__, server=server_name, user=interaction.user.name)
        log.info(f"COMMAND_INVOKED: /wrapped")

        user_id = interaction.user.id
        if not await can_open(user_id):
            await interaction.response.send_message(embed=NOT_RELEASED, ephemeral=True)
            return

        server_ids = get_user_servers(user_id)
        if not server_ids:
            await interaction.response.send_message(embed=NOT_ELIGIBLE, ephemeral=True)
            return

        time_left = last_opened.get(user_id, 0) + OPEN_COOLDOWN - time.monotonic()
        if time_left > 0:
            await interaction.response.send_message(
                embed=Embed(description=f"You can only request your Wrapped once a minute. Please try again in {round(time_left)} seconds.", color=Color.red()),
                ephemeral=True,
            )
            return

        # Answer first, uploading the videos can take longer than Discord waits for a response
        await interaction.response.defer(ephemeral=True)
        last_opened[user_id] = time.monotonic()
        log.info(f"Delivering WRAPPED {WRAPPED_YEAR} for {server_ids}")
        try:
            await send_wrapped(self.client, interaction.user, server_ids)
        except discord.HTTPException:
            last_opened.pop(user_id, None)
            log.exception("Failed to DM wrapped")
            await interaction.followup.send(embed=DMS_CLOSED, ephemeral=True)
            return

        await interaction.followup.send(embed=WRAPPED_SENT, ephemeral=True)

    @app_commands.command(description="Release Wrapped and DM everyone their videos")
    async def announce(self, interaction: discord.Interaction):
        server_name = interaction.guild.name if interaction.guild else "DM"
        log = get_logger(__name__, server=server_name, user=interaction.user.name)
        log.info(f"COMMAND_INVOKED: /announce")
        if interaction.user.id != MY_USER_ID:
            await interaction.response.send_message(embed = FORBIDDEN_COMMAND, ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        # Opens /wrapped to everyone, then sends everyone their videos
        await run_db(BOT_STATE.update_one, {"_id": RELEASE_ID}, {"$set": {"at": time.time()}}, upsert=True)
        log.info(f"WRAPPED_{WRAPPED_YEAR}_RELEASED")

        # Only people still in a server get that server's video
        recipients = {}
        for server in self.client.guilds:
            for member in server.members:
                if eligibility_check(member.id, server.id):
                    recipients.setdefault(member.id, (member, []))[1].append(server.id)

        # Anyone sent theirs by an earlier (possibly interrupted) run is not sent it again
        already_announced = set(
            await run_db(USERS.distinct, "_id.user_id", {ANNOUNCED_FIELD: True})
        )

        success = 0
        failed_users = []
        for user_id, (member, server_ids) in recipients.items():
            if user_id in already_announced:
                continue

            try:
                await send_wrapped(self.client, member, sorted(server_ids))
            except discord.HTTPException:
                log.exception(f"Failed to DM wrapped to {member.name}")
                failed_users.append(member.name)
            else:
                success += 1
                await run_db(
                    USERS.update_many,
                    {"_id.user_id": user_id},
                    {"$set": {ANNOUNCED_FIELD: True}},
                )

            # Sending DMs back to back is what gets a bot flagged for spam
            await asyncio.sleep(ANNOUNCE_DELAY)

        skipped = len(already_announced & recipients.keys())
        response_text = f"Sent {success} people their Wrapped, {len(failed_users)} failed."
        if skipped:
            response_text += f"\n{skipped} people were skipped, as they already had theirs."
        if failed_users:
            response_text += "\n\nCouldn't DM (they can still run /wrapped):\n" + "\n".join(failed_users)

        await interaction.followup.send(embed = Embed(description=response_text, color = Color.green()), ephemeral=True)


async def setup(client):
    client.add_dynamic_items(ShareWrappedButton)
    await client.add_cog(Wrapped(client))
