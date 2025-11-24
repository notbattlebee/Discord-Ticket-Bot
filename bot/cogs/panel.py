# bot/cogs/panel.py
import os
import json
import discord
from discord import ui
from discord.ext import commands
from discord import app_commands
from ..db import SessionLocal
from ..models import Category
from dotenv import load_dotenv

load_dotenv()

# Fallback image
DEFAULT_PANEL_IMAGE = os.getenv(
    "PANEL_IMAGE_URL",
    "sandbox:/mnt/data/22fafb38-1342-4b31-8bbe-32f7de7349d0.png"
)

PURCHASE_LABEL = "Shop / Purchase Ticket"
PURCHASE_DESC = "I plan to purchase but need a payment method not available on the website."

SUPPORT_LABEL = "Help / Support Ticket"
SUPPORT_DESC = "I have some questions regarding a product / I need help."


# ---------------------------------------------------------
# FIXED EMOJI PARSER (supports unicode + custom)
# ---------------------------------------------------------
def parse_emoji(token: str):
    if not token:
        return None

    token = token.strip()

    # custom emoji <:name:id>
    if token.startswith("<") and token.endswith(">"):
        try:
            return discord.PartialEmoji.from_str(token)
        except:
            return None

    # unicode emoji
    return discord.PartialEmoji(name=token)


# ---------------------------------------------------------
# SELECT MENU (opens ticket instantly)
# ---------------------------------------------------------
class PanelSelect(ui.Select):
    def __init__(self, purchase_emoji=None, support_emoji=None):
        options = [
            discord.SelectOption(
                label=PURCHASE_LABEL,
                description=PURCHASE_DESC,
                emoji=purchase_emoji,
                value="purchase"
            ),
            discord.SelectOption(
                label=SUPPORT_LABEL,
                description=SUPPORT_DESC,
                emoji=support_emoji,
                value="support"
            ),
        ]

        super().__init__(
            placeholder="Select a category...",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="ticket_category_select"
        )

    async def callback(self, interaction: discord.Interaction):
        selected = self.values[0] if self.values else "support"

        tickets_cog = interaction.client.get_cog("TicketsCog")

        if tickets_cog and hasattr(tickets_cog, "create_ticket_from_panel"):
            return await tickets_cog.create_ticket_from_panel(interaction, selected)

        return await interaction.response.send_message(
            "Ticket system unavailable.",
            ephemeral=True
        )


# ---------------------------------------------------------
# VIEW (ONLY DROPDOWN)
# ---------------------------------------------------------
class PanelView(ui.View):
    def __init__(self, bot, emojis):
        super().__init__(timeout=None)
        purchase_emoji, support_emoji = emojis if emojis else (None, None)
        self.add_item(PanelSelect(purchase_emoji, support_emoji))


# ---------------------------------------------------------
# PANEL COG
# ---------------------------------------------------------
class PanelCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def cog_check(self, ctx):
        return ctx.author.guild_permissions.administrator

    @app_commands.command(
        name="post_panel",
        description="Post a ticket panel using DiscordHook JSON."
    )
    @app_commands.describe(
        embed_json="Full webhook JSON from DiscordHook (single line).",
        dropdown_emojis='Example: "🛒, 💎" or "<:shop:123>, <:support:456>"'
    )
    async def post_panel(
        self,
        interaction: discord.Interaction,
        embed_json: str,
        dropdown_emojis: str = None
    ):
        if not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message(
                "Only admins can use this command.",
                ephemeral=True
            )

        # -----------------------------------------------------
        # PARSE JSON
        # -----------------------------------------------------
        try:
            raw = json.loads(embed_json)
        except Exception as e:
            return await interaction.response.send_message(
                f"Invalid JSON:\n```\n{e}\n```",
                ephemeral=True
            )

        # Support full webhook JSON
        if isinstance(raw, dict) and "embeds" in raw:
            embeds_list = raw.get("embeds", [])
            if not embeds_list:
                return await interaction.response.send_message(
                    "❌ No embeds found in JSON.",
                    ephemeral=True
                )
            data = embeds_list[0]
        else:
            data = raw

        # -----------------------------------------------------
        # BUILD EMBED
        # -----------------------------------------------------
        embed = discord.Embed()

        embed.title = data.get("title") or None
        embed.description = data.get("description") or None

        color = data.get("color") or data.get("colour")
        if color:
            try:
                embed.color = discord.Color(int(str(color).lstrip("#"), 16))
            except:
                embed.color = discord.Color(0x9b59b6)
        else:
            embed.color = discord.Color(0x9b59b6)

        if isinstance(data.get("thumbnail"), dict):
            thumb = data["thumbnail"].get("url")
            if thumb:
                embed.set_thumbnail(url=thumb)

        image_url = None
        if isinstance(data.get("image"), dict):
            image_url = data["image"].get("url")

        if image_url:
            embed.set_image(url=image_url)
        else:
            embed.set_image(url=DEFAULT_PANEL_IMAGE)

        if isinstance(data.get("footer"), dict):
            ft = data["footer"].get("text")
            ft_icon = data["footer"].get("icon_url")
            if ft:
                embed.set_footer(text=ft, icon_url=ft_icon)

        fields = data.get("fields", [])
        if isinstance(fields, list):
            for f in fields:
                if isinstance(f, dict):
                    n = f.get("name")
                    v = f.get("value")
                    if n and v:
                        embed.add_field(
                            name=n,
                            value=v,
                            inline=f.get("inline", False)
                        )

        # -----------------------------------------------------
        # EMOJI PARSE
        # -----------------------------------------------------
        purchase_emoji = support_emoji = None

        if dropdown_emojis:
            parts = [x.strip() for x in dropdown_emojis.split(",")]
            if len(parts) >= 1:
                purchase_emoji = parse_emoji(parts[0])
            if len(parts) >= 2:
                support_emoji = parse_emoji(parts[1])

        view = PanelView(self.bot, emojis=(purchase_emoji, support_emoji))

        # -----------------------------------------------------
        # CLEAN PANEL POSTING
        # -----------------------------------------------------
        try:
            # Hide the slash command trace
            await interaction.response.defer(ephemeral=True)

            # Delete the "used /post_panel" message
            try:
                await interaction.delete_original_response()
            except:
                pass

            # Post ONLY the panel
            await interaction.channel.send(embed=embed, view=view)

        except Exception as e:
            return await interaction.followup.send(
                f"Failed to post panel:\n```\n{e}\n```",
                ephemeral=True
            )


async def setup(bot):
    await bot.add_cog(PanelCog(bot))
