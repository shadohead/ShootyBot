import sqlite3
import logging
import math
import os
import json
from collections import OrderedDict
from datetime import datetime, timezone, timedelta
from heapq import merge
from operator import itemgetter
from types import MappingProxyType
from typing import Dict, List, Mapping, NamedTuple, Optional, Any, Tuple
from threading import RLock
import coach_store
import match_failures
import position_store
import replay_store
from config import DATA_DIR, DB_TIMEOUT, DB_CACHE_SIZE
from round_replay import played_rounds
from trends import (ANALYSED_GAMES, ANALYSIS_VERSION, TrendRows, needs_analysis,
                    parse_started_at)


class AnalysisProgress(NamedTuple):
    """Of a player's newest competitive games that can be analysed."""
    analysed: int
    waiting: int        # the background analysis (match_backfill) will get to these


class DatabaseManager:
    """
    Lightweight SQLite database manager optimized for Raspberry Pi 4.
    Provides ACID compliance and better concurrency than JSON files.
    """
    
    _MAX_TREND_PLAYERS = 16     # or as many as are linked, when that is more

    def __init__(self, db_path: str = None):
        if db_path is None:
            self.db_path = os.path.join(DATA_DIR, "shooty_bot.db")
        else:
            self.db_path = db_path
        
        self._lock = RLock()
        self._trend_cache = OrderedDict()
        self._ensure_data_dir()
        self._init_database()
        
        logging.info(f"Database initialized at {self.db_path}")
    
    def _ensure_data_dir(self) -> None:
        """Ensure data directory exists"""
        if not os.path.exists(DATA_DIR):
            os.makedirs(DATA_DIR)

    def get_party_state(self, channel_id: int) -> Optional[Dict[str, Any]]:
        """None means absent; read/corruption errors must not silently erase state."""
        with self._lock:
            conn = self._get_connection()
            try:
                row = conn.execute("SELECT state_json FROM party_state WHERE channel_id = ?",
                                   (channel_id,)).fetchone()
                return json.loads(row['state_json']) if row else None
            finally:
                conn.close()
    
    def _get_connection(self) -> sqlite3.Connection:
        """Get database connection with optimizations for Raspberry Pi"""
        conn = sqlite3.connect(
            self.db_path,
            timeout=DB_TIMEOUT,  # Configurable timeout for Pi's slower I/O
            check_same_thread=False
        )

        # Enable WAL mode for better concurrency
        conn.execute("PRAGMA journal_mode=WAL")
        # Enable foreign key constraints
        conn.execute("PRAGMA foreign_keys=ON")
        # Optimize for small memory footprint (good for Pi)
        conn.execute(f"PRAGMA cache_size={DB_CACHE_SIZE}")  # Configurable cache size
        conn.execute("PRAGMA temp_store=MEMORY")
        # Auto-vacuum to keep database compact
        conn.execute("PRAGMA auto_vacuum=INCREMENTAL")
        
        conn.row_factory = sqlite3.Row  # Enable column access by name
        return conn
    
    def _init_database(self) -> None:
        """Initialize database tables"""
        with self._lock:
            conn = self._get_connection()
            try:
                position_store.init_schema(conn)
                replay_store.init_schema(conn)
                match_failures.init_schema(conn)
                coach_store.init_schema(conn)

                # Users table
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS users (
                        discord_id INTEGER PRIMARY KEY,
                        total_sessions INTEGER DEFAULT 0,
                        total_games_played INTEGER DEFAULT 0,
                        last_updated TEXT NOT NULL
                    )
                """)
                
                # Valorant accounts table
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS valorant_accounts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        discord_id INTEGER NOT NULL,
                        username TEXT NOT NULL,
                        tag TEXT NOT NULL,
                        puuid TEXT,
                        is_primary BOOLEAN DEFAULT 0,
                        created_at TEXT NOT NULL,
                        FOREIGN KEY (discord_id) REFERENCES users (discord_id) ON DELETE CASCADE,
                        UNIQUE(discord_id, username, tag)
                    )
                """)
                
                # Sessions table
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS sessions (
                        session_id TEXT PRIMARY KEY,
                        channel_id INTEGER NOT NULL,
                        started_by INTEGER NOT NULL,
                        start_time TEXT NOT NULL,
                        end_time TEXT,
                        game_name TEXT,
                        party_size INTEGER DEFAULT 5,
                        was_full BOOLEAN DEFAULT 0,
                        duration_minutes INTEGER DEFAULT 0,
                        FOREIGN KEY (started_by) REFERENCES users (discord_id)
                    )
                """)
                
                # Session participants table (many-to-many)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS session_participants (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_id TEXT NOT NULL,
                        discord_id INTEGER NOT NULL,
                        joined_at TEXT NOT NULL,
                        FOREIGN KEY (session_id) REFERENCES sessions (session_id) ON DELETE CASCADE,
                        FOREIGN KEY (discord_id) REFERENCES users (discord_id),
                        UNIQUE(session_id, discord_id)
                    )
                """)
                
                # Channel settings table
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS channel_settings (
                        channel_id INTEGER PRIMARY KEY,
                        role_code TEXT,
                        game_name TEXT,
                        party_max_size INTEGER DEFAULT 5,
                        voice_channel_id INTEGER,
                        last_updated TEXT NOT NULL
                    )
                """)
                
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS party_state (
                        channel_id INTEGER PRIMARY KEY,
                        state_json TEXT NOT NULL
                    )
                """)

                # Match tracker state persistence tables
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS match_tracker_state (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL,
                        server_id INTEGER NOT NULL,
                        tracking_data TEXT NOT NULL,  -- JSON: recent matches, last activity, etc.
                        last_updated TEXT NOT NULL,
                        UNIQUE(user_id, server_id)
                    )
                """)
                
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS stack_state (
                        channel_id INTEGER PRIMARY KEY,
                        has_played BOOLEAN DEFAULT 0,
                        last_activity TEXT,
                        participant_count INTEGER DEFAULT 0,
                        last_updated TEXT NOT NULL
                    )
                """)

                # Henrik API persistent storage tables
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS henrik_matches (
                        match_id TEXT PRIMARY KEY,
                        match_data TEXT NOT NULL,  -- JSON string of match data
                        stored_at TEXT NOT NULL,
                        last_accessed TEXT NOT NULL,
                        data_size INTEGER NOT NULL  -- Size of match_data in bytes
                    )
                """)
                
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS henrik_player_stats (
                        stats_key TEXT PRIMARY KEY,  -- Format: puuid_gamemode_matchcount (e.g., "abc123_competitive_10")
                        puuid TEXT NOT NULL,
                        game_mode TEXT,
                        match_count INTEGER,
                        stats_data TEXT NOT NULL,  -- JSON string of calculated stats
                        match_history_data TEXT NOT NULL,  -- JSON string of match list
                        stored_at TEXT NOT NULL,
                        last_accessed TEXT NOT NULL,
                        data_size INTEGER NOT NULL  -- Size of stats_data + match_history_data in bytes
                    )
                """)
                
                # Per-match, per-player computed stats. One row per (puuid, match),
                # written once when a match is first processed (match data is
                # immutable) and queried/aggregated for all stats features.
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS player_match_stats (
                        puuid TEXT NOT NULL,
                        match_id TEXT NOT NULL,
                        mode TEXT,                      -- normalized lowercase queue (e.g. 'competitive')
                        map TEXT,
                        agent TEXT,
                        started_at TEXT,                -- ISO timestamp, used for ordering
                        won INTEGER DEFAULT 0,
                        rounds_played INTEGER DEFAULT 0,
                        kills INTEGER DEFAULT 0,
                        deaths INTEGER DEFAULT 0,
                        assists INTEGER DEFAULT 0,
                        headshots INTEGER DEFAULT 0,
                        bodyshots INTEGER DEFAULT 0,
                        legshots INTEGER DEFAULT 0,
                        score INTEGER DEFAULT 0,
                        damage_made INTEGER DEFAULT 0,
                        damage_received INTEGER DEFAULT 0,
                        kast_rounds INTEGER DEFAULT 0,
                        first_bloods INTEGER DEFAULT 0,
                        first_deaths INTEGER DEFAULT 0,
                        multikills_2k INTEGER DEFAULT 0,
                        multikills_3k INTEGER DEFAULT 0,
                        multikills_4k INTEGER DEFAULT 0,
                        multikills_5k INTEGER DEFAULT 0,
                        rounds_survived INTEGER DEFAULT 0,
                        pistol_rounds_won INTEGER DEFAULT 0,
                        pistol_rounds_played INTEGER DEFAULT 0,
                        eco_rounds_won INTEGER DEFAULT 0,
                        eco_rounds_played INTEGER DEFAULT 0,
                        shots_hit INTEGER DEFAULT 0,
                        shots_fired INTEGER DEFAULT 0,
                        clutches_attempted TEXT,        -- JSON {'1v2': n, ...}
                        clutches_won TEXT,              -- JSON {'1v2': n, ...}
                        weapon_kills TEXT,              -- JSON {weapon: kills}
                        extra TEXT,                     -- JSON bag for future statlines
                        stored_at TEXT NOT NULL,
                        PRIMARY KEY (puuid, match_id)
                    )
                """)

                # Lightweight per-match scoreboard line for one player, in every
                # game mode (deathmatch and team deathmatch included). Filled
                # from Henrik's small stored-matches payloads, so it holds deep
                # history without ever fetching full match details. This is the
                # time series behind /shootytrends; round-analysis stats are
                # joined in from player_match_stats where they exist.
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS player_match_light (
                        puuid TEXT NOT NULL,
                        match_id TEXT NOT NULL,
                        mode TEXT NOT NULL,             -- canonical key (trends.normalize_mode)
                        map TEXT,
                        agent TEXT,
                        started_at TEXT NOT NULL,       -- ISO timestamp (UTC)
                        kills INTEGER DEFAULT 0,
                        deaths INTEGER DEFAULT 0,
                        assists INTEGER DEFAULT 0,
                        score INTEGER DEFAULT 0,
                        headshots INTEGER DEFAULT 0,
                        bodyshots INTEGER DEFAULT 0,
                        legshots INTEGER DEFAULT 0,
                        damage_made INTEGER DEFAULT 0,
                        damage_received INTEGER DEFAULT 0,
                        rounds_played INTEGER,          -- NULL for modes without rounds
                        won INTEGER,                    -- NULL when there is no team result
                        team TEXT,                      -- 'red'/'blue', NULL when unknown
                        stored_at TEXT NOT NULL,
                        PRIMARY KEY (puuid, match_id)
                    )
                """)

                # Stacks analysed by /shootystack. The members of a stack do
                # not fit in a component custom id (five snowflakes bust the
                # 100 character limit), so the card carries this short id and
                # the sorted member list lives here.
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS insight_stacks (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        members TEXT NOT NULL UNIQUE,   -- sorted comma-joined Discord ids
                        created_at TEXT NOT NULL
                    )
                """)

                conn.execute("""
                    CREATE TABLE IF NOT EXISTS henrik_accounts (
                        account_key TEXT PRIMARY KEY,  -- Format: username_tag or puuid
                        username TEXT,
                        tag TEXT,
                        puuid TEXT,
                        account_data TEXT NOT NULL,  -- JSON string of account info
                        stored_at TEXT NOT NULL,
                        last_accessed TEXT NOT NULL,
                        data_size INTEGER NOT NULL  -- Size of account_data in bytes
                    )
                """)
                
                # Database migrations for existing installations
                self._run_migrations(conn)
                
                # Create indexes for better query performance
                conn.execute("CREATE INDEX IF NOT EXISTS idx_valorant_accounts_discord_id ON valorant_accounts(discord_id)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_valorant_accounts_primary ON valorant_accounts(discord_id, is_primary)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_channel_id ON sessions(channel_id)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_started_by ON sessions(started_by)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_start_time ON sessions(start_time)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_session_participants_session_id ON session_participants(session_id)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_session_participants_discord_id ON session_participants(discord_id)")
                
                # Match tracker state indexes
                conn.execute("CREATE INDEX IF NOT EXISTS idx_match_tracker_state_user_server ON match_tracker_state(user_id, server_id)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_match_tracker_state_last_updated ON match_tracker_state(last_updated)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_stack_state_last_activity ON stack_state(last_activity)")
                
                # Henrik storage indexes
                conn.execute("CREATE INDEX IF NOT EXISTS idx_henrik_matches_last_accessed ON henrik_matches(last_accessed)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_henrik_matches_data_size ON henrik_matches(data_size)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_henrik_player_stats_puuid ON henrik_player_stats(puuid)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_henrik_player_stats_last_accessed ON henrik_player_stats(last_accessed)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_henrik_player_stats_data_size ON henrik_player_stats(data_size)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_henrik_accounts_username_tag ON henrik_accounts(username, tag)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_henrik_accounts_puuid ON henrik_accounts(puuid)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_henrik_accounts_last_accessed ON henrik_accounts(last_accessed)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_henrik_accounts_data_size ON henrik_accounts(data_size)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_player_match_stats_puuid_mode ON player_match_stats(puuid, mode, started_at DESC)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_player_match_stats_match ON player_match_stats(match_id)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_player_match_light_puuid_started ON player_match_light(puuid, started_at)")
                
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS practice_coverage (
                        puuid TEXT NOT NULL,
                        since TEXT NOT NULL,
                        through TEXT NOT NULL,
                        PRIMARY KEY (puuid, since)
                    )
                """)

                # Run migrations for existing installations
                self._run_migrations(conn)
                
                conn.commit()
                logging.info("Database tables initialized successfully")
            
            except Exception as e:
                conn.rollback()
                logging.error(f"Error initializing database: {e}")
                raise
            finally:
                conn.close()
    
    def _run_migrations(self, conn) -> None:
        """Run database migrations for existing installations"""
        try:
            # Migration 1: Add voice_channel_id to channel_settings if missing
            cursor = conn.execute("PRAGMA table_info(channel_settings)")
            columns = [row[1] for row in cursor.fetchall()]
            
            if 'voice_channel_id' not in columns:
                conn.execute("ALTER TABLE channel_settings ADD COLUMN voice_channel_id INTEGER")
                logging.info("Added voice_channel_id column to channel_settings table")
            
            # Migration 2: Add current_st_message_id to channel_settings if missing
            if 'current_st_message_id' not in columns:
                conn.execute("ALTER TABLE channel_settings ADD COLUMN current_st_message_id INTEGER")
                logging.info("Added current_st_message_id column to channel_settings table")

            # Migration 3: Add team to player_match_light if missing. Rows
            # stored before this keep NULL and stack detection falls back to
            # comparing their results (see stack_insights.same_team).
            cursor = conn.execute("PRAGMA table_info(player_match_light)")
            light_columns = [row[1] for row in cursor.fetchall()]
            if light_columns and 'team' not in light_columns:
                conn.execute("ALTER TABLE player_match_light ADD COLUMN team TEXT")
                logging.info("Added team column to player_match_light table")
        
        except Exception as e:
            logging.error(f"Error running database migrations: {e}")
            raise
    
    # User management methods
    def get_user(self, discord_id: int) -> Optional[Dict[str, Any]]:
        """Get user data with their valorant accounts"""
        with self._lock:
            conn = self._get_connection()
            try:
                # Get user base data
                user_row = conn.execute(
                    "SELECT * FROM users WHERE discord_id = ?",
                    (discord_id,)
                ).fetchone()
                
                if not user_row:
                    return None
                
                # Get valorant accounts
                accounts_rows = conn.execute("""
                    SELECT username, tag, puuid, is_primary 
                    FROM valorant_accounts 
                    WHERE discord_id = ? 
                    ORDER BY is_primary DESC, created_at ASC
                """, (discord_id,)).fetchall()
                
                # Get session history
                session_history_rows = conn.execute("""
                    SELECT DISTINCT s.session_id
                    FROM sessions s
                    JOIN session_participants sp ON s.session_id = sp.session_id
                    WHERE sp.discord_id = ?
                    ORDER BY s.start_time DESC
                    LIMIT 50
                """, (discord_id,)).fetchall()
                
                return {
                    'discord_id': user_row['discord_id'],
                    'total_sessions': user_row['total_sessions'],
                    'total_games_played': user_row['total_games_played'],
                    'last_updated': user_row['last_updated'],
                    'valorant_accounts': [dict(row) for row in accounts_rows],
                    'session_history': [row['session_id'] for row in session_history_rows]
                }
            
            except Exception as e:
                logging.error(f"Error getting user {discord_id}: {e}")
                return None
            finally:
                conn.close()
    
    def create_or_update_user(self, discord_id: int) -> bool:
        """Create user if not exists, or touch last_updated if exists"""
        with self._lock:
            conn = self._get_connection()
            try:
                now = datetime.now(timezone.utc).isoformat()
                
                conn.execute("""
                    INSERT INTO users (discord_id, last_updated)
                    VALUES (?, ?)
                    ON CONFLICT(discord_id) DO UPDATE SET
                        last_updated = ?
                """, (discord_id, now, now))
                
                conn.commit()
                return True
            
            except Exception as e:
                conn.rollback()
                logging.error(f"Error creating/updating user {discord_id}: {e}")
                return False
            finally:
                conn.close()
    
    def link_valorant_account(self, discord_id: int, username: str, tag: str, 
                             puuid: str, set_primary: bool = True) -> bool:
        """Link a Valorant account to a user"""
        with self._lock:
            conn = self._get_connection()
            try:
                now = datetime.now(timezone.utc).isoformat()
                
                # Ensure user exists
                self.create_or_update_user(discord_id)
                
                # If setting as primary, unmark other primary accounts
                if set_primary:
                    conn.execute("""
                        UPDATE valorant_accounts 
                        SET is_primary = 0 
                        WHERE discord_id = ?
                    """, (discord_id,))
                
                # Insert or update account
                conn.execute("""
                    INSERT INTO valorant_accounts (discord_id, username, tag, puuid, is_primary, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(discord_id, username, tag) DO UPDATE SET
                        puuid = ?,
                        is_primary = ?
                """, (discord_id, username, tag, puuid, set_primary, now, puuid, set_primary))
                
                # Update user last_updated
                conn.execute("""
                    UPDATE users SET last_updated = ? WHERE discord_id = ?
                """, (now, discord_id))
                
                conn.commit()
                return True
            
            except Exception as e:
                conn.rollback()
                logging.error(f"Error linking Valorant account for {discord_id}: {e}")
                return False
            finally:
                conn.close()
    
    def remove_valorant_account(self, discord_id: int, username: str, tag: str) -> bool:
        """Remove a specific Valorant account"""
        with self._lock:
            conn = self._get_connection()
            try:
                # Check if it was primary
                was_primary_row = conn.execute("""
                    SELECT is_primary FROM valorant_accounts 
                    WHERE discord_id = ? AND username = ? AND tag = ?
                """, (discord_id, username, tag)).fetchone()
                
                if not was_primary_row:
                    return False
                
                was_primary = was_primary_row['is_primary']
                
                # Remove the account
                conn.execute("""
                    DELETE FROM valorant_accounts 
                    WHERE discord_id = ? AND username = ? AND tag = ?
                """, (discord_id, username, tag))
                
                # If it was primary, set first remaining as primary
                if was_primary:
                    conn.execute("""
                        UPDATE valorant_accounts 
                        SET is_primary = 1 
                        WHERE discord_id = ? AND id = (
                            SELECT MIN(id) FROM valorant_accounts WHERE discord_id = ?
                        )
                    """, (discord_id, discord_id))
                
                # Update user last_updated
                now = datetime.now(timezone.utc).isoformat()
                conn.execute("""
                    UPDATE users SET last_updated = ? WHERE discord_id = ?
                """, (now, discord_id))
                
                conn.commit()
                return True
            
            except Exception as e:
                conn.rollback()
                logging.error(f"Error removing Valorant account for {discord_id}: {e}")
                return False
            finally:
                conn.close()
    
    def increment_user_stats(self, discord_id: int, sessions: int = 0, games: int = 0) -> bool:
        """Increment user statistics"""
        with self._lock:
            conn = self._get_connection()
            try:
                now = datetime.now(timezone.utc).isoformat()
                
                # Ensure user exists
                self.create_or_update_user(discord_id)
                
                conn.execute("""
                    UPDATE users 
                    SET total_sessions = total_sessions + ?,
                        total_games_played = total_games_played + ?,
                        last_updated = ?
                    WHERE discord_id = ?
                """, (sessions, games, now, discord_id))
                
                conn.commit()
                return True
            
            except Exception as e:
                conn.rollback()
                logging.error(f"Error incrementing stats for {discord_id}: {e}")
                return False
            finally:
                conn.close()
    
    # Session management methods
    def create_session(self, session_id: str, channel_id: int, started_by: int, 
                      game_name: str = None, party_size: int = 5) -> bool:
        """Create a new session"""
        with self._lock:
            conn = self._get_connection()
            try:
                now = datetime.now(timezone.utc).isoformat()
                
                # Ensure user exists
                self.create_or_update_user(started_by)
                
                conn.execute("""
                    INSERT INTO sessions (session_id, channel_id, started_by, start_time, game_name, party_size)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (session_id, channel_id, started_by, now, game_name, party_size))
                
                conn.commit()
                return True
            
            except Exception as e:
                conn.rollback()
                logging.error(f"Error creating session {session_id}: {e}")
                return False
            finally:
                conn.close()
    
    def get_session(self, session_id: str) -> Optional[Dict[str, Any]]:
        """Get session data with participants"""
        with self._lock:
            conn = self._get_connection()
            try:
                # Get session data
                session_row = conn.execute(
                    "SELECT * FROM sessions WHERE session_id = ?",
                    (session_id,)
                ).fetchone()
                
                if not session_row:
                    return None
                
                # Get participants
                participants_rows = conn.execute("""
                    SELECT discord_id, joined_at
                    FROM session_participants 
                    WHERE session_id = ?
                    ORDER BY joined_at ASC
                """, (session_id,)).fetchall()
                
                session_data = dict(session_row)
                session_data['participants'] = [row['discord_id'] for row in participants_rows]
                
                return session_data
            
            except Exception as e:
                logging.error(f"Error getting session {session_id}: {e}")
                return None
            finally:
                conn.close()
    
    def add_session_participant(self, session_id: str, discord_id: int) -> bool:
        """Add a participant to a session"""
        with self._lock:
            conn = self._get_connection()
            try:
                now = datetime.now(timezone.utc).isoformat()
                
                # Ensure user exists
                self.create_or_update_user(discord_id)
                
                conn.execute("""
                    INSERT OR IGNORE INTO session_participants (session_id, discord_id, joined_at)
                    VALUES (?, ?, ?)
                """, (session_id, discord_id, now))
                
                conn.commit()
                return True
            
            except Exception as e:
                conn.rollback()
                logging.error(f"Error adding participant {discord_id} to session {session_id}: {e}")
                return False
            finally:
                conn.close()
    
    def end_session(self, session_id: str, was_full: bool = False) -> bool:
        """End a session and calculate duration"""
        with self._lock:
            conn = self._get_connection()
            try:
                now = datetime.now(timezone.utc).isoformat()
                
                # Get start time to calculate duration
                session_row = conn.execute(
                    "SELECT start_time FROM sessions WHERE session_id = ?",
                    (session_id,)
                ).fetchone()
                
                if not session_row:
                    return False
                
                start_time = datetime.fromisoformat(session_row['start_time'])
                end_time = datetime.fromisoformat(now)
                duration_minutes = int((end_time - start_time).total_seconds() / 60)
                
                conn.execute("""
                    UPDATE sessions 
                    SET end_time = ?, was_full = ?, duration_minutes = ?
                    WHERE session_id = ?
                """, (now, was_full, duration_minutes, session_id))
                
                conn.commit()
                return True
            
            except Exception as e:
                conn.rollback()
                logging.error(f"Error ending session {session_id}: {e}")
                return False
            finally:
                conn.close()
    
    def get_user_sessions(self, discord_id: int, limit: int = 10) -> List[Dict[str, Any]]:
        """Get recent sessions for a user"""
        with self._lock:
            conn = self._get_connection()
            try:
                rows = conn.execute("""
                    SELECT DISTINCT s.*
                    FROM sessions s
                    JOIN session_participants sp ON s.session_id = sp.session_id
                    WHERE sp.discord_id = ?
                    ORDER BY s.start_time DESC
                    LIMIT ?
                """, (discord_id, limit)).fetchall()
                
                return [dict(row) for row in rows]
            
            except Exception as e:
                logging.error(f"Error getting user sessions for {discord_id}: {e}")
                return []
            finally:
                conn.close()
    
    def get_channel_sessions(self, channel_id: int, limit: int = 10) -> List[Dict[str, Any]]:
        """Get recent sessions for a channel"""
        with self._lock:
            conn = self._get_connection()
            try:
                rows = conn.execute("""
                    SELECT * FROM sessions 
                    WHERE channel_id = ?
                    ORDER BY start_time DESC
                    LIMIT ?
                """, (channel_id, limit)).fetchall()
                
                return [dict(row) for row in rows]
            
            except Exception as e:
                logging.error(f"Error getting channel sessions for {channel_id}: {e}")
                return []
            finally:
                conn.close()
    
    def get_open_session_for_channel(self, channel_id: int) -> Optional[Dict[str, Any]]:
        """Return the most recent still-open (not yet ended) session for a channel.

        Used on startup to re-link a channel's in-progress session after a bot
        restart, so commands like ``/stend`` and the recap still work. A session
        is "open" when its ``end_time`` is NULL.
        """
        with self._lock:
            conn = self._get_connection()
            try:
                row = conn.execute("""
                    SELECT * FROM sessions
                    WHERE channel_id = ? AND end_time IS NULL
                    ORDER BY start_time DESC
                    LIMIT 1
                """, (channel_id,)).fetchone()

                return dict(row) if row else None

            except Exception as e:
                logging.error(f"Error getting open session for {channel_id}: {e}")
                return None
            finally:
                conn.close()

    # Channel settings methods
    def get_channel_settings(self, channel_id: int) -> Optional[Dict[str, Any]]:
        """Get channel settings"""
        with self._lock:
            conn = self._get_connection()
            try:
                row = conn.execute(
                    "SELECT * FROM channel_settings WHERE channel_id = ?",
                    (channel_id,)
                ).fetchone()
                
                return dict(row) if row else None
            
            except Exception as e:
                logging.error(f"Error getting channel settings for {channel_id}: {e}")
                return None
            finally:
                conn.close()
    
    def save_channel_settings(self, channel_id: int, role_code: str = None, 
                             game_name: str = None, party_max_size: int = 5, voice_channel_id: int = None,
                             current_st_message_id: int = None,
                             party_state: Optional[Dict[str, Any]] = None) -> bool:
        """Save settings and, when supplied, the queue in one transaction."""
        with self._lock:
            conn = self._get_connection()
            try:
                now = datetime.now(timezone.utc).isoformat()
                
                conn.execute("""
                    INSERT INTO channel_settings (channel_id, role_code, game_name, party_max_size, voice_channel_id, current_st_message_id, last_updated)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(channel_id) DO UPDATE SET
                        role_code = COALESCE(?, role_code),
                        game_name = COALESCE(?, game_name),
                        party_max_size = COALESCE(?, party_max_size),
                        voice_channel_id = COALESCE(?, voice_channel_id),
                        current_st_message_id = COALESCE(?, current_st_message_id),
                        last_updated = ?
                """, (channel_id, role_code, game_name, party_max_size, voice_channel_id, current_st_message_id, now,
                      role_code, game_name, party_max_size, voice_channel_id, current_st_message_id, now))
                if party_state is not None:
                    # A complete context save can explicitly retire the message;
                    # partial configuration writes retain COALESCE semantics.
                    conn.execute("UPDATE channel_settings SET current_st_message_id = ? WHERE channel_id = ?",
                                 (current_st_message_id, channel_id))
                    conn.execute("""
                        INSERT INTO party_state (channel_id, state_json) VALUES (?, ?)
                        ON CONFLICT(channel_id) DO UPDATE SET state_json = excluded.state_json
                    """, (channel_id, json.dumps(party_state)))
                conn.commit()
                return True
            
            except Exception as e:
                conn.rollback()
                logging.error(f"Error saving channel settings for {channel_id}: {e}")
                return False
            finally:
                conn.close()

    def get_all_channel_settings(self) -> List[Dict[str, Any]]:
        """Return settings rows for every channel the bot has configured.

        Used on startup to find channels with an active party message
        (``current_st_message_id``) so their state can be rebuilt.
        """
        with self._lock:
            conn = self._get_connection()
            try:
                rows = conn.execute("SELECT * FROM channel_settings").fetchall()
                return [dict(row) for row in rows]
            except Exception as e:
                logging.error(f"Error getting all channel settings: {e}")
                return []
            finally:
                conn.close()

    # Migration and utility methods
    def migrate_from_json(self, users_file: str, sessions_file: str, channel_file: str) -> bool:
        """Migrate data from existing JSON files"""
        logging.info("Starting migration from JSON files to SQLite...")
        
        try:
            # Migrate users
            if os.path.exists(users_file):
                with open(users_file, 'r') as f:
                    users_data = json.load(f)
                
                for discord_id, user_data in users_data.items():
                    discord_id = int(discord_id)
                    
                    # Create/update user
                    self.create_or_update_user(discord_id)
                    
                    # Update statistics
                    total_sessions = user_data.get('total_sessions', 0)
                    total_games = user_data.get('total_games_played', 0)
                    if total_sessions > 0 or total_games > 0:
                        self.increment_user_stats(discord_id, total_sessions, total_games)
                    
                    # Migrate Valorant accounts
                    valorant_accounts = user_data.get('valorant_accounts', [])
                    if not valorant_accounts:
                        # Handle old format
                        old_username = user_data.get('valorant_username')
                        old_tag = user_data.get('valorant_tag')
                        old_puuid = user_data.get('valorant_puuid')
                        
                        if old_username and old_tag:
                            self.link_valorant_account(
                                discord_id, old_username, old_tag, 
                                old_puuid or f"legacy_{old_username}_{old_tag}", True
                            )
                    else:
                        for account in valorant_accounts:
                            self.link_valorant_account(
                                discord_id, account['username'], account['tag'],
                                account.get('puuid', ''), account.get('primary', False)
                            )
                
                logging.info(f"Migrated {len(users_data)} users")
            
            # Migrate sessions
            if os.path.exists(sessions_file):
                with open(sessions_file, 'r') as f:
                    sessions_data = json.load(f)
                
                for session_id, session_data in sessions_data.items():
                    # Create session
                    self.create_session(
                        session_id,
                        session_data['channel_id'],
                        session_data['started_by'],
                        session_data.get('game_name'),
                        session_data.get('party_size', 5)
                    )
                    
                    # Add participants
                    for participant_id in session_data.get('participants', []):
                        self.add_session_participant(session_id, participant_id)
                    
                    # End session if applicable
                    if session_data.get('end_time'):
                        self.end_session(session_id, session_data.get('was_full', False))
                
                logging.info(f"Migrated {len(sessions_data)} sessions")
            
            # Migrate channel settings
            if os.path.exists(channel_file):
                with open(channel_file, 'r') as f:
                    channel_data = json.load(f)
                
                for channel_id, settings in channel_data.items():
                    self.save_channel_settings(
                        int(channel_id),
                        settings.get('role_code'),
                        settings.get('game_name'),
                        settings.get('party_max_size', 5)
                    )
                
                logging.info(f"Migrated {len(channel_data)} channel settings")
            
            logging.info("Migration completed successfully!")
            return True
        
        except Exception as e:
            logging.error(f"Error during migration: {e}")
            return False
    
    def get_database_stats(self) -> Dict[str, int]:
        """Get database statistics"""
        with self._lock:
            conn = self._get_connection()
            try:
                stats = {}
                
                tables = ['users', 'valorant_accounts', 'sessions', 'session_participants', 'channel_settings', 
                         'match_tracker_state', 'stack_state', 'henrik_matches', 'henrik_player_stats', 'henrik_accounts',
                         'player_match_light', 'match_replays']
                for table in tables:
                    row = conn.execute(f"SELECT COUNT(*) as count FROM {table}").fetchone()
                    stats[table] = row['count']
                
                # Database size
                size_row = conn.execute("SELECT page_count * page_size as size FROM pragma_page_count(), pragma_page_size()").fetchone()
                stats['database_size_bytes'] = size_row['size']
                
                return stats
            
            except Exception as e:
                logging.error(f"Error getting database stats: {e}")
                return {}
            finally:
                conn.close()
    
    # Henrik API persistent storage methods
    def get_stored_match(self, match_id: str, touch: bool = True) -> Optional[Dict[str, Any]]:
        """Get stored match data if it exists.

        The matches read longest ago are the first to leave the cache.
        Without ``touch`` this read does not count.
        """
        with self._lock:
            conn = self._get_connection()
            try:
                now = datetime.now(timezone.utc).isoformat()
                
                # Update last_accessed when retrieving
                row = conn.execute("""
                    SELECT match_data FROM henrik_matches WHERE match_id = ?
                """, (match_id,)).fetchone()
                
                if row:
                    if touch:
                        conn.execute("""
                            UPDATE henrik_matches SET last_accessed = ? WHERE match_id = ?
                        """, (now, match_id))
                        conn.commit()

                    return played_rounds(json.loads(row['match_data']))
                return None
            
            except Exception as e:
                logging.error(f"Error getting stored match {match_id}: {e}")
                return None
            finally:
                conn.close()
    
    def store_match(self, match_id: str, match_data: Dict[str, Any]) -> bool:
        """Store match data in the size-limited cache."""
        with self._lock:
            conn = self._get_connection()
            try:
                now = datetime.now(timezone.utc).isoformat()
                match_json = json.dumps(match_data)
                data_size = len(match_json.encode('utf-8'))
                
                conn.execute("""
                    INSERT OR REPLACE INTO henrik_matches (match_id, match_data, stored_at, last_accessed, data_size)
                    VALUES (?, ?, ?, ?, ?)
                """, (match_id, match_json, now, now, data_size))
                
                conn.commit()
                
                # Check if we need size-based cleanup
                self._check_and_cleanup_matches(conn)
                
                return True
            
            except Exception as e:
                logging.error(f"Error storing match {match_id}: {e}")
                conn.rollback()
                return False
            finally:
                conn.close()
    
    def get_stored_player_stats(self, puuid: str, game_mode: str = None, match_count: int = 5, max_age_minutes: int = 10) -> Optional[Tuple[Dict[str, Any], List[Dict[str, Any]]]]:
        """Get stored player stats and match history if they exist"""
        with self._lock:
            conn = self._get_connection()
            try:
                now = datetime.now(timezone.utc).isoformat()
                stats_key = f"{puuid}_{game_mode or 'all'}_{match_count}"
                
                row = conn.execute("""
                    SELECT stats_data, match_history_data, stored_at FROM henrik_player_stats 
                    WHERE stats_key = ?
                """, (stats_key,)).fetchone()
                
                if row:
                    # Check if data is still fresh
                    stored_at = datetime.fromisoformat(row['stored_at'])
                    age_minutes = (datetime.now(timezone.utc) - stored_at).total_seconds() / 60
                    
                    if age_minutes > max_age_minutes:
                        logging.debug(f"Cached player stats for {puuid} are {age_minutes:.1f} minutes old, exceeding {max_age_minutes} minute limit")
                        return None  # Data is too old, force refresh
                    
                    # Update last_accessed
                    conn.execute("""
                        UPDATE henrik_player_stats SET last_accessed = ? WHERE stats_key = ?
                    """, (now, stats_key))
                    conn.commit()
                    
                    stats_data = json.loads(row['stats_data'])
                    match_history_data = json.loads(row['match_history_data'])
                    return stats_data, match_history_data
                return None
            
            except Exception as e:
                logging.error(f"Error getting stored player stats {puuid}: {e}")
                return None
            finally:
                conn.close()
    
    def store_player_stats(self, puuid: str, game_mode: str, match_count: int, stats_data: Dict[str, Any], 
                          match_history_data: List[Dict[str, Any]]) -> bool:
        """Store player stats and match history permanently"""
        with self._lock:
            conn = self._get_connection()
            try:
                now = datetime.now(timezone.utc).isoformat()
                stats_key = f"{puuid}_{game_mode or 'all'}_{match_count}"
                
                stats_json = json.dumps(stats_data)
                history_json = json.dumps(match_history_data)
                data_size = len(stats_json.encode('utf-8')) + len(history_json.encode('utf-8'))
                
                conn.execute("""
                    INSERT OR REPLACE INTO henrik_player_stats 
                    (stats_key, puuid, game_mode, match_count, stats_data, match_history_data, stored_at, last_accessed, data_size)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (stats_key, puuid, game_mode, match_count, stats_json, history_json, now, now, data_size))
                
                conn.commit()
                
                # Check if we need size-based cleanup
                self._check_and_cleanup_player_stats(conn)
                
                return True
            
            except Exception as e:
                logging.error(f"Error storing player stats {puuid}: {e}")
                conn.rollback()
                return False
            finally:
                conn.close()

    # Per-match player stats (queryable, computed once per match)

    # Columns persisted as JSON strings in player_match_stats
    _PMS_JSON_FIELDS = ('clutches_attempted', 'clutches_won', 'weapon_kills', 'extra')
    # Plain scalar columns in player_match_stats (everything except keys/JSON/stored_at)
    _PMS_SCALAR_FIELDS = (
        'mode', 'map', 'agent', 'started_at', 'won', 'rounds_played',
        'kills', 'deaths', 'assists', 'headshots', 'bodyshots', 'legshots',
        'score', 'damage_made', 'damage_received', 'kast_rounds',
        'first_bloods', 'first_deaths',
        'multikills_2k', 'multikills_3k', 'multikills_4k', 'multikills_5k',
        'rounds_survived', 'pistol_rounds_won', 'pistol_rounds_played',
        'eco_rounds_won', 'eco_rounds_played', 'shots_hit', 'shots_fired',
    )

    def _pms_insert_values(self, puuid: str, match_id: str, row: Dict[str, Any],
                           stored_at: str) -> List[Any]:
        """Build the VALUES list for one player_match_stats insert."""
        values = [puuid, match_id, stored_at]
        for field in self._PMS_SCALAR_FIELDS:
            values.append(row.get(field))
        for field in self._PMS_JSON_FIELDS:
            values.append(json.dumps(row.get(field) or {}))
        return values

    @property
    def _pms_insert_sql(self) -> str:
        columns = ['puuid', 'match_id', 'stored_at'] + \
            list(self._PMS_SCALAR_FIELDS) + list(self._PMS_JSON_FIELDS)
        placeholders = ', '.join('?' for _ in columns)
        return (f"INSERT OR REPLACE INTO player_match_stats ({', '.join(columns)}) "
                f"VALUES ({placeholders})")

    def store_player_match_stats(self, puuid: str, match_id: str, row: Dict[str, Any]) -> bool:
        """Store computed per-match stats for one player. Idempotent by (puuid, match_id)."""
        return self.store_player_match_stats_bulk([(puuid, match_id, row)]) == 1

    def store_player_match_stats_bulk(self, entries: List[Tuple[str, str, Dict[str, Any]]]) -> int:
        """Store many (puuid, match_id, row) stat lines in one transaction.

        One connection/commit for the whole batch - much cheaper on SD-card
        I/O than per-row writes. Returns the number of rows stored.
        """
        if not entries:
            return 0
        with self._lock:
            conn = self._get_connection()
            try:
                now = datetime.now(timezone.utc).isoformat()
                conn.executemany(
                    self._pms_insert_sql,
                    [self._pms_insert_values(puuid, match_id, row, now)
                     for puuid, match_id, row in entries]
                )
                conn.commit()
                self._invalidate_trend_rows({puuid for puuid, _, _ in entries})
                return len(entries)
            except Exception as e:
                logging.error(f"Error storing per-match stats batch ({len(entries)} rows): {e}")
                conn.rollback()
                return 0
            finally:
                conn.close()

    def _pms_row_to_dict(self, row) -> Dict[str, Any]:
        """Convert a player_match_stats DB row to a plain dict with parsed JSON fields."""
        result = dict(row)
        for field in self._PMS_JSON_FIELDS:
            try:
                result[field] = json.loads(result.get(field) or '{}')
            except (TypeError, ValueError):
                result[field] = {}
        return result

    def get_player_match_stats(self, puuid: str, mode: str = None,
                               limit: int = 20) -> List[Dict[str, Any]]:
        """Get a player's per-match stat rows, most recent first."""
        with self._lock:
            conn = self._get_connection()
            try:
                if mode:
                    rows = conn.execute("""
                        SELECT * FROM player_match_stats
                        WHERE puuid = ? AND mode = ?
                        ORDER BY started_at DESC LIMIT ?
                    """, (puuid, mode.lower(), limit)).fetchall()
                else:
                    rows = conn.execute("""
                        SELECT * FROM player_match_stats
                        WHERE puuid = ?
                        ORDER BY started_at DESC LIMIT ?
                    """, (puuid, limit)).fetchall()
                return [self._pms_row_to_dict(r) for r in rows]
            except Exception as e:
                logging.error(f"Error getting per-match stats for {puuid}: {e}")
                return []
            finally:
                conn.close()

    def get_player_match_stats_for_ids(self, puuid: str,
                                       match_ids: List[str]) -> Dict[str, Dict[str, Any]]:
        """Get per-match stat rows for specific match ids. Returns {match_id: row}."""
        if not match_ids:
            return {}
        with self._lock:
            conn = self._get_connection()
            try:
                placeholders = ', '.join('?' for _ in match_ids)
                rows = conn.execute(
                    f"SELECT * FROM player_match_stats "
                    f"WHERE puuid = ? AND match_id IN ({placeholders})",
                    [puuid] + list(match_ids)
                ).fetchall()
                return {r['match_id']: self._pms_row_to_dict(r) for r in rows}
            except Exception as e:
                logging.error(f"Error getting per-match stats by ids for {puuid}: {e}")
                return {}
            finally:
                conn.close()

    # --- Lightweight per-match rows (stat trends) ---------------------------

    _PML_FIELDS = (
        'mode', 'map', 'agent', 'started_at', 'kills', 'deaths', 'assists',
        'score', 'headshots', 'bodyshots', 'legshots', 'damage_made',
        'damage_received', 'rounds_played', 'won', 'team',
    )

    def store_player_match_light_bulk(self, entries: List[Tuple[str, str, Dict[str, Any]]]) -> int:
        """Store many (puuid, match_id, row) lightweight lines in one transaction.

        Matches are immutable, so an existing row is replaced by an identical
        one. Rows without a mode or start time can't be placed on a trend and
        are skipped. Returns the number of rows written.
        """
        values = []
        now = datetime.now(timezone.utc).isoformat()
        for puuid, match_id, row in entries:
            if not (puuid and match_id and row.get('mode') and row.get('started_at')):
                continue
            values.append([puuid, match_id, now] + [row.get(f) for f in self._PML_FIELDS])
        if not values:
            return 0
        columns = ['puuid', 'match_id', 'stored_at'] + list(self._PML_FIELDS)
        sql = (f"INSERT OR REPLACE INTO player_match_light ({', '.join(columns)}) "
               f"VALUES ({', '.join('?' for _ in columns)})")
        with self._lock:
            conn = self._get_connection()
            try:
                conn.executemany(sql, values)
                conn.commit()
                self._invalidate_trend_rows({row[0] for row in values})
                return len(values)
            except Exception as e:
                logging.error(f"Error storing lightweight match rows ({len(values)}): {e}")
                conn.rollback()
                return 0
            finally:
                conn.close()

    def get_known_light_match_ids(self, puuid: str, match_ids: List[str]) -> set:
        """Which of ``match_ids`` already have a lightweight row for ``puuid``."""
        if not match_ids:
            return set()
        with self._lock:
            conn = self._get_connection()
            try:
                placeholders = ', '.join('?' for _ in match_ids)
                rows = conn.execute(
                    f"SELECT match_id FROM player_match_light "
                    f"WHERE puuid = ? AND match_id IN ({placeholders})",
                    [puuid] + list(match_ids)
                ).fetchall()
                return {r['match_id'] for r in rows}
            except Exception as e:
                logging.error(f"Error checking lightweight match rows for {puuid}: {e}")
                return set()
            finally:
                conn.close()

    def count_player_match_light(self, puuid: str) -> int:
        """Number of lightweight rows stored for ``puuid``."""
        with self._lock:
            conn = self._get_connection()
            try:
                row = conn.execute(
                    "SELECT COUNT(*) AS n FROM player_match_light WHERE puuid = ?",
                    (puuid,)).fetchone()
                return row['n'] if row else 0
            except Exception as e:
                logging.error(f"Error counting lightweight match rows for {puuid}: {e}")
                return 0
            finally:
                conn.close()

    def get_trend_tracked_accounts(self) -> List[Dict[str, Any]]:
        """Linked accounts that already have trend history (their owner has
        opened trends at least once, or the tracker recorded their games)."""
        with self._lock:
            conn = self._get_connection()
            try:
                rows = conn.execute("""
                    SELECT a.username, a.tag, a.puuid
                    FROM valorant_accounts a
                    WHERE a.puuid IS NOT NULL
                      AND EXISTS (SELECT 1 FROM player_match_light l WHERE l.puuid = a.puuid)
                    GROUP BY a.puuid
                """).fetchall()
                return [dict(r) for r in rows]
            except Exception as e:
                logging.error(f"Error getting trend-tracked accounts: {e}")
                return []
            finally:
                conn.close()

    def _invalidate_trend_rows(self, puuids) -> None:
        # Called under the DB lock after a successful commit. An evicted or
        # unseen account gets a fresh generation when its rows are next read.
        for puuid in puuids:
            if puuid in self._trend_cache:
                self._trend_cache[puuid] = (object(), None)

    def get_practice_coverage(self, puuid: str) -> Optional[Dict[str, Any]]:
        """Latest successfully observed practice-history interval for an account."""
        with self._lock:
            conn = self._get_connection()
            try:
                row = conn.execute(
                    "SELECT since, through FROM practice_coverage WHERE puuid = ? "
                    "ORDER BY through DESC LIMIT 1", (puuid,)).fetchone()
                return dict(row) if row else None
            finally:
                conn.close()

    def record_practice_coverage(self, puuid: str, through: datetime, bridge: bool,
                                 since: Optional[datetime] = None) -> None:
        """Extend continuous coverage, or start a new interval after a gap.

        A new interval starts at ``since`` when the fetch proved history back
        to then (the oldest practice game it returned), else at ``through``.
        """
        with self._lock:
            previous = self.get_practice_coverage(puuid) if bridge else None
            if previous:
                since = previous['since']
            else:
                since = min(since or through, through).isoformat()
            conn = self._get_connection()
            try:
                conn.execute("INSERT OR REPLACE INTO practice_coverage VALUES (?, ?, ?)",
                             (puuid, since, through.isoformat()))
                conn.commit()
                self._invalidate_trend_rows([puuid])
            finally:
                conn.close()

    def get_trend_rows(self, puuids: List[str], since: str = None) -> List[Dict[str, Any]]:
        """Per-match rows for trend charts across one player's accounts.

        Every row carries the lightweight scoreboard line. Matches whose full
        details were processed also carry the round-analysis columns from
        ``player_match_stats`` with ``has_rich`` = 1; those columns are NULL (and
        ``has_rich`` 0) otherwise, so callers must gate on ``has_rich`` rather
        than read a 0 as a measurement. The attack/defense split is gated the
        same way by ``has_sides``. Oldest first. ``since`` is an ISO
        timestamp lower bound, compared lexically as in SQLite. The list can
        be changed by the caller and its shared rows are read-only.
        """
        puuids = sorted({p for p in puuids if p})
        if not puuids:
            return []
        with self._lock:
            try:
                missing = [p for p in puuids if self._trend_cache.get(p, (None, None))[1] is None]
                fresh = self._read_trend_rows(missing) if missing else {}
                histories, generations = [], []
                for puuid in puuids:
                    generation, history = self._trend_cache.get(puuid, (None, None))
                    if history is None:
                        generation = generation or object()
                        rows = fresh[puuid]
                        history = (rows, TrendRows.date_index(rows))
                        self._trend_cache[puuid] = (generation, history)
                    self._trend_cache.move_to_end(puuid)
                    histories.append(history)
                    generations.append(generation)
                if missing and len(self._trend_cache) > self._MAX_TREND_PLAYERS:
                    # With fewer than there are linked accounts, reading them in
                    # turn would push each one out before it is needed again.
                    room = max(self._MAX_TREND_PLAYERS, len(self.get_linked_puuids()))
                    while len(self._trend_cache) > room:
                        self._trend_cache.popitem(last=False)
                if len(histories) == 1 and not since:
                    rows, dated = histories[0]
                    return TrendRows(rows, tuple(generations), dated)
                rows = merge(*(rows for rows, _ in histories), key=itemgetter('started_at'))
                if since:
                    rows = (row for row in rows if row['started_at'] >= since)
                rows = list(rows)
                return TrendRows(rows, tuple(generations), TrendRows.date_index(rows))
            except Exception as e:
                logging.error(f"Error getting trend rows: {e}")
                return []

    def is_analysed(self, puuid: str, match_id: str) -> bool:
        """Whether a player's match has all of its round analysis, or needs none."""
        with self._lock:
            rows = self._read_trend_rows([puuid], match_id)[puuid]
        return not any(map(needs_analysis, rows))

    def _read_trend_rows(self, puuids, match_id=None):
        conn = self._get_connection()
        try:
            placeholders = ', '.join('?' for _ in puuids)
            groups = {puuid: [] for puuid in puuids}
            cursor = conn.execute(f"""
                    SELECT l.puuid, l.match_id, l.mode, l.map, l.agent, l.started_at,
                           l.kills, l.deaths, l.assists, l.score,
                           l.headshots, l.bodyshots, l.legshots,
                           l.damage_made, l.damage_received, l.won, l.rounds_played, l.team,
                           CASE WHEN s.match_id IS NULL THEN 0 ELSE 1 END AS has_rich,
                           s.kast_rounds AS kast_rounds,
                           s.first_bloods AS first_bloods,
                           s.first_deaths AS first_deaths,
                           s.rounds_survived AS rounds_survived,
                           s.multikills_2k AS multikills_2k,
                           s.multikills_3k AS multikills_3k,
                           s.multikills_4k AS multikills_4k,
                           s.multikills_5k AS multikills_5k,
                           s.pistol_rounds_won AS pistol_rounds_won,
                           s.pistol_rounds_played AS pistol_rounds_played,
                           s.extra AS extra_json,
                           EXISTS (SELECT 1 FROM practice_coverage c
                                   WHERE c.puuid = l.puuid
                                     AND julianday(l.started_at) >= julianday(c.since) + 2.0/24
                                     AND julianday(l.started_at) <= julianday(c.through))
                               AS practice_covered
                    FROM player_match_light l
                    LEFT JOIN player_match_stats s
                           ON s.puuid = l.puuid AND s.match_id = l.match_id
                    WHERE l.puuid IN ({placeholders}) {'AND l.match_id = ?' if match_id else ''}
                    ORDER BY l.started_at ASC
                """, [*puuids, match_id] if match_id else puuids)
            columns = [column[0] for column in cursor.description]
            for row in cursor:
                result = dict(zip(columns, row))
                groups[result['puuid']].append(self._trend_row(result))
            return groups
        finally:
            conn.close()

    # Attack/defense counters kept in player_match_stats.extra
    _SIDE_FIELDS = ('atk_rounds', 'atk_wins', 'atk_kills', 'atk_deaths',
                    'def_rounds', 'def_wins', 'def_kills', 'def_deaths')

    def _trend_row(self, result: Dict[str, Any]) -> Mapping[str, Any]:
        """Flatten one trend query row, lifting the side split out of ``extra``.

        ``has_sides`` requires current, valid analysis and inferred side rounds.
        Unknown sides and old or unavailable analysis never certify zeros.
        """
        extra = {}
        extra_json = result.pop('extra_json', None)
        if extra_json:
            try:
                extra = json.loads(extra_json) or {}
            except (TypeError, ValueError):
                pass
        result['analysis_version'] = extra.get('analysis_version', 0)
        result['observed_rounds'] = extra.get('observed_rounds', 0)
        # Analysis once counted the rounds Henrik makes up after a surrender.
        # The scoreboard leaves them out, which tells the games to do again.
        made_up = (not extra.get('only_played_rounds')
                   and result['observed_rounds'] > (result['rounds_played'] or math.inf))
        result['analysis_valid'] = bool(extra.get('analysis_valid')) and not made_up
        result['has_rich'] = int(result['analysis_version'] == ANALYSIS_VERSION
                                 and result['analysis_valid'])
        result['has_sides'] = int(result['has_rich'] and extra.get('sides_analysed', False)
                                  and bool(extra.get('atk_rounds') or extra.get('def_rounds')))
        if not result['has_rich']:
            for field in ('kast_rounds', 'first_bloods', 'first_deaths', 'rounds_survived',
                          'multikills_2k', 'multikills_3k', 'multikills_4k', 'multikills_5k',
                          'pistol_rounds_won', 'pistol_rounds_played'):
                result[field] = None
        for field in self._SIDE_FIELDS:
            result[field] = extra.get(field) if result['has_sides'] else None
        result['_started_at_utc'] = parse_started_at(result['started_at'])
        return MappingProxyType(result)

    # --- Analysis of past games (see match_backfill) -------------------------

    def _games_to_have_analysed(self, puuids: List[str], limit: int,
                                blocked: set) -> List[Mapping[str, Any]]:
        """One player's newest competitive games, passing over those that
        can't be analysed."""
        games = []
        for row in reversed(self.get_trend_rows(puuids)):
            if len(games) == limit:
                break
            if (row['mode'] == 'competitive' and row['rounds_played']
                    and not (needs_analysis(row) and row['match_id'] in blocked)):
                games.append(row)
        return games

    def get_analysis_progress(self, puuids: List[str],
                              limit: int = ANALYSED_GAMES) -> AnalysisProgress:
        """How complete the round stats behind a player's newest ``limit``
        competitive games are, across all their accounts.

        Games Henrik no longer has are passed over for older ones, so nothing
        ``waiting`` means there is no more to come than ``analysed``.
        """
        games = self._games_to_have_analysed(puuids, limit, match_failures.blocked(self))
        waiting = sum(needs_analysis(row) for row in games)
        return AnalysisProgress(len(games) - waiting, waiting)

    def get_matches_to_analyse(self, limit: int = ANALYSED_GAMES) -> List[str]:
        """Ids of the matches still missing from any linked player's newest
        ``limit`` competitive games, newest first."""
        accounts = {}
        for account in self.get_linked_accounts(list(self.get_linked_puuids())):
            accounts.setdefault(account['discord_id'], []).append(account['puuid'])
        blocked = match_failures.blocked(self)
        missing = {row['match_id']: row['_started_at_utc']
                   for puuids in accounts.values()
                   for row in self._games_to_have_analysed(puuids, limit, blocked)
                   if needs_analysis(row)}
        return sorted(missing, key=missing.get, reverse=True)

    # --- Stacks (stat insights across several players) ----------------------

    def get_or_create_stack_id(self, member_ids: List[int]) -> int:
        """The short id of the stack made of ``member_ids``, creating it first
        if this exact set of members has never been analysed.

        Member order does not matter: the stored form is the sorted
        comma-joined ids, so the same stack always gets the same id and old
        cards keep pointing at the same members.
        """
        members = ','.join(str(m) for m in sorted({int(m) for m in member_ids}))
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            conn = self._get_connection()
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO insight_stacks (members, created_at) "
                    "VALUES (?, ?)", (members, now))
                conn.commit()
                row = conn.execute(
                    "SELECT id FROM insight_stacks WHERE members = ?",
                    (members,)).fetchone()
                return int(row['id'])
            finally:
                conn.close()

    def get_stack_members(self, stack_id: int) -> List[int]:
        """Discord ids of a stack's members, sorted; [] for an unknown id."""
        with self._lock:
            conn = self._get_connection()
            try:
                row = conn.execute(
                    "SELECT members FROM insight_stacks WHERE id = ?",
                    (int(stack_id),)).fetchone()
                if not row or not row['members']:
                    return []
                return [int(m) for m in row['members'].split(',') if m]
            except Exception as e:
                logging.error(f"Error getting stack members for {stack_id}: {e}")
                return []
            finally:
                conn.close()

    def get_linked_accounts(self, puuids: List[str]) -> List[Dict[str, Any]]:
        """Who linked these PUUIDs: discord_id, username, tag and puuid, oldest link first."""
        if not puuids:
            return []
        with self._lock:
            conn = self._get_connection()
            try:
                marks = ','.join('?' * len(puuids))
                rows = conn.execute(
                    f"SELECT discord_id, username, tag, puuid FROM valorant_accounts "
                    f"WHERE puuid IN ({marks}) ORDER BY id", list(puuids)).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def get_linked_puuids(self) -> set:
        """All real (non-placeholder) PUUIDs linked to any Discord user.

        Used to orient match visualisations from the squad's perspective.
        ``manual_`` PUUIDs come from /shootymanuallink and aren't real Riot ids,
        so they can't appear in match data and are excluded.
        """
        with self._lock:
            conn = self._get_connection()
            try:
                rows = conn.execute(
                    "SELECT DISTINCT puuid FROM valorant_accounts WHERE puuid IS NOT NULL"
                ).fetchall()
                return {r['puuid'] for r in rows
                        if r['puuid'] and not str(r['puuid']).startswith('manual_')}
            except Exception as e:
                logging.error(f"Error getting linked puuids: {e}")
                return set()
            finally:
                conn.close()

    def get_stored_account(self, username: str = None, tag: str = None, puuid: str = None) -> Optional[Dict[str, Any]]:
        """Get stored account data if it exists"""
        with self._lock:
            conn = self._get_connection()
            try:
                now = datetime.now(timezone.utc).isoformat()
                
                if puuid:
                    account_key = puuid
                    row = conn.execute("""
                        SELECT account_data FROM henrik_accounts WHERE account_key = ?
                    """, (account_key,)).fetchone()
                elif username and tag:
                    account_key = f"{username}_{tag}"
                    row = conn.execute("""
                        SELECT account_data FROM henrik_accounts WHERE account_key = ?
                    """, (account_key,)).fetchone()
                else:
                    return None
                
                if row:
                    # Update last_accessed
                    conn.execute("""
                        UPDATE henrik_accounts SET last_accessed = ? WHERE account_key = ?
                    """, (now, account_key))
                    conn.commit()
                    
                    return json.loads(row['account_data'])
                return None
            
            except Exception as e:
                logging.error(f"Error getting stored account: {e}")
                return None
            finally:
                conn.close()
    
    def store_account(self, account_data: Dict[str, Any], username: str = None, tag: str = None, puuid: str = None) -> bool:
        """Store account data permanently"""
        with self._lock:
            conn = self._get_connection()
            try:
                now = datetime.now(timezone.utc).isoformat()
                account_json = json.dumps(account_data)
                data_size = len(account_json.encode('utf-8'))
                
                # Create storage entries for both username_tag and puuid if available
                account_puuid = account_data.get('puuid') or puuid
                account_username = account_data.get('name') or username
                account_tag = account_data.get('tag') or tag
                
                # Store by username_tag
                if account_username and account_tag:
                    account_key = f"{account_username}_{account_tag}"
                    conn.execute("""
                        INSERT OR REPLACE INTO henrik_accounts 
                        (account_key, username, tag, puuid, account_data, stored_at, last_accessed, data_size)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, (account_key, account_username, account_tag, account_puuid, account_json, now, now, data_size))
                
                # Store by puuid
                if account_puuid and account_puuid != f"{account_username}_{account_tag}":
                    account_key = account_puuid
                    conn.execute("""
                        INSERT OR REPLACE INTO henrik_accounts 
                        (account_key, username, tag, puuid, account_data, stored_at, last_accessed, data_size)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """, (account_key, account_username, account_tag, account_puuid, account_json, now, now, data_size))
                
                conn.commit()
                
                # Check if we need size-based cleanup
                self._check_and_cleanup_accounts(conn)
                
                return True
            
            except Exception as e:
                logging.error(f"Error storing account data: {e}")
                conn.rollback()
                return False
            finally:
                conn.close()
    
    def _check_and_cleanup_matches(self, conn, max_size_mb: int = 50) -> None:
        """Clean up old match data if storage exceeds size limit"""
        try:
            # Check total size
            size_row = conn.execute("SELECT SUM(data_size) as total_size FROM henrik_matches").fetchone()
            total_size_mb = (size_row['total_size'] or 0) / (1024 * 1024)
            
            if total_size_mb > max_size_mb:
                # Delete oldest accessed entries until we're under the limit
                deleted = conn.execute("""
                    DELETE FROM henrik_matches WHERE match_id IN (
                        SELECT match_id FROM henrik_matches
                        ORDER BY last_accessed ASC
                        LIMIT (SELECT COUNT(*) / 4 FROM henrik_matches)
                    )
                """).rowcount

                if deleted > 0:
                    logging.info(f"Cleaned up {deleted} old match entries (size limit exceeded)")
                    conn.commit()
                    
        except Exception as e:
            logging.error(f"Error during match cleanup: {e}")
    
    def _check_and_cleanup_player_stats(self, conn, max_size_mb: int = 20) -> None:
        """Clean up old player stats if storage exceeds size limit"""
        try:
            size_row = conn.execute("SELECT SUM(data_size) as total_size FROM henrik_player_stats").fetchone()
            total_size_mb = (size_row['total_size'] or 0) / (1024 * 1024)
            
            if total_size_mb > max_size_mb:
                deleted = conn.execute("""
                    DELETE FROM henrik_player_stats WHERE stats_key IN (
                        SELECT stats_key FROM henrik_player_stats
                        ORDER BY last_accessed ASC
                        LIMIT (SELECT COUNT(*) / 4 FROM henrik_player_stats)
                    )
                """).rowcount

                if deleted > 0:
                    logging.info(f"Cleaned up {deleted} old player stats entries (size limit exceeded)")
                    conn.commit()
                    
        except Exception as e:
            logging.error(f"Error during player stats cleanup: {e}")
    
    def _check_and_cleanup_accounts(self, conn, max_size_mb: int = 5) -> None:
        """Clean up old account data if storage exceeds size limit"""
        try:
            size_row = conn.execute("SELECT SUM(data_size) as total_size FROM henrik_accounts").fetchone()
            total_size_mb = (size_row['total_size'] or 0) / (1024 * 1024)
            
            if total_size_mb > max_size_mb:
                deleted = conn.execute("""
                    DELETE FROM henrik_accounts WHERE account_key IN (
                        SELECT account_key FROM henrik_accounts
                        ORDER BY last_accessed ASC
                        LIMIT (SELECT COUNT(*) / 4 FROM henrik_accounts)
                    )
                """).rowcount

                if deleted > 0:
                    logging.info(f"Cleaned up {deleted} old account entries (size limit exceeded)")
                    conn.commit()
                    
        except Exception as e:
            logging.error(f"Error during account cleanup: {e}")
    
    def get_henrik_storage_stats(self) -> Dict[str, Any]:
        """Get Henrik storage statistics"""
        with self._lock:
            conn = self._get_connection()
            try:
                stats = {}
                
                # Get counts and sizes for each table
                for table, name in [('henrik_matches', 'matches'), 
                                   ('henrik_player_stats', 'player_stats'), 
                                   ('henrik_accounts', 'accounts')]:
                    row = conn.execute(f"""
                        SELECT COUNT(*) as count, SUM(data_size) as total_size 
                        FROM {table}
                    """).fetchone()
                    
                    stats[f'stored_{name}'] = row['count']
                    stats[f'{name}_size_mb'] = (row['total_size'] or 0) / (1024 * 1024)
                
                return stats
            
            except Exception as e:
                logging.error(f"Error getting Henrik storage stats: {e}")
                return {}
            finally:
                conn.close()
    
    def clear_all_henrik_storage(self) -> bool:
        """Clear all Henrik storage data"""
        with self._lock:
            conn = self._get_connection()
            try:
                conn.execute("DELETE FROM henrik_matches")
                conn.execute("DELETE FROM henrik_player_stats")
                conn.execute("DELETE FROM henrik_accounts")
                
                conn.commit()
                logging.info("All Henrik storage cleared")
                return True
            
            except Exception as e:
                logging.error(f"Error clearing Henrik storage: {e}")
                conn.rollback()
                return False
            finally:
                conn.close()
    
    # Match tracker state persistence methods
    def save_match_tracker_state(self, user_id: int, server_id: int, tracking_data: Dict[str, Any]) -> bool:
        """Save match tracker state for a user in a server"""
        with self._lock:
            conn = self._get_connection()
            try:
                now = datetime.now(timezone.utc).isoformat()
                tracking_json = json.dumps(tracking_data)
                
                conn.execute("""
                    INSERT INTO match_tracker_state (user_id, server_id, tracking_data, last_updated)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(user_id, server_id) DO UPDATE SET
                        tracking_data = ?,
                        last_updated = ?
                """, (user_id, server_id, tracking_json, now, tracking_json, now))
                
                conn.commit()
                return True
            
            except Exception as e:
                logging.error(f"Error saving match tracker state for user {user_id}: {e}")
                conn.rollback()
                return False
            finally:
                conn.close()
    
    def get_match_tracker_state(self, user_id: int, server_id: int) -> Optional[Dict[str, Any]]:
        """Get match tracker state for a user in a server"""
        with self._lock:
            conn = self._get_connection()
            try:
                row = conn.execute("""
                    SELECT tracking_data FROM match_tracker_state 
                    WHERE user_id = ? AND server_id = ?
                """, (user_id, server_id)).fetchone()
                
                if row:
                    return json.loads(row['tracking_data'])
                return None
            
            except Exception as e:
                logging.error(f"Error getting match tracker state for user {user_id}: {e}")
                return None
            finally:
                conn.close()
    
    def get_all_tracked_users(self, server_id: int) -> Dict[int, Dict[str, Any]]:
        """Get all tracked users for a server"""
        with self._lock:
            conn = self._get_connection()
            try:
                rows = conn.execute("""
                    SELECT user_id, tracking_data FROM match_tracker_state 
                    WHERE server_id = ?
                """, (server_id,)).fetchall()
                
                tracked_users = {}
                for row in rows:
                    tracked_users[row['user_id']] = json.loads(row['tracking_data'])
                
                return tracked_users
            
            except Exception as e:
                logging.error(f"Error getting all tracked users for server {server_id}: {e}")
                return {}
            finally:
                conn.close()
    
    def save_stack_state(self, channel_id: int, has_played: bool = False, 
                        last_activity: Optional[datetime] = None, participant_count: int = 0) -> bool:
        """Save stack state for a channel"""
        with self._lock:
            conn = self._get_connection()
            try:
                now = datetime.now(timezone.utc).isoformat()
                last_activity_str = last_activity.isoformat() if last_activity else None
                
                conn.execute("""
                    INSERT INTO stack_state (channel_id, has_played, last_activity, participant_count, last_updated)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(channel_id) DO UPDATE SET
                        has_played = ?,
                        last_activity = COALESCE(?, last_activity),
                        participant_count = ?,
                        last_updated = ?
                """, (channel_id, has_played, last_activity_str, participant_count, now,
                      has_played, last_activity_str, participant_count, now))
                
                conn.commit()
                return True
            
            except Exception as e:
                logging.error(f"Error saving stack state for channel {channel_id}: {e}")
                conn.rollback()
                return False
            finally:
                conn.close()
    
    def get_stack_state(self, channel_id: int) -> Optional[Dict[str, Any]]:
        """Get stack state for a channel"""
        with self._lock:
            conn = self._get_connection()
            try:
                row = conn.execute("""
                    SELECT has_played, last_activity, participant_count, last_updated 
                    FROM stack_state WHERE channel_id = ?
                """, (channel_id,)).fetchone()
                
                if row:
                    last_activity = None
                    if row['last_activity']:
                        last_activity = datetime.fromisoformat(row['last_activity'])
                    
                    return {
                        'has_played': bool(row['has_played']),
                        'last_activity': last_activity,
                        'participant_count': row['participant_count'],
                        'last_updated': row['last_updated']
                    }
                return None
            
            except Exception as e:
                logging.error(f"Error getting stack state for channel {channel_id}: {e}")
                return None
            finally:
                conn.close()
    
    def get_all_stack_states(self) -> Dict[int, Dict[str, Any]]:
        """Get all stack states"""
        with self._lock:
            conn = self._get_connection()
            try:
                rows = conn.execute("""
                    SELECT channel_id, has_played, last_activity, participant_count, last_updated 
                    FROM stack_state
                """).fetchall()
                
                stack_states = {}
                for row in rows:
                    last_activity = None
                    if row['last_activity']:
                        last_activity = datetime.fromisoformat(row['last_activity'])
                    
                    stack_states[row['channel_id']] = {
                        'has_played': bool(row['has_played']),
                        'last_activity': last_activity,
                        'participant_count': row['participant_count'],
                        'last_updated': row['last_updated']
                    }
                
                return stack_states
            
            except Exception as e:
                logging.error(f"Error getting all stack states: {e}")
                return {}
            finally:
                conn.close()
    
    def remove_match_tracker_state(self, user_id: int, server_id: int) -> bool:
        """Remove match tracker state for a user in a server"""
        with self._lock:
            conn = self._get_connection()
            try:
                conn.execute("""
                    DELETE FROM match_tracker_state 
                    WHERE user_id = ? AND server_id = ?
                """, (user_id, server_id))
                
                conn.commit()
                return True
            
            except Exception as e:
                logging.error(f"Error removing match tracker state for user {user_id}: {e}")
                conn.rollback()
                return False
            finally:
                conn.close()
    
    def remove_stack_state(self, channel_id: int) -> bool:
        """Remove stack state for a channel"""
        with self._lock:
            conn = self._get_connection()
            try:
                conn.execute("DELETE FROM stack_state WHERE channel_id = ?", (channel_id,))
                conn.commit()
                return True
            
            except Exception as e:
                logging.error(f"Error removing stack state for channel {channel_id}: {e}")
                conn.rollback()
                return False
            finally:
                conn.close()
    
    def cleanup_old_tracker_state(self, days: int = 30) -> int:
        """Clean up old match tracker state data"""
        with self._lock:
            conn = self._get_connection()
            try:
                cutoff_date = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
                
                # Remove old tracker states
                tracker_deleted = conn.execute("""
                    DELETE FROM match_tracker_state WHERE last_updated < ?
                """, (cutoff_date,)).rowcount
                
                # Remove old stack states  
                stack_deleted = conn.execute("""
                    DELETE FROM stack_state WHERE last_updated < ?
                """, (cutoff_date,)).rowcount
                
                conn.commit()
                
                total_deleted = tracker_deleted + stack_deleted
                if total_deleted > 0:
                    logging.info(f"Cleaned up {total_deleted} old tracker state entries (older than {days} days)")
                
                return total_deleted
            
            except Exception as e:
                logging.error(f"Error cleaning up old tracker state: {e}")
                conn.rollback()
                return 0
            finally:
                conn.close()


# Global database manager instance
database_manager = DatabaseManager()
