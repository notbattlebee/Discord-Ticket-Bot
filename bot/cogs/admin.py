import os
import discord
from discord.ext import commands
from discord import app_commands
from ..db import SessionLocal
from ..models import Config, Category
from dotenv import load_dotenv

load_dotenv()
BOT_ADMIN_ROLE_ID = int(os.getenv('BOT_ADMIN_ROLE_ID', '0'))

class AdminCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def cog_check(self, ctx):
        # allow if user has BOT_ADMIN_ROLE_ID or admin perms
        if ctx.author.guild_permissions.administrator:
            return True
        role_ids = [r.id for r in ctx.author.roles]
        return BOT_ADMIN_ROLE_ID in role_ids

    @app_commands.command(name='config_panel_set')
    @app_commands.describe(key='title/description/color/image/thumb/footer', value='value to set')
    async def set_panel(self, interaction: discord.Interaction, key: str, value: str):
        session = SessionLocal()
        try:
            cfg = session.query(Config).first()
            if not cfg:
                cfg = Config()
                session.add(cfg)
            if key == 'title':
                cfg.panel_title = value
            elif key == 'description':
                cfg.panel_description = value
            elif key == 'color':
                cfg.panel_color = value
            elif key == 'image':
                cfg.panel_image_url = value
            elif key == 'thumb':
                cfg.panel_thumb_url = value
            elif key == 'footer':
                cfg.panel_footer = value
            else:
                await interaction.response.send_message('Unknown key', ephemeral=True)
                return
            session.commit()
            await interaction.response.send_message(f'Panel {key} set.', ephemeral=True)
        finally:
            session.close()

    @app_commands.command(name='category_add')
    @app_commands.describe(name='Name', description='Description', prefix='Channel prefix', roles='comma separated role IDs')
    async def add_category(self, interaction: discord.Interaction, name: str, description: str = '', prefix: str = 'ticket', roles: str = ''):
        session = SessionLocal()
        try:
            c = Category(name=name, description=description, channel_prefix=prefix, staff_role_ids=roles)
            session.add(c)
            session.commit()
            await interaction.response.send_message(f'Category {name} added.', ephemeral=True)
        finally:
            session.close()
