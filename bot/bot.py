# bot/bot.py
import os
import discord
from discord.ext import commands
from dotenv import load_dotenv
import aiohttp

from .db import init_db, SessionLocal
from bot.models import Ticket

from .cogs.admin import AdminCog
from .cogs.tickets import TicketsCog
from .cogs.panel import PanelCog

load_dotenv()

TOKEN = os.getenv("DISCORD_BOT_TOKEN")

# PANEL URL FIX – always HTTPS on Heroku
PANEL_URL = os.getenv("PANEL_URL")
if PANEL_URL:
    PANEL_URL = PANEL_URL.rstrip("/")  # Remove trailing slash
else:
    PANEL_URL = "http://localhost:5000"

PANEL_API_KEY = os.getenv("PANEL_API_KEY")

# --------------------------------------------------------------
# DISCORD INTENTS
# --------------------------------------------------------------
intents = discord.Intents.default()
intents.members = True
intents.guilds = True
intents.message_content = True

bot = commands.Bot(
    command_prefix="!",
    intents=intents
)

bot.http_session = None


# --------------------------------------------------------------
# BOT READY EVENT
# --------------------------------------------------------------
@bot.event
async def on_ready():
    print(f"Bot ready: {bot.user} ({bot.user.id})")

    # Init DB tables (Postgres on Heroku)
    try:
        init_db()
        print("Database initialized successfully.")
    except Exception as e:
        print("Database initialization error:", e)

    # Create async HTTP session
    bot.http_session = aiohttp.ClientSession()

    # Load cogs
    await bot.add_cog(AdminCog(bot))
    await bot.add_cog(TicketsCog(bot))
    await bot.add_cog(PanelCog(bot))

    # Sync slash commands
    try:
        synced = await bot.tree.sync()
        print(f"Synced {len(synced)} slash commands.")
    except Exception as e:
        print("Slash command sync error:", e)


# --------------------------------------------------------------
# MESSAGE EVENT — SEND LIVE MESSAGES TO PANEL
# --------------------------------------------------------------
@bot.event
async def on_message(message):
    if message.author.bot:
        return

    channel_id = message.channel.id

    s = SessionLocal()
    ticket = s.query(Ticket).filter(Ticket.channel_id == channel_id).first()
    s.close()

    # Not a ticket channel → ignore
    if not ticket:
        return

    payload = {
        "ticket_number": ticket.ticket_number,
        "author": f"{message.author.display_name} ({message.author.id})",
        "content": message.content,
        "timestamp": message.created_at.isoformat()
    }

    print("Detected ticket message → sending to panel:", payload)

    headers = {"x-api-key": PANEL_API_KEY, "Content-Type": "application/json"}

    try:
        async with bot.http_session.post(
            f"{PANEL_URL}/api/add_message",
            json=payload,
            headers=headers,
            timeout=8
        ) as resp:
            if resp.status != 200:
                print("Panel response error:", resp.status, await resp.text())

    except Exception as e:
        print("Failed to send message to panel:", e)

    await bot.process_commands(message)


# --------------------------------------------------------------
# CLEANUP ON EXIT
# --------------------------------------------------------------
@bot.event
async def on_close():
    if bot.http_session:
        await bot.http_session.close()


# --------------------------------------------------------------
# RUN BOT
# --------------------------------------------------------------
def main():
    if TOKEN is None:
        print("ERROR: DISCORD_BOT_TOKEN missing from environment!")
        return

    print("Connecting bot...")
    bot.run(TOKEN)


if __name__ == "__main__":
    main()
