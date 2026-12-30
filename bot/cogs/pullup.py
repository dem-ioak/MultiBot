import discord
from discord import app_commands, Embed, Color
from discord.ext import commands, tasks
from datetime import datetime
from io import BytesIO
from PIL import Image, ImageDraw, ImageFont

from util.constants import PULLUPS, EST_TIME, MIDNIGHT
from util.helper_functions import run_db
from util.log_manager import get_logger

# Reps for each day of December, 1,000 in all
REPS = [2, 6, 9, 13, 16, 19, 23, 26, 30, 33, 37, 40, 43, 47, 50, 54, 57, 61, 64, 68, 71, 75, 78, 78]
TOTAL = sum(REPS)
ADVENT_MONTH = 12

DONE_ID = "pullup:done"
PUSHUPS_ID = "pullup:pushups"

GRID_COLUMNS = 6
CELL, GAP, MARGIN = 120, 10, 20
BACKGROUND = (30, 31, 34)
COLORS = {
    "done": (35, 165, 90),
    # Pull-ups made up on a later day, set by hand in the record's "late" list
    "late": (112, 118, 52),
    "pushups": (230, 180, 20),
    "missed": (218, 55, 60),
    "upcoming": (0, 0, 0),
    "today": (0, 0, 0),
}
BORDER = (70, 72, 78)
TODAY_OUTLINE = (254, 231, 92)


def font(size):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def advent_today(now=None):
    """Today's day of the advent (1-24), 0 before it starts, or 25 once it's over, in Eastern time"""
    now = now or datetime.now(EST_TIME)
    if now.month != ADVENT_MONTH:
        return 0
    return min(now.day, len(REPS) + 1)


def day_states(done, today, pushups=(), late=()):
    states = []
    for day in range(1, len(REPS) + 1):
        if day in done and day in late:
            states.append("late")
        elif day in done:
            states.append("done")
        elif day in pushups:
            states.append("pushups")
        elif day < today:
            states.append("missed")
        elif day == today:
            states.append("today")
        else:
            states.append("upcoming")
    return states


def draw_calendar(done, today, pushups=(), late=()):
    rows = -(-len(REPS) // GRID_COLUMNS)
    step = CELL + GAP
    width = MARGIN * 2 + GRID_COLUMNS * step - GAP
    height = MARGIN * 2 + rows * step - GAP
    image = Image.new("RGB", (width, height), BACKGROUND)
    draw = ImageDraw.Draw(image)
    day_font, reps_font, small_font = font(46), font(20), font(17)
    for index, state in enumerate(day_states(done, today, pushups, late)):
        x = MARGIN + (index % GRID_COLUMNS) * step
        y = MARGIN + (index // GRID_COLUMNS) * step
        is_today = state == "today"
        draw.rounded_rectangle(
            (x, y, x + CELL - 1, y + CELL - 1), radius=14, fill=COLORS[state],
            outline=TODAY_OUTLINE if is_today else BORDER, width=4 if is_today else 2,
        )
        draw.text((x + CELL / 2, y + CELL / 2 - 12), str(index + 1) + ("*" if state == "late" else ""), fill=(255, 255, 255), font=day_font, anchor="mm")
        reps_text = f"{REPS[index]} push-ups" if state == "pushups" else f"{REPS[index]} reps"
        draw.text((x + CELL / 2, y + CELL - 24), reps_text, fill=(235, 235, 235),
                  font=small_font if state == "pushups" else reps_font, anchor="mm")
    out = BytesIO()
    image.save(out, format="PNG")
    out.seek(0)
    return out


def streak(done, today):
    """Days in a row up to today (today only counts once it's done)"""
    day = today if today in done else today - 1
    count = 0
    while day >= 1 and day in done:
        count += 1
        day -= 1
    return count


async def build(record, guild):
    """Embed, image and button for someone's calendar as of right now"""
    done = set(record.get("done", []))
    pushups = set(record.get("pushups", [])) - done
    late = set(record.get("late", [])) & done
    active = done | pushups
    today = advent_today()
    member = guild.get_member(record["_id"]["user_id"]) if guild else None
    name = member.display_name if member else "Someone"
    reps_done = sum(REPS[day - 1] for day in done)
    missed = sum(1 for state in day_states(done, today, pushups) if state == "missed")

    embed = Embed(title=f"🎄 {name}'s Pull-Up Advent", color=Color.green())
    lines = [
        f"**{reps_done:,}** / {TOTAL:,} pull-ups",
        f"**{len(active)}** / {len(REPS)} days done"
        + (f" ({len(pushups)} with push-ups)" if pushups else "")
        + (f" ({len(late)} made up late*)" if late else "")
        + (f" · {missed} missed" if missed else ""),
        f"🔥 Streak: **{streak(active, min(today, len(REPS)))}**",
    ]
    if 1 <= today <= len(REPS):
        mark = "✅" if today in done else "🟨 push-ups" if today in pushups else "⏳"
        lines.append(f"Today, day {today}: **{REPS[today - 1]} reps** {mark}")
    elif today == 0:
        lines.append("Starts December 1.")
    else:
        lines.append("The advent is over." + ("" if missed else " Every day done 🎉"))
    embed.description = "\n".join(lines)
    embed.set_image(url="attachment://pullups.png")
    embed.set_footer(text="Green: pull-ups · " + ("Olive*: made up late · " if late else "") + "Yellow: push-ups instead · Red: missed · Black: upcoming · Days turn over at midnight Eastern")
    if member:
        embed.set_thumbnail(url=member.display_avatar.url)

    image = await run_db(draw_calendar, done, today, pushups, late)
    status = "pullups" if today in done else "pushups" if today in pushups else None
    return embed, discord.File(image, filename="pullups.png"), PullupView(today, status)


class PullupView(discord.ui.View):
    def __init__(self, today=1, status=None):
        super().__init__(timeout=None)
        pullups = discord.ui.Button(custom_id=DONE_ID, style=discord.ButtonStyle.success, row=0)
        pushups = discord.ui.Button(custom_id=PUSHUPS_ID, style=discord.ButtonStyle.secondary, emoji="🟨", row=0)
        if not 1 <= today <= len(REPS):
            pullups.label, pullups.disabled, pullups.style = "Not running right now", True, discord.ButtonStyle.secondary
            pushups = None
        elif status == "pullups":
            pullups.label, pullups.disabled = f"Day {today} done ✅", True
            pushups = None
        elif status == "pushups":
            # Still lets them upgrade the day to pull-ups
            pullups.label = f"I did today's {REPS[today - 1]} pull-ups"
            pushups.label, pushups.disabled = f"Day {today}: push-ups done", True
        else:
            pullups.label = f"I did today's {REPS[today - 1]} pull-ups"
            pushups.label = f"I did {REPS[today - 1]} push-ups instead"
        pullups.callback = self.did_pullups
        self.add_item(pullups)
        if pushups:
            pushups.callback = self.did_pushups
            self.add_item(pushups)

    async def did_pullups(self, interaction: discord.Interaction):
        await self.check_off(interaction, "done", "pushups")

    async def did_pushups(self, interaction: discord.Interaction):
        await self.check_off(interaction, "pushups", "done")

    async def check_off(self, interaction, field, other):
        log = get_logger(__name__, server=interaction.guild.name, user=interaction.user.name)
        record = await run_db(PULLUPS.find_one, {"message_id": interaction.message.id})
        if record is None:
            await interaction.response.send_message("This calendar isn't being tracked anymore.", ephemeral=True)
            return
        if record["_id"]["user_id"] != interaction.user.id:
            await interaction.response.send_message("This isn't your calendar. Use `/pullup` to get your own.", ephemeral=True)
            return
        today = advent_today()
        if not 1 <= today <= len(REPS):
            await interaction.response.send_message("The advent isn't running right now.", ephemeral=True)
            return
        if today in record.get("done", []):
            # Pull-ups already logged; a stray push-up click shouldn't downgrade the day
            field, other = "done", "pushups"
        await run_db(PULLUPS.update_one, {"_id": record["_id"]}, {"$addToSet": {field: today}, "$pull": {other: today}})
        record.setdefault(field, [])
        if today not in record[field]:
            record[field].append(today)
        record[other] = [day for day in record.get(other, []) if day != today]
        log.info(f"PULLUP_{'DONE' if field == 'done' else 'PUSHUPS'}: day {today}")
        embed, file, view = await build(record, interaction.guild)
        await interaction.response.edit_message(embed=embed, attachments=[file], view=view)


class Pullup(commands.Cog):
    def __init__(self, client):
        self.client = client
        # Calendars posted before a restart keep working
        client.add_view(PullupView())
        self.new_day.start()

    def cog_unload(self):
        self.new_day.cancel()

    @app_commands.command(description="Post a pull-up advent calendar you can check off each day")
    @app_commands.guild_only()
    async def pullup(self, interaction: discord.Interaction):
        user = interaction.user
        log = get_logger(__name__, server=interaction.guild.name, user=user.name)
        log.info("COMMAND_INVOKED: /pullup")
        record_id = {"guild_id": interaction.guild.id, "user_id": user.id, "year": datetime.now(EST_TIME).year}
        record = await run_db(PULLUPS.find_one, {"_id": record_id}) or {"_id": record_id, "done": []}

        embed, file, view = await build(record, interaction.guild)
        await interaction.response.send_message(embed=embed, file=file, view=view)
        message = await interaction.original_response()
        await run_db(
            PULLUPS.update_one, {"_id": record_id},
            {"$set": {"channel_id": message.channel.id, "message_id": message.id}, "$setOnInsert": {"done": []}},
            upsert=True,
        )
        # Only the newest calendar is kept, so there's one place to check it off
        old_channel, old_message = record.get("channel_id"), record.get("message_id")
        if old_message and old_message != message.id:
            try:
                channel = self.client.get_channel(old_channel) or await self.client.fetch_channel(old_channel)
                await channel.get_partial_message(old_message).delete()
            except discord.HTTPException:
                pass

    async def refresh_all(self):
        """Redraw every calendar for the new day, so missed days turn red even without a click"""
        log = get_logger(__name__)
        year = datetime.now(EST_TIME).year
        records = await run_db(lambda: list(PULLUPS.find({"_id.year": year, "message_id": {"$exists": True}})))
        for record in records:
            try:
                channel = self.client.get_channel(record["channel_id"]) or await self.client.fetch_channel(record["channel_id"])
                embed, file, view = await build(record, channel.guild)
                await channel.get_partial_message(record["message_id"]).edit(embed=embed, attachments=[file], view=view)
            except discord.NotFound:
                # Deleted by hand; /pullup posts a new one, and the days done are kept
                await run_db(PULLUPS.update_one, {"_id": record["_id"]}, {"$unset": {"message_id": "", "channel_id": ""}})
            except discord.HTTPException:
                log.exception(f"PULLUP_REFRESH_FAILED: {record['_id']}")

    @tasks.loop(time=MIDNIGHT)
    async def new_day(self):
        await self.refresh_all()

    @new_day.before_loop
    async def before_new_day(self):
        await self.client.wait_until_ready()
        # Catches up on any midnight the bot was offline for
        await self.refresh_all()


async def setup(client):
    await client.add_cog(Pullup(client))
