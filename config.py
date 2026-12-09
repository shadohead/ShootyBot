import os
from dotenv import load_dotenv

# Load environment variables from .env file if it exists
load_dotenv()

# Bot Information
APP_VERSION = "2.1.0"

# Discord Configuration
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
COMMAND_PREFIX = "$"

# Logging
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")

# Default Settings
DEFAULT_PARTY_SIZE = 5
MAX_SCHEDULED_HOURS = 4

# Default role code (can be overridden per channel)
DEFAULT_SHOOTY_ROLE_CODE = os.getenv("SHOOTY_ROLE_CODE", "<@&773770148070424657>")

# Data Directory
DATA_DIR = os.getenv("DATA_DIR", "data")

# Henrik API Configuration
HENRIK_API_KEY = os.getenv("HENRIK_API_KEY", "")
# Default Valorant region for all Henrik API calls (ap, br, eu, kr, latam, na)
VALORANT_REGION = os.getenv("VALORANT_REGION", "na")
# Requests per minute for the Henrik key. Leave it unset and the client follows
# the limit Henrik reports for the key (x-ratelimit-limit), starting from the
# Basic tier's 30/min until the first response. Set it to pin a lower cap.
HENRIK_REQUESTS_PER_MINUTE = int(os.getenv("HENRIK_REQUESTS_PER_MINUTE") or "30")
HENRIK_FOLLOW_SERVER_LIMIT = not os.getenv("HENRIK_REQUESTS_PER_MINUTE")

# Stat trends (/shootytrends)
# Calendar used to group games into days and weeks on trend charts.
TRENDS_TIMEZONE = os.getenv("TRENDS_TIMEZONE", "US/Pacific")
# How often the background job pulls new games for players who use trends.
# Henrik only keeps what was requested while it was still in a player's recent
# match list, so a long gap can lose deathmatch games for good.
TRENDS_SYNC_INTERVAL_HOURS = float(os.getenv("TRENDS_SYNC_INTERVAL_HOURS", "3"))

# Database Configuration (optimized for Raspberry Pi)
DB_TIMEOUT = 30.0  # Database timeout in seconds (for slower SD card I/O)
DB_CACHE_SIZE = -32000  # SQLite cache size in KB (negative = KB, positive = pages)
DB_MATCH_STORAGE_LIMIT_MB = 50  # Max storage for match data
DB_MATCH_STORAGE_WARN_MB = 40  # Warning threshold for match data
DB_PLAYER_STATS_LIMIT_MB = 20  # Max storage for player stats
DB_PLAYER_STATS_WARN_MB = 16  # Warning threshold for player stats

# Emojis (all in one place for easy modification)
EMOJI = {
    "THUMBS_UP": "👍",
    "FULL_STACK": "5️⃣", 
    "REFRESH": "🔄",
    "MENTION": "📣",
    "READY": "✅"
}

# Custom Emojis (server-specific)
CUSTOM_EMOJI = {
    "PARTY_FULL": "<:jettpog:724145370023591937>",
    "PARTY_EMPTY": "<:viper:725612569716326422>"
}

# Valorant Weapons (grouped by category)
# Display names match the Henrik API kill_event weapon names (valorant-api.com display names)
VALORANT_WEAPONS = {
    "Sidearms": ["Classic", "Shorty", "Frenzy", "Ghost", "Sheriff"],
    "SMGs": ["Stinger", "Spectre"],
    "Shotguns": ["Bucky", "Judge"],
    "Rifles": ["Bulldog", "Guardian", "Phantom", "Vandal"],
    "Snipers": ["Marshal", "Outlaw", "Operator"],
    "Machine Guns": ["Ares", "Odin"],
    "Melee": ["Melee"],
}

# Flat, ordered list of all weapon names for quick lookups / autocomplete
VALORANT_WEAPON_LIST = [weapon for weapons in VALORANT_WEAPONS.values() for weapon in weapons]

# Message Templates
MESSAGES = {
    "NO_ROLE": "First set the role for the bot to ping with ```$stsr <Role>```",
    "COMMAND_NOT_FOUND": "Command not found. Use *$shootyhelp* for list of commands.",
    "PARTY_EMPTY_SUFFIX": "sadge/{size} " + CUSTOM_EMOJI["PARTY_EMPTY"],
    "PARTY_FULL_SUFFIX": " " + CUSTOM_EMOJI["PARTY_FULL"],
    "NO_MEMBERS": "No shooty boys to mention.",
    "CLEARED_SESSION": "Cleared shooty session.",
    "RESTORED_SESSION": "Restoring shooty session to before it was cleared.",
    "PAST_TIME": "Shooty session cannot be scheduled in the past.",
    "TOO_FAR_FUTURE": "Shooty session can only be scheduled up to 4 hrs in advance.",
    "INVALID_TIME": "Must be a valid time. Try format HH:MM",
    "HELP_MESSAGE": "📖 For comprehensive help with all commands, use `/shootyhelp` (or try `/shootyhelp valorant`, `/shootyhelp admin`, `/shootyhelp reactions` for specific categories)",
    "NEED_GAME_NAME": "Set this channel's game name to see other queues with the same name ```$stsg <game name>```"
}

# File Paths (DATA_DIR is set once above, from the environment)
CHANNEL_DATA_FILE = os.path.join(DATA_DIR, "channel_data.json")

# Special Characters
DEFAULT_MSG = "‎"  # Invisible character for message formatting


