# bot/cogs/tickets.py
"""
Full expanded Tickets Cog
This is a large, fully-featured tickets cog intended to replace your previous file.
It includes detailed comments, robust error handling, and all features you requested:
- Ticket panel select menu and creation flow
- Category mapping and Discord category (folder) creation
- Per-user open ticket limit (3)
- Permission overwrites for opener and staff roles
- TicketActionView with Claim, Close (confirm + countdown), Transcript
- /rename_ticket, /set_priority, /addmember app commands
- Priority system with emoji prefixes applied only when admin sets priority
- When priority is set: remove category prefix (purchase/help-support) and any numeric suffix,
  leaving only emoji + '-' + opener username (sanitized)
- DB-safe writes, attempts to set optional columns when present (channel_name, priority, file_path)
- Web panel compatibility hooks via DB fields
- Extensive comments and readable structure for maintainability
- Uses SessionLocal and models: Category, Ticket, Transcript from your project
- Requires python-dotenv to load .env optionally for configuration like TRANSCRIPT_STORAGE_PATH
"""

import os
import re
import logging
import asyncio
from datetime import datetime
from typing import Optional, Tuple

import discord
from discord import ui, app_commands
from discord.ext import commands

from dotenv import load_dotenv
load_dotenv()

# Project imports - adjust relative path as in your project
from ..db import SessionLocal
from ..models import Category, Ticket, Transcript
from ..cogs.utils import get_categories, parse_role_ids

log = logging.getLogger(__name__)

# -----------------------------
# Configuration / Constants
# -----------------------------
DISCORD_CATEGORY_NAME_PURCHASE = "Purchase"
DISCORD_CATEGORY_NAME_SUPPORT = "Help & Support"
DB_PREFIX_PURCHASE = "purchase"
DB_PREFIX_SUPPORT = "help-support"

# Priority emojis used when admin sets priority
PRIORITY_EMOJI = {
    "high": "🔥",
    "medium": "⚠️",
    "low": "⏳",
}

# Regex to detect our leading priority prefix
LEADING_PRIORITY_RE = re.compile(
    rf"^({re.escape(PRIORITY_EMOJI['high'])}|{re.escape(PRIORITY_EMOJI['medium'])}|{re.escape(PRIORITY_EMOJI['low'])})-"
)

# Sanitization regex for channel tokens (allow only lowercase letters, digits, hyphen and underscore)
_SANITIZE_RE = re.compile(r"[^a-z0-9\-_]")

# Limits
MAX_CHANNEL_TOKEN_LEN = 60
MAX_CHANNEL_NAME_LEN = 100

# Transcript storage path
TRANSCRIPT_STORAGE_PATH = os.getenv("TRANSCRIPT_STORAGE_PATH", "./transcripts")

# -----------------------------
# Helper functions
# -----------------------------
def sanitize_channel_token(token: str, max_len: int = MAX_CHANNEL_TOKEN_LEN) -> str:
    """
    Convert a token (username or custom name) into a safe token for channel names.
    Lowercase, replace spaces with hyphens, remove unwanted characters.
    """
    if token is None:
        token = ""
    token = str(token).strip().lower()
    token = token.replace(" ", "-")
    token = _SANITIZE_RE.sub("", token)
    return token[:max_len]

def strip_priority_prefix(name: str) -> Tuple[Optional[str], str]:
    """
    If name starts with our priority emoji and a hyphen, return (emoji, rest_of_name).
    Otherwise return (None, original_name).
    """
    if not name:
        return None, name
    m = LEADING_PRIORITY_RE.match(name)
    if m:
        emoji = m.group(1)
        rest = name[m.end():]
        return emoji, rest
    return None, name

def apply_priority_prefix(name_without_prefix: str, emoji: str) -> str:
    """
    Produce final channel name with emoji prefix + sanitized username token.
    """
    rest = sanitize_channel_token(name_without_prefix, max_len=MAX_CHANNEL_TOKEN_LEN).lstrip("-")
    if not rest:
        rest = "user"
    result = f"{emoji}-{rest}"
    return result[:MAX_CHANNEL_NAME_LEN]

def pretty_priority_label(level: str) -> str:
    """
    Return a human readable label with emoji for embed fields.
    """
    level = (level or "").lower()
    if level not in ("high", "medium", "low"):
        level = "medium"
    emoji = PRIORITY_EMOJI[level]
    return f"{emoji} {level.capitalize()}"

async def find_and_update_first_bot_embed(channel: discord.TextChannel, *, title: Optional[str] = None, priority_label: Optional[str] = None):
    """
    Find first bot authored message with an embed in the channel, update title and/or priority field.
    Keeps other fields intact. Graceful if editing fails.
    """
    try:
        async for msg in channel.history(limit=200, oldest_first=True):
            if msg.author == channel.guild.me and msg.embeds:
                old = msg.embeds[0]
                new = discord.Embed.from_dict(old.to_dict())
                if title is not None:
                    new.title = title
                # remove existing priority fields
                other_fields = [f for f in new.fields if f.name.lower() != "priority"]
                new.clear_fields()
                if priority_label is not None:
                    new.add_field(name="Priority", value=priority_label, inline=True)
                for f in other_fields:
                    new.add_field(name=f.name, value=f.value, inline=f.inline)
                try:
                    await msg.edit(embed=new)
                except Exception:
                    log.exception("Failed to edit embed when updating ticket embed")
                return
    except Exception:
        log.exception("Failed to search for bot embed to update")
    return

# -----------------------------
# UI Components
# -----------------------------
class TicketSelect(ui.Select):
    """
    Select menu populated from DB categories. Values are Category.id strings.
    If DB categories are empty, provide two fallback options.
    """
    def __init__(self, categories):
        options = []
        if categories:
            for c in categories:
                label = c.name or "Category"
                desc = (c.description or "")[:100]
                options.append(discord.SelectOption(label=label, description=desc, value=str(c.id)))
        else:
            options = [
                discord.SelectOption(label="Shop / Purchase Ticket", description="I plan to purchase but need a payment method not available on the website.", value="purchase_fallback"),
                discord.SelectOption(label="Help / Support Ticket", description="I have questions regarding a product or need help.", value="support_fallback"),
            ]
        super().__init__(placeholder="Select a category...", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        val = self.values[0] if self.values else "unknown"
        await interaction.response.send_message(f"Selected **{val}**. Now press **Open Ticket** to create a ticket.", ephemeral=True)

class TicketPanelView(ui.View):
    """
    View displayed when posting the ticket panel. Contains the TicketSelect and an Open Ticket button.
    """
    def __init__(self, bot):
        super().__init__(timeout=None)
        self.bot = bot
        categories = get_categories()
        self.select = TicketSelect(categories if categories else [])
        self.add_item(self.select)

    @ui.button(label="Open Ticket", style=discord.ButtonStyle.primary, custom_id="open_ticket_button")
    async def open_ticket_button(self, interaction: discord.Interaction, button: ui.Button):
        # prefer the value from the view's select
        selected = None
        try:
            selected = self.select.values[0]
        except Exception:
            selected = None
        # fallback examine components
        if not selected:
            for comp in interaction.message.components:
                for c in comp.to_dict().get("components", []):
                    if c.get("type") == 3 and c.get("values"):
                        selected = c["values"][0]
                        break
                if selected:
                    break

        category_id = None
        category_key = None
        if selected:
            if selected == "purchase_fallback":
                category_key = "purchase"
            elif selected == "support_fallback":
                category_key = "support"
            else:
                try:
                    category_id = int(selected)
                except Exception:
                    if "purchase" in selected.lower():
                        category_key = "purchase"
                    else:
                        category_key = "support"

        tickets_cog = self.bot.get_cog("TicketsCog")
        if tickets_cog and hasattr(tickets_cog, "_create_ticket_channel_using_category_id"):
            if category_id:
                await tickets_cog._create_ticket_channel_using_category_id(interaction, category_id)
            else:
                await tickets_cog.create_ticket_from_panel(interaction, category_key or "support")
        else:
            await interaction.response.send_message("Ticket system is temporarily unavailable.", ephemeral=True)

class TicketActionView(ui.View):
    """
    View present inside each ticket channel with the action buttons.
    """
    def __init__(self, ticket_db_id: int):
        super().__init__(timeout=None)
        self.ticket_db_id = ticket_db_id

    @ui.button(label="Claim Ticket", style=discord.ButtonStyle.secondary, custom_id="claim_ticket")
    async def claim_ticket(self, interaction: discord.Interaction, button: ui.Button):
        session = SessionLocal()
        try:
            ticket = session.query(Ticket).get(self.ticket_db_id)
            if not ticket:
                await interaction.response.send_message("Ticket record not found.", ephemeral=True)
                return
            ticket.claimed_by_id = interaction.user.id
            session.add(ticket)
            session.commit()
        except Exception:
            session.rollback()
            log.exception("Failed to claim ticket")
            await interaction.response.send_message("Failed to claim ticket (internal error).", ephemeral=True)
            return
        finally:
            session.close()
        await interaction.response.send_message(f"{interaction.user.mention} claimed this ticket.", ephemeral=False)

    @ui.button(label="Close Ticket", style=discord.ButtonStyle.danger, custom_id="close_ticket")
    async def close_ticket(self, interaction: discord.Interaction, button: ui.Button):
        # only admins can close
        if not interaction.user.guild_permissions.administrator:
            await interaction.response.send_message("Only admins can close tickets.", ephemeral=True)
            return
        view = ConfirmCloseView(self.ticket_db_id)
        await interaction.response.send_message("⚠️ Are you sure you want to close this ticket?", view=view, ephemeral=True)

    @ui.button(label="Transcript", style=discord.ButtonStyle.primary, custom_id="get_transcript")
    async def get_transcript(self, interaction: discord.Interaction, button: ui.Button):
        session = SessionLocal()
        try:
            tr = session.query(Transcript).filter_by(ticket_id=self.ticket_db_id).order_by(Transcript.created_at.desc()).first()
            if not tr:
                await interaction.response.send_message("No transcript yet.", ephemeral=True)
                return
            if getattr(tr, "file_path", None) and os.path.exists(tr.file_path):
                await interaction.response.send_message(file=discord.File(tr.file_path), ephemeral=True)
            else:
                await interaction.response.send_message(f"```\n{(tr.transcript_text or '')[:1900]}\n```", ephemeral=True)
        finally:
            session.close()

class ConfirmCloseView(ui.View):
    """
    Confirmation view: when confirmed, save transcript, DM opener, show countdown, delete channel.
    """
    def __init__(self, ticket_db_id: int):
        super().__init__(timeout=30)
        self.ticket_db_id = ticket_db_id

    @ui.button(label="Yes, close ticket", style=discord.ButtonStyle.danger, custom_id="confirm_close")
    async def confirm_close(self, interaction: discord.Interaction, button: ui.Button):
        # acknowledge quickly
        await interaction.response.send_message("Preparing transcript and closing ticket...", ephemeral=True)
        channel = interaction.channel
        session = SessionLocal()
        ticket = None
        try:
            ticket = session.query(Ticket).get(self.ticket_db_id)
            if not ticket:
                await interaction.followup.send("Ticket not found in database; aborting.", ephemeral=True)
                return

            # collect messages
            messages = []
            async for m in channel.history(limit=None, oldest_first=True):
                ts = m.created_at.isoformat()
                author = f"{m.author} ({m.author.id})"
                content = m.content or ""
                attachments = " ".join(a.url for a in m.attachments) if m.attachments else ""
                messages.append(f"[{ts}] {author}: {content} {attachments}")

            transcript_text = "\n".join(messages)

            # create Transcript DB entry
            tr = Transcript(ticket_id=ticket.id, transcript_text=transcript_text, closed_by_id=interaction.user.id)
            session.add(tr)
            # update ticket status
            ticket.status = "closed"
            ticket.closed_at = datetime.utcnow()
            session.add(ticket)
            session.commit()

            # save transcript to disk
            os.makedirs(TRANSCRIPT_STORAGE_PATH, exist_ok=True)
            filename = f"ticket_{ticket.ticket_number or ticket.id}.txt"
            path = os.path.join(TRANSCRIPT_STORAGE_PATH, filename)
            with open(path, "w", encoding="utf-8") as f:
                f.write(transcript_text)

            # attempt to set file_path attribute
            try:
                tr.file_path = path
                session.add(tr)
                session.commit()
            except Exception:
                session.rollback()

            # DM the opener
            try:
                opener_member = channel.guild.get_member(ticket.opener_id)
                if opener_member:
                    try:
                        dm = await opener_member.create_dm()
                        await dm.send("Your ticket has been closed. Here is the transcript:", file=discord.File(path))
                    except Exception:
                        # DMs may be closed; ignore
                        pass
            except Exception:
                log.exception("Error DMing opener")

        except Exception:
            session.rollback()
            log.exception("Unexpected error when closing ticket and saving transcript")
            await interaction.followup.send("Failed to close ticket due to internal error.", ephemeral=True)
            return
        finally:
            session.close()

        # countdown visible in channel, then delete
        try:
            countdown_msg = await channel.send("Ticket will close in **5 seconds**...")
            for i in range(4, 0, -1):
                await asyncio.sleep(1)
                try:
                    await countdown_msg.edit(content=f"Ticket will close in **{i} seconds**...")
                except Exception:
                    pass
            await asyncio.sleep(1)
        except Exception:
            pass

        try:
            await channel.delete(reason=f"Ticket closed by {interaction.user} via confirmation")
        except Exception:
            try:
                await interaction.followup.send("Ticket was marked closed, but I couldn't delete the channel (missing permissions).", ephemeral=True)
            except Exception:
                pass

    @ui.button(label="Cancel", style=discord.ButtonStyle.secondary, custom_id="cancel_close")
    async def cancel_close(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.send_message("Ticket close cancelled.", ephemeral=True)
        self.stop()

# -----------------------------
# TicketsCog - main cog implementation
# -----------------------------
class TicketsCog(commands.Cog, name="TicketsCog"):
    def __init__(self, bot):
        self.bot = bot

    # Panel helper
    async def create_ticket_from_panel(self, interaction: discord.Interaction, category_key: str):
        """
        category_key: 'purchase' or 'support'
        Ensure DB category exists and call internal create function.
        """
        session = SessionLocal()
        try:
            key = (category_key or "").lower()
            if key == "purchase":
                db_cat = session.query(Category).filter(Category.channel_prefix == DB_PREFIX_PURCHASE).first()
                if not db_cat:
                    db_cat = Category(name="Shop / Purchase Ticket", description="Purchase related issues", channel_prefix=DB_PREFIX_PURCHASE)
                    session.add(db_cat)
                    session.commit()
            else:
                db_cat = session.query(Category).filter(Category.channel_prefix == DB_PREFIX_SUPPORT).first()
                if not db_cat:
                    db_cat = Category(name="Help / Support Ticket", description="General support", channel_prefix=DB_PREFIX_SUPPORT)
                    session.add(db_cat)
                    session.commit()
            chosen_id = db_cat.id
        finally:
            session.close()

        await self._create_ticket_channel_using_category_id(interaction, chosen_id)

    async def _create_ticket_channel_using_category_id(self, interaction: discord.Interaction, category_id: int):
        """
        Centralized ticket creation logic used by multiple entry points.
        Creates the channel, sets permissions, saves DB record, sends welcome embed + action view.
        """
        guild = interaction.guild
        user = interaction.user
        if guild is None:
            await interaction.response.send_message("This command must be used in a server.", ephemeral=True)
            return
        session = SessionLocal()
        try:
            # enforce max open tickets per user
            open_count = session.query(Ticket).filter_by(opener_id=user.id, status="open").count()
            if open_count >= 3:
                await interaction.response.send_message("❌ You already have 3 open tickets. Close one before opening another.", ephemeral=True)
                return

            db_cat = session.query(Category).filter_by(id=category_id).first() if category_id else None
            prefix = db_cat.channel_prefix if db_cat else "ticket"

            # folder determination
            if prefix == DB_PREFIX_PURCHASE:
                folder_name = DISCORD_CATEGORY_NAME_PURCHASE
            elif prefix == DB_PREFIX_SUPPORT:
                folder_name = DISCORD_CATEGORY_NAME_SUPPORT
            else:
                folder_name = db_cat.name if db_cat and db_cat.name else "Support"

            # find or create the discord category (folder)
            discord_cat = discord.utils.get(guild.categories, name=folder_name)
            if discord_cat is None:
                try:
                    discord_cat = await guild.create_category(folder_name, reason="Ticket system: creating category folder")
                except Exception:
                    # fallback to default category None
                    discord_cat = None

            # base channel name: keep category prefix by default
            safe_username = sanitize_channel_token(user.name, max_len=20)
            base_channel = f"{prefix}-{safe_username}"
            channel_name = sanitize_channel_token(base_channel, max_len=MAX_CHANNEL_NAME_LEN)

            # permission overwrites
            overwrites = {
                guild.default_role: discord.PermissionOverwrite(view_channel=False),
                user: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True),
            }

            # add staff roles from DB category if configured
            if db_cat and getattr(db_cat, "staff_role_ids", None):
                for rid in parse_role_ids(db_cat.staff_role_ids):
                    role = guild.get_role(rid)
                    if role:
                        overwrites[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)

            # create the channel
            try:
                channel = await guild.create_text_channel(channel_name, overwrites=overwrites, category=discord_cat, reason="Ticket created by panel")
            except Exception as e:
                log.exception("Failed to create ticket channel")
                await interaction.response.send_message(f"Failed to create ticket channel: {e}", ephemeral=True)
                return

            # persist ticket record
            def db_insert():
                t = Ticket(ticket_number=int(datetime.utcnow().timestamp()), channel_id=channel.id, opener_id=user.id, category_id=db_cat.id if db_cat else None, status="open")
                try:
                    setattr(t, "channel_name", channel.name)
                except Exception:
                    pass
                try:
                    setattr(t, "priority", None)
                except Exception:
                    pass
                session.add(t)
                session.commit()
                return t.id

            loop = asyncio.get_running_loop()
            ticket_db_id = await loop.run_in_executor(None, db_insert)

            # welcome embed
            embed = discord.Embed(title="Ticket Created", description=f"Hello {user.mention}, a staff member will join shortly.", color=0x9b59b6)
            embed.add_field(name="Category", value=(db_cat.name if db_cat else folder_name), inline=False)
            embed.set_footer(text="Use the buttons below to manage this ticket.")

            # send @everyone mention then embed + view
            try:
                await channel.send(content="@everyone", embed=embed, view=TicketActionView(ticket_db_id), allowed_mentions=discord.AllowedMentions(everyone=True))
            except Exception:
                # if mention fails, send embed without mention
                await channel.send(embed=embed, view=TicketActionView(ticket_db_id))

            # notify user (ephemeral)
            await interaction.response.send_message(f"Your ticket has been created: {channel.mention}", ephemeral=True)

        except Exception:
            log.exception("Error creating ticket channel")
            await interaction.response.send_message("Failed to create ticket due to an internal error.", ephemeral=True)
        finally:
            session.close()

    # -------------------------
    # Slash command: rename_ticket
    # -------------------------
    @app_commands.command(name="rename_ticket", description="Rename this ticket channel (admins only).")
    @app_commands.describe(new_name="New channel name (alphanumeric, - and _ allowed)")
    async def rename_ticket(self, interaction: discord.Interaction, new_name: str):
        if not interaction.guild or not isinstance(interaction.channel, discord.TextChannel):
            return await interaction.response.send_message("This command must be used inside a server text channel.", ephemeral=True)
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("Only admins can rename tickets.", ephemeral=True)

        safe_token = sanitize_channel_token(new_name, max_len=80)
        if not safe_token:
            return await interaction.response.send_message("Invalid channel name. Use letters, numbers, hyphen and underscore only.", ephemeral=True)

        channel = interaction.channel
        session = SessionLocal()
        try:
            ticket = session.query(Ticket).filter_by(channel_id=channel.id).first()
            if not ticket:
                return await interaction.response.send_message("This channel is not a ticket.", ephemeral=True)

            existing_emoji, rest = strip_priority_prefix(channel.name)
            if existing_emoji:
                new_full = apply_priority_prefix(safe_token, existing_emoji)
            else:
                # preserve prefix if present (purchase- or help-support-)
                parts = channel.name.split("-", 1)
                if len(parts) == 2 and parts[0] in (DB_PREFIX_PURCHASE, DB_PREFIX_SUPPORT, "ticket"):
                    prefix = parts[0]
                    new_full = f"{prefix}-{safe_token}"
                else:
                    new_full = safe_token

            try:
                await channel.edit(name=new_full)
            except Exception as e:
                log.exception("Failed to edit channel name in Discord")
                return await interaction.response.send_message(f"Failed to rename channel: {e}", ephemeral=True)

            # persist to DB if supported
            try:
                ticket.channel_name = new_full
                session.add(ticket)
                session.commit()
            except Exception:
                session.rollback()

            # update embed
            try:
                await find_and_update_first_bot_embed(channel, title=f"Ticket: {new_full}")
            except Exception:
                pass

            await interaction.response.send_message(f"Channel renamed to `{new_full}`.", ephemeral=True)
        finally:
            session.close()

    # -------------------------
    # Slash command: set_priority
    # -------------------------
    @app_commands.command(name="set_priority", description="Set ticket priority (high/medium/low). Admin only.")
    @app_commands.describe(level="Priority level: high / medium / low")
    async def set_priority(self, interaction: discord.Interaction, level: str):
        if not interaction.guild or not isinstance(interaction.channel, discord.TextChannel):
            return await interaction.response.send_message("Use this command inside a ticket channel.", ephemeral=True)
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("Only admins can set priority.", ephemeral=True)

        level = (level or "").lower()
        if level not in ("high", "medium", "low"):
            return await interaction.response.send_message("Invalid priority. Choose high, medium or low.", ephemeral=True)

        emoji = PRIORITY_EMOJI.get(level)
        pretty = pretty_priority_label(level)

        session = SessionLocal()
        try:
            ticket = session.query(Ticket).filter_by(channel_id=interaction.channel.id).first()
            if not ticket:
                return await interaction.response.send_message("This channel is not a ticket.", ephemeral=True)
            # persist safe
            try:
                ticket.priority = level
                session.add(ticket)
                session.commit()
            except Exception:
                session.rollback()
        finally:
            session.close()

        # update embed priority field
        try:
            await find_and_update_first_bot_embed(interaction.channel, priority_label=pretty)
        except Exception:
            pass

        # rename: remove category prefix and numeric suffix, keep username (opener) and apply emoji-prefix
        try:
            current_name = interaction.channel.name
            # strip leading priority if present
            _, name_no_pref = strip_priority_prefix(current_name)
            # remove common prefixes like purchase- or help-support-
            # We will split and look for a username-like segment (non-numeric)
            parts = name_no_pref.split("-")
            username_candidate = None
            # iterate from end to find a non-numeric segment likely the username
            for seg in reversed(parts):
                if seg and not seg.isdigit():
                    username_candidate = seg
                    break
            if not username_candidate:
                # fallback to DB opener name
                session = SessionLocal()
                try:
                    t = session.query(Ticket).filter_by(channel_id=interaction.channel.id).first()
                    if t:
                        opener = interaction.guild.get_member(t.opener_id)
                        if opener:
                            username_candidate = sanitize_channel_token(opener.name, max_len=20)
                finally:
                    session.close()
            if not username_candidate:
                username_candidate = "user"
            username_candidate = sanitize_channel_token(username_candidate, max_len=20)
            new_channel_name = apply_priority_prefix(username_candidate, emoji)

            try:
                await interaction.channel.edit(name=new_channel_name)
            except Exception:
                return await interaction.response.send_message("Priority set but failed to rename channel (missing Manage Channels permission).", ephemeral=True)

            # persist new name in DB if column supported
            session = SessionLocal()
            try:
                t = session.query(Ticket).filter_by(channel_id=interaction.channel.id).first()
                if t:
                    try:
                        t.channel_name = new_channel_name
                        session.add(t)
                        session.commit()
                    except Exception:
                        session.rollback()
            finally:
                session.close()

        except Exception:
            log.exception("Failed during priority rename")

        await interaction.response.send_message(f"Priority set to **{pretty}**.", ephemeral=False)

    # -------------------------
    # Slash command: addmember
    # -------------------------
    @app_commands.command(name="addmember", description="Add a member to this ticket channel (admin or ticket opener)")
    @app_commands.describe(member="Member to add to the ticket channel")
    async def addmember(self, interaction: discord.Interaction, member: discord.Member):
        if not interaction.guild or not isinstance(interaction.channel, discord.TextChannel):
            return await interaction.response.send_message("This command must be used in a server text channel.", ephemeral=True)

        session = SessionLocal()
        try:
            ticket = session.query(Ticket).filter_by(channel_id=interaction.channel.id).first()
            if not ticket:
                return await interaction.response.send_message("This channel is not a ticket.", ephemeral=True)

            if not (interaction.user.guild_permissions.administrator or interaction.user.id == ticket.opener_id):
                return await interaction.response.send_message("Only an admin or the ticket opener can add members.", ephemeral=True)

            try:
                await interaction.channel.set_permissions(member, view_channel=True, send_messages=True, read_message_history=True)
            except Exception as e:
                return await interaction.response.send_message(f"Failed to add member: {e}", ephemeral=True)

            await interaction.response.send_message(f"{member.mention} has been added to this ticket.", ephemeral=False)
        finally:
            session.close()

# Cog setup
async def setup(bot):
    await bot.add_cog(TicketsCog(bot))

# End of file
