import discord
from discord import app_commands
import logging
import aiofiles
import datetime
import os
import re
import random
import pickle
import mmh3
from datetime import timedelta
import pdb
from rich.traceback import install


install(show_locals=True) # Enable rich traceback

# Globals

global DEV_ID
DEV_ID = os.getenv("dev_id")

global LOG_DMS
LOG_DMS = os.getenv("log_dms", "False").lower() in ("true", "1", "yes")

global CHANNEL_CREATION_MESSAGE
CHANNEL_CREATION_MESSAGE = os.getenv("channel_creation_message", "True").lower() in ("true", "1", "yes")

default_duration = os.getenv("timeout_duration_minutes", 10)
default_duration = int(default_duration) if default_duration.isdigit() else 10
TIMEOUT_DURATION = timedelta(minutes=default_duration) # for banned word timeout

needed_intents = discord.Intents.default()
needed_intents.message_content = True
needed_intents.members = True
client = discord.Client(intents=needed_intents)
tree = app_commands.CommandTree(client)

logger = logging.getLogger(__name__)
LOGGER_LEVEL = os.getenv("logger_verbosity", "info").upper()
if LOGGER_LEVEL not in ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]:
    LOGGER_LEVEL = "INFO"
logger.setLevel(getattr(logging, LOGGER_LEVEL))

log_path = os.path.join("main_logs", "bot.log")
os.makedirs(os.path.dirname(log_path), exist_ok=True)

console_handler = logging.StreamHandler()
console_handler.setLevel(logging.INFO)
file_handler = logging.FileHandler(log_path)
file_handler.setLevel(logging.DEBUG)
formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
console_handler.setFormatter(formatter)
file_handler.setFormatter(formatter)
logger.addHandler(console_handler)
logger.addHandler(file_handler)

@client.event
async def on_ready():
    client.start_time = datetime.datetime.now() # type: ignore
    await tree.sync()

    await client.change_presence(
        status=discord.Status.online,
        activity=discord.Game(os.getenv("bot_status"))
    )

    logger.debug("Got to end of on_ready")

async def get_banned_words(file=os.path.join("main_logs", "banned_words.pkl")) -> set:
    if os.path.exists(file):
        async with aiofiles.open(file, 'rb') as f:
            banned_words_b = await f.read()

        banned_words = pickle.loads(banned_words_b)

        async with aiofiles.open("main_logs/current_banned_words.log", 'w') as f:
            await f.write(str(banned_words))

        return banned_words
    else:
        logger.warning("Banned words list does not exist")
        return set()


async def ban_word(word: str, file=os.path.join("main_logs", "banned_words.pkl")):
    banned_words = await get_banned_words(file=file)
    banned_words.add(word)
    banned_words_b = pickle.dumps(banned_words)
    async with aiofiles.open(file, 'wb') as f:
        await f.write(banned_words_b)

async def unban_word(word: str, file=os.path.join("main_logs", "banned_words.pkl")):
    banned_words = await get_banned_words(file=file)
    banned_words.discard(word)
    banned_words_b = pickle.dumps(banned_words)
    async with aiofiles.open(file, 'wb') as f:
        await f.write(banned_words_b)

@client.event
async def on_guild_channel_create(channel: discord.abc.GuildChannel):
    if not CHANNEL_CREATION_MESSAGE:
        logger.debug("Channel creation message disabled, not sending message")
        return
    created_discord_timestamp = f"<t:{int(channel.created_at.timestamp())}:f>"

    # fetch audit log for who created the channel
    entry = None
    async for log in channel.guild.audit_logs(limit=5, action=discord.AuditLogAction.channel_create):
        if log.target.id == channel.id:
            entry = log
            break

    if entry:
        creator = entry.user
        mention_text = f"Created by {creator.mention}"
    else:
        mention_text = "Creator unknown"

    # only send if the channel is a text channel
    if isinstance(channel, discord.TextChannel):
        await channel.send(f"This channel was made at: {created_discord_timestamp} by {mention_text}")

@client.event
async def on_message(message):
    if message.author == client.user:
        return

    if LOG_DMS and isinstance(message.channel, discord.DMChannel):
        info = f"[{message.created_at}] {message.author} (ID: {message.author.id}): {message.content}"
        logger.info(f"DM: {info}")
        dms_path = os.path.join("dm", "dms")
        os.makedirs(os.path.dirname(dms_path), exist_ok=True)
        async with aiofiles.open(dms_path, 'a') as f:
            await f.write(info + "\n")

    if not isinstance(message.channel, discord.DMChannel):
        if os.path.exists(os.path.join("main_logs", "banned_words.pkl")):
            banned_words = await get_banned_words()
            banned_words_pattern = re.compile(r'\b(?:' + '|'.join(re.escape(word) for word in banned_words) + r')\b', re.IGNORECASE)
            if banned_words_pattern.search(message.content):
                logger.debug(f"{message.author.display_name} sent forbidden message: {message.content}")
                await message.delete()  # Delete the message
                # await message.channel.send(f"{message.author.mention}, you have used extreme language (such as a slur) and have been timed out.")

                # Timeout the user
                try:
                    # Timeout the user for the specified duration
                    await message.author.timeout(TIMEOUT_DURATION, reason="Used banned word(s)")
                    logger.debug(f"{message.author.display_name} timed out")
                    await message.author.send(f"Hey, you've been timed out for using exteme language (such as a slur) or another banned phrase. The timeout will expire after {default_duration} minutes")
                except discord.Forbidden as e:
                    # await message.channel.send(f"Failed to timeout {message.author.mention} due to insufficient permissions.")
                    logger.error(f"Failed to timeout {message.author.id} ({e})")
                    await message.author.send(f"I detected a banned word in your message, but I was unable to timeout you. Please avoid using banned words in the future.")
                except discord.HTTPException as e:
                    # await message.channel.send("An error occurred while attempting to timeout the user.")
                    logger.error(f"Failed to timeout {message.author.id} with HTTP Error ({e})")
                    await message.author.send(f"I detected a banned word in your message, but I was unable to timeout you. Please avoid using banned words in the future.")

@client.event
async def on_member_update(before, after):
    role = discord.utils.get(after.guild.roles, id=os.getenv("role_to_watch_id"))
    if role in after.roles and role not in before.roles:
        # Role has been added
        try:
            await after.send(f'Congratulations {after.name}, you have been given the {role.name} role!')
            logger.info(f"Sent message to {after.name} about the {role.name} role")
            # print(f'Sent message to {after.name}')
        except discord.Forbidden as e: # if discord error
            print(f'Failed to send message to {after.name}')
            logger.error(f'Failed to message {after.name} about {role.name}. E: {e}')

@client.event
async def on_member_join(member):
    try:
        await member.send(fr"Welcome to the server, {member.display_name}!\n{os.getenv('welcome_message')}")

        logger.debug(f"Send onboarding message to {member.display_name}")
    except discord.Forbidden as e:
        logger.error(f'Failed to message {member.name} on join. E: {e}')
    except Exception as e:
        logger.critical(e)

    guild = member.guild
    role = guild.get_role(os.getenv("default_role_id"))
    logger.debug(f"Member {member.name} joined")
    
    if role:
        try:
            await member.add_roles(role)
            logger.info(f'Assigned {role.name} role to {member.name}')
            print(f'Assigned {role.name} role to {member.name}')
        except discord.Forbidden as e:
            logger.error(f'Failed to assign {role.name} role to {member.name}. E: {e}')
            print(f'Failed to assign {role.name} role to {member.name}')

@tree.command(name="ping", description="Check the bot's latency and status")
async def ping_command(interaction: discord.Interaction):
    latency = round(client.latency * 1000)

    latency_hash = mmh3.hash(str(latency)) # Hash the latency to get a unique number so we can track it
    last_4_hex = hex(latency_hash & 0xFFFFFFFF)[-4:] # Get the last 4 hex characters of the hash (& 0xFFFFFFFF to get rid of the sign bit)

    latency = random.gauss(latency, 5) # Add some randomness to the latency so it's not always the same from cached responses

    embed = discord.Embed(
        title="Pong! 🏓",
        description=f"Latency: {latency:,.0f}ms | #: {last_4_hex}",
        color=discord.Color.green() if latency <= 150 else discord.Color.red()
    )
    uptime = datetime.datetime.now() - client.start_time
    embed.set_footer(text=f"Bot Status: Online | Uptime: {uptime}")
    await interaction.response.send_message(embed=embed)

@tree.command(name="echo")
async def echomode(interaction, msg: str, file: discord.Attachment = None, user: discord.User = None, vc: bool = False):
    if interaction.user.id != int(DEV_ID) and not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return

    if file:
        filename = file.filename
        file_content = await file.read()
        async with aiofiles.open(filename, "wb") as f:
            await f.write(file_content)
    
        # await interaction.response.send_message(msg, file=discord.File(f"file.{ext}"))
        await interaction.response.send_message("Done!", ephemeral=True)
        if not user:
            await interaction.channel.send(msg, file=discord.File(filename))
        else:
            await user.send(msg, file=discord.File(filename))
    else:
        # await interaction.response.send_message(msg)
        await interaction.response.send_message("Done!", ephemeral=True)
        if not user:
            await interaction.channel.send(msg)
        else:
            await user.send(msg)
    


@tree.command(name="banthisword")
async def ban_this_word(interaction, word: str):
    if interaction.user.id != int(DEV_ID) and not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return
    await ban_word(word)
    await interaction.response.send_message("done!", ephemeral=True)

@tree.command(name="unbanthisword")
async def unban_this_word(interaction, word: str):
    if interaction.user.id != int(DEV_ID) and not interaction.user.guild_permissions.administrator:
        await interaction.response.send_message("You don't have permission to use this command.", ephemeral=True)
        return
    await unban_word(word)
    await interaction.response.send_message("done!", ephemeral=True)

### Start Bot

if __name__ == '__main__':
    logger.debug("Starting bot")

    try:    
        client.run(os.getenv("discord_api_key"))
    except Exception as e:
        logger.error(f"Error running bot: {e}", exc_info=True)
        if os.getenv("pdb_postmortem") == "True":
            pdb.post_mortem()