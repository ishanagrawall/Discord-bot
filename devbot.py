# =============================
# ProjectC Discord Music Bot
# Complete Version with Google Drive Backup
# =============================
# REQUIREMENTS:
# Python 3.10+
# pip install -U discord.py[voice] yt-dlp PyNaCl spotipy python-dotenv
# pip install google-auth google-auth-oauthlib google-auth-httplib2 google-api-python-client
# FFmpeg must be installed and in PATH
# =============================
import os
import spotipy
from spotipy.oauth2 import SpotifyClientCredentials
import discord
from discord.ext import commands, tasks
import asyncio
import yt_dlp
import sqlite3
from collections import deque
from datetime import datetime
from dotenv import load_dotenv
import random
import shutil
from pathlib import Path

# =============================
# LOAD OPUS LIBRARY
# =============================
if not discord.opus.is_loaded():
    # Try different opus library names
    opus_libs = [
        'libopus.so.0',
        'libopus.so',
        'libopus-0.dll',
        'libopus.dll',
        'opus.dll'
    ]
    
    for opus_lib in opus_libs:
        try:
            discord.opus.load_opus(opus_lib)
            print(f"✅ Loaded Opus: {opus_lib}")
            break
        except:
            continue
    
    if not discord.opus.is_loaded():
        print("❌ Could not load Opus library - voice will not work!")
        print("   The host needs to install: libopus0 or libopus-dev")
else:
    print("✅ Opus library already loaded")

# Google Drive imports
try:
    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload
    import io
    GDRIVE_AVAILABLE = True
except ImportError:
    GDRIVE_AVAILABLE = False
    print("⚠️ Google Drive libraries not installed. Backup feature disabled.")
    print("   Install with: pip install google-auth google-auth-oauthlib google-auth-httplib2 google-api-python-client")

# =============================
# CONFIG
# =============================
load_dotenv()

# For hosting services that don't support .env files, hardcode your values here:
TOKEN = "{discord token here}"
PREFIX = ".c "
DB_FILE = "playlists.db"
DISCONNECT_TIMEOUT = 90

# Spotify Config
SPOTIFY_CLIENT_ID = "{spotify client id token here}"
SPOTIFY_CLIENT_SECRET = "{spotify client secret here}"


# Google Drive Config
GDRIVE_CREDENTIALS_DICT = "{ json content here; gdrive credentials here}"

GDRIVE_FOLDER_ID =  "{google foler id here}"
BACKUP_INTERVAL_HOURS = 6  # Backup every 6 hours

# =============================
# INTENTS & BOT
# =============================
intents = discord.Intents.default()
intents.message_content = True
intents.voice_states = True
intents.guilds = True

bot = commands.Bot(command_prefix=PREFIX, intents=intents, help_command=None)

# =============================
# DATABASE SETUP
# =============================
conn = None
cursor = None

def init_database():
    global conn, cursor
    conn = sqlite3.connect(DB_FILE)
    cursor = conn.cursor()
    
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS playlists (
        playlist_id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT,
        name TEXT,
        created_at TEXT,
        UNIQUE(user_id, name)
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS playlist_tracks (
        track_id INTEGER PRIMARY KEY AUTOINCREMENT,
        playlist_id INTEGER,
        title TEXT,
        url TEXT,
        duration INTEGER,
        platform TEXT
    )
    """)
    conn.commit()

# Initialize database
init_database()

# =============================
# GOOGLE DRIVE BACKUP SYSTEM
# =============================
class GoogleDriveBackup:
    def __init__(self):
        self.service = None
        self.enabled = False
        self.setup()
    
    def setup(self):
        """Initialize Google Drive service"""
        if not GDRIVE_AVAILABLE:
            print("⚠️ Google Drive backup disabled - missing libraries")
            return
        
        # Try to use dictionary credentials first (for hosting without file access)
        if GDRIVE_CREDENTIALS_DICT and GDRIVE_CREDENTIALS_DICT.get("type") == "service_account":
            try:
                credentials = service_account.Credentials.from_service_account_info(
                    GDRIVE_CREDENTIALS_DICT,
                    scopes=['https://www.googleapis.com/auth/drive.file']
                )
                self.service = build('drive', 'v3', credentials=credentials)
                self.enabled = True
                print("✅ Google Drive backup enabled (using hardcoded credentials)")
                
                if not GDRIVE_FOLDER_ID or GDRIVE_FOLDER_ID == "YOUR_FOLDER_ID_HERE":
                    print("⚠️ Google Drive backup disabled - GDRIVE_FOLDER_ID not set")
                    self.enabled = False
                return
            except Exception as e:
                print(f"❌ Failed to initialize Google Drive with dict credentials: {e}")
        
        # Fallback to file-based credentials
        if not GDRIVE_CREDENTIALS_FILE or not os.path.exists(GDRIVE_CREDENTIALS_FILE):
            print("⚠️ Google Drive backup disabled - No credentials found")
            print("   Either set GDRIVE_CREDENTIALS_DICT or GDRIVE_CREDENTIALS_FILE")
            return
        
        if not GDRIVE_FOLDER_ID or GDRIVE_FOLDER_ID == "YOUR_FOLDER_ID_HERE":
            print("⚠️ Google Drive backup disabled - GDRIVE_FOLDER_ID not set")
            return
        
        try:
            credentials = service_account.Credentials.from_service_account_file(
                GDRIVE_CREDENTIALS_FILE,
                scopes=['https://www.googleapis.com/auth/drive.file']
            )
            self.service = build('drive', 'v3', credentials=credentials)
            self.enabled = True
            print("✅ Google Drive backup enabled (using credentials file)")
        except Exception as e:
            print(f"❌ Failed to initialize Google Drive: {e}")
            self.enabled = False
    
    def upload_backup(self, file_path):
        """Upload database backup to Google Drive"""
        if not self.enabled:
            return False
        
        try:
            # Check if backup already exists
            file_name = f"playlists_backup_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.db"
            
            file_metadata = {
                'name': file_name,
                'parents': [GDRIVE_FOLDER_ID]
            }
            
            media = MediaFileUpload(file_path, mimetype='application/x-sqlite3')
            
            file = self.service.files().create(
                body=file_metadata,
                media_body=media,
                fields='id, name'
            ).execute()
            
            print(f"✅ Backup uploaded to Google Drive: {file.get('name')} (ID: {file.get('id')})")
            
            # Keep only last 10 backups
            self.cleanup_old_backups()
            
            return True
        except Exception as e:
            print(f"❌ Failed to upload backup: {e}")
            return False
    
    def download_latest_backup(self, output_path):
        """Download the latest backup from Google Drive"""
        if not self.enabled:
            return False
        
        try:
            # List all backup files in the folder
            results = self.service.files().list(
                q=f"'{GDRIVE_FOLDER_ID}' in parents and name contains 'playlists_backup' and trashed=false",
                orderBy='createdTime desc',
                pageSize=1,
                fields="files(id, name)"
            ).execute()
            
            files = results.get('files', [])
            
            if not files:
                print("⚠️ No backups found in Google Drive")
                return False
            
            file_id = files[0]['id']
            file_name = files[0]['name']
            
            request = self.service.files().get_media(fileId=file_id)
            fh = io.BytesIO()
            downloader = MediaIoBaseDownload(fh, request)
            
            done = False
            while not done:
                status, done = downloader.next_chunk()
            
            # Write to file
            with open(output_path, 'wb') as f:
                f.write(fh.getvalue())
            
            print(f"✅ Restored backup from Google Drive: {file_name}")
            return True
        except Exception as e:
            print(f"❌ Failed to download backup: {e}")
            return False
    
    def cleanup_old_backups(self, keep_last=10):
        """Delete old backups, keep only the most recent ones"""
        if not self.enabled:
            return
        
        try:
            results = self.service.files().list(
                q=f"'{GDRIVE_FOLDER_ID}' in parents and name contains 'playlists_backup' and trashed=false",
                orderBy='createdTime desc',
                fields="files(id, name, createdTime)"
            ).execute()
            
            files = results.get('files', [])
            
            # Delete files beyond the keep_last limit
            for file in files[keep_last:]:
                self.service.files().delete(fileId=file['id']).execute()
                print(f"🗑️ Deleted old backup: {file['name']}")
        except Exception as e:
            print(f"⚠️ Failed to cleanup old backups: {e}")

# Initialize Google Drive backup
gdrive_backup = GoogleDriveBackup()

# =============================
# BACKUP TASKS
# =============================
@tasks.loop(hours=BACKUP_INTERVAL_HOURS)
async def auto_backup_task():
    """Automatically backup database to Google Drive"""
    if not gdrive_backup.enabled:
        return
    
    try:
        # Create a temporary backup
        backup_file = f"{DB_FILE}.backup"
        shutil.copy2(DB_FILE, backup_file)
        
        # Upload to Google Drive
        success = gdrive_backup.upload_backup(backup_file)
        
        # Clean up temporary file
        if os.path.exists(backup_file):
            os.remove(backup_file)
        
        if success:
            print(f"✅ Auto-backup completed at {datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')} UTC")
    except Exception as e:
        print(f"❌ Auto-backup failed: {e}")

@auto_backup_task.before_loop
async def before_auto_backup():
    """Wait for bot to be ready before starting backup loop"""
    await bot.wait_until_ready()

# =============================
# RESTORE DATABASE ON STARTUP
# =============================
def restore_database_if_needed():
    """Check if database exists, if not try to restore from Google Drive"""
    global conn, cursor
    
    if os.path.exists(DB_FILE) and os.path.getsize(DB_FILE) > 0:
        print(f"✅ Database found: {DB_FILE}")
        return
    
    print(f"⚠️ Database not found or empty: {DB_FILE}")
    
    if gdrive_backup.enabled:
        print("🔄 Attempting to restore from Google Drive...")
        if gdrive_backup.download_latest_backup(DB_FILE):
            print("✅ Database restored successfully!")
            # Reconnect to restored database
            conn = sqlite3.connect(DB_FILE)
            cursor = conn.cursor()
        else:
            print("⚠️ No backup found, starting with fresh database")
    else:
        print("⚠️ Google Drive backup not enabled, starting with fresh database")

# =============================
# SPOTIFY CLIENT
# =============================

sp = None
if SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET:
    sp = spotipy.Spotify(
        auth_manager=SpotifyClientCredentials(
            client_id=SPOTIFY_CLIENT_ID,
            client_secret=SPOTIFY_CLIENT_SECRET,
        )
    )
    print("✅ Spotify integration enabled")
else:
    print("⚠️ Spotify credentials not found — Spotify disabled")

# =============================
# YT-DLP & FFMPEG CONFIG
# =============================
YDL_OPTS = {
    "format": "bestaudio[ext=m4a]/bestaudio[ext=webm]/bestaudio/best",
    "quiet": True,
    "extract_flat": False,
    "no_warnings": True,
    "prefer_ffmpeg": True,
    "nocheckcertificate": True,
    "age_limit": None,
    "geo_bypass": True,
    "source_address": "0.0.0.0",
    "skip_unavailable_fragments": True,
    "cookiefile": "cookies.txt"
}

FFMPEG_OPTS = {
    "before_options": "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5",
    "options": "-vn -bufsize 512k -ar 48000 -ac 2 -b:a 96k",  # Lower to 96k
}

# =============================
# MUSIC STATE
# =============================
class MusicState:
    def __init__(self):
        self.queue = deque()
        self.history = []
        self.current = None
        self.voice = None
        self.last_active = datetime.utcnow()
        self.loop = False
        self.loop_queue = False
        self.original_queue = []

music_states = {}
pending_atp = {}
pending_atmp = {}
pending_rfp = {}

def get_state(guild_id):
    if guild_id not in music_states:
        music_states[guild_id] = MusicState()
    return music_states[guild_id]

def is_spotify(url: str):
    return "open.spotify.com" in url

# =============================
# SPOTIFY EXTRACTION
# =============================
# async def extract_spotify_tracks(url):
#     tracks = []
#     try:
#         if "track" in url:
#             t = sp.track(url)
#             tracks.append({
#                 "title": f"{t['name']} {t['artists'][0]['name']}",
#                 "url": f"ytsearch:{t['name']} {t['artists'][0]['name']}",
#                 "duration": t["duration_ms"] // 1000,
#                 "platform": "spotify",
#             })
#         elif "playlist" in url:
#             results = sp.playlist_items(url, limit=100)
#             while results:
#                 for item in results["items"]:
#                     t = item.get("track")
#                     if not t:
#                         continue
#                     artist_name = t['artists'][0]['name'] if t.get('artists') else "Unknown Artist"
#                     tracks.append({
#                         "title": f"{t['name']} {artist_name}",
#                         "url": f"ytsearch:{t['name']} {artist_name}",
#                         "duration": t.get("duration_ms", 0) // 1000,
#                         "platform": "spotify",
#                     })
#                 if results["next"]:
#                     results = sp.next(results)
#                 else:
#                     break
#         elif "album" in url:
#             album = sp.album_tracks(url, limit=50)
#             album_info = sp.album(url)
#             while album:
#                 for t in album["items"]:
#                     if not t:
#                         continue
#                     artist_name = t['artists'][0]['name'] if t.get('artists') else album_info['artists'][0]['name']
#                     tracks.append({
#                         "title": f"{t['name']} {artist_name}",
#                         "url": f"ytsearch:{t['name']} {artist_name}",
#                         "duration": t.get("duration_ms", 0) // 1000,
#                         "platform": "spotify",
#                     })
#                 if album["next"]:
#                     album = sp.next(album)
#                 else:
#                     break
#     except Exception as e:
#         print(f"Spotify extraction error: {e}")
#         raise Exception(f"Failed to extract Spotify content: {str(e)}")
#     return tracks

# =============================
# TRACK EXTRACTION
# =============================
async def extract_tracks(query):
    if is_spotify(query):
        if not sp:
            raise Exception("Spotify is not configured. Please set SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET.")
        return await extract_spotify_tracks(query)

    if query.startswith("http"):
        tracks = []
        loop = asyncio.get_event_loop()
        def _extract():
            with yt_dlp.YoutubeDL(YDL_OPTS) as ydl:
                info = ydl.extract_info(query, download=False)
                if "entries" in info:
                    for e in info["entries"]:
                        if not e:
                            continue
                        tracks.append({
                            "title": e.get("title"),
                            "url": e.get("webpage_url") or e.get("url"),
                            "duration": e.get("duration", 0),
                            "platform": "youtube",
                        })
                else:
                    tracks.append({
                        "title": info.get("title"),
                        "url": info.get("webpage_url") or info.get("url"),
                        "duration": info.get("duration", 0),
                        "platform": "youtube",
                    })
        await loop.run_in_executor(None, _extract)
        return tracks

    tracks = []
    loop = asyncio.get_event_loop()
    def _search():
        with yt_dlp.YoutubeDL(YDL_OPTS) as ydl:
            info = ydl.extract_info(f"ytsearch1:{query}", download=False)
            if "entries" in info:
                info = info["entries"][0]
            tracks.append({
                "title": info.get("title"),
                "url": info.get("webpage_url") or info.get("url"),
                "duration": info.get("duration", 0),
                "platform": "youtube",
            })
    await loop.run_in_executor(None, _search)
    return tracks
async def extract_tracks(query):
    if is_spotify(query):
        if not sp:
            raise Exception("Spotify is not configured. Please set SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET.")
        return await extract_spotify_tracks(query)

    if query.startswith("http"):
        tracks = []
        loop = asyncio.get_event_loop()
        def _extract():
            try:
                with yt_dlp.YoutubeDL(YDL_OPTS) as ydl:
                    info = ydl.extract_info(query, download=False)
                    if "entries" in info:
                        for e in info["entries"]:
                            if not e:
                                continue
                            tracks.append({
                                "title": e.get("title", "Unknown"),
                                "url": e.get("webpage_url") or e.get("url"),
                                "duration": e.get("duration", 0),
                                "platform": "youtube",
                            })
                    else:
                        tracks.append({
                            "title": info.get("title", "Unknown"),
                            "url": info.get("webpage_url") or info.get("url"),
                            "duration": info.get("duration", 0),
                            "platform": "youtube",
                        })
            except Exception as e:
                print(f"❌ YT-DLP extraction error: {str(e)}")
                raise Exception(f"Failed to extract: {str(e)}")
        
        await loop.run_in_executor(None, _extract)
        return tracks

    # Search query handling...
    tracks = []
    loop = asyncio.get_event_loop()
    def _search():
        try:
            with yt_dlp.YoutubeDL(YDL_OPTS) as ydl:
                info = ydl.extract_info(f"ytsearch1:{query}", download=False)
                if "entries" in info and info["entries"]:
                    info = info["entries"][0]
                    tracks.append({
                        "title": info.get("title", "Unknown"),
                        "url": info.get("webpage_url") or info.get("url"),
                        "duration": info.get("duration", 0),
                        "platform": "youtube",
                    })
        except Exception as e:
            print(f"❌ YT-DLP search error: {str(e)}")
            raise Exception(f"Search failed: {str(e)}")
    
    await loop.run_in_executor(None, _search)
    return tracks
# =============================
# PLAYBACK
# =============================
async def play_next(guild):
    state = get_state(guild.id)
    if state.loop and state.current:
        track = state.current
    else:
        if not state.queue:
            if state.loop_queue and state.original_queue:
                state.queue = deque(state.original_queue.copy())
                track = state.queue.popleft()
                state.current = track
            else:
                state.current = None
                return
        else:
            track = state.queue.popleft()
            state.current = track

    state.last_active = datetime.utcnow()
    loop = asyncio.get_event_loop()

    def _get_audio():
        with yt_dlp.YoutubeDL(YDL_OPTS) as ydl:
            info = ydl.extract_info(track["url"], download=False)
            if "entries" in info:
                info = info["entries"][0]
            return info.get("url")

    audio_url = await loop.run_in_executor(None, _get_audio)
    source = discord.FFmpegPCMAudio(audio_url, **FFMPEG_OPTS)
    source = discord.PCMVolumeTransformer(source, volume=0.5)

    def after_play(error):
        if error:
            print(f"Player error: {error}")
        if not state.loop and state.current:
            state.history.append(state.current)
        coro = play_next(guild)
        asyncio.run_coroutine_threadsafe(coro, bot.loop)

    if state.voice and state.voice.is_connected():
        state.voice.play(source, after=after_play)

async def auto_disconnect(guild):
    await asyncio.sleep(DISCONNECT_TIMEOUT)
    state = get_state(guild.id)
    if state.voice and not state.queue and not state.voice.is_playing():
        await state.voice.disconnect()
        music_states.pop(guild.id, None)

# =============================
# EVENTS
# =============================
@bot.event
async def on_ready():
    print(f"✅ Logged in as {bot.user}")
    print(f"✅ Command prefix: '{PREFIX}'")
    print(f"✅ Servers: {len(bot.guilds)}")
    
    # Start auto-backup task
    if gdrive_backup.enabled and not auto_backup_task.is_running():
        auto_backup_task.start()
        print(f"✅ Auto-backup started (every {BACKUP_INTERVAL_HOURS} hours)")

@bot.event
async def on_message(message):
    if message.author.bot:
        return

    if message.author.id in pending_atp:
        try:
            idx = int(message.content) - 1
            playlists = pending_atp.pop(message.author.id)
            playlist_id = playlists[idx][0]
            state = get_state(message.guild.id)
            if not state.current:
                await message.channel.send("❌ No song currently playing.")
            else:
                t = state.current
                cursor.execute(
                    "INSERT INTO playlist_tracks (playlist_id,title,url,duration,platform) VALUES (?,?,?,?,?)",
                    (playlist_id, t["title"], t["url"], t["duration"], t["platform"]),
                )
                conn.commit()
                await message.channel.send(f"✅ Added **{t['title']}** to playlist.")
        except (ValueError, IndexError):
            pending_atp.pop(message.author.id, None)
            await message.channel.send("❌ Invalid playlist number.")
        except Exception as e:
            print(f"Error in atp: {e}")
    
    elif message.author.id in pending_atmp:
        workflow = pending_atmp[message.author.id]
        if workflow["step"] == "select_playlist":
            try:
                idx = int(message.content) - 1
                playlists = workflow["playlists"]
                playlist_id = playlists[idx][0]
                playlist_name = playlists[idx][1]
                pending_atmp[message.author.id] = {
                    "step": "add_song",
                    "playlist_id": playlist_id,
                    "playlist_name": playlist_name
                }
                await message.channel.send(
                    f"📋 Adding to playlist: **{playlist_name}**\n"
                    f"Now send the song URL or search query you want to add."
                )
            except (ValueError, IndexError):
                pending_atmp.pop(message.author.id, None)
                await message.channel.send("❌ Invalid playlist number.")
        elif workflow["step"] == "add_song":
            try:
                playlist_id = workflow["playlist_id"]
                playlist_name = workflow["playlist_name"]
                query = message.content
                await message.channel.send("🔍 Extracting track info...")
                tracks = await extract_tracks(query)
                if not tracks:
                    pending_atmp.pop(message.author.id, None)
                    await message.channel.send("❌ Could not find the song.")
                    return
                for t in tracks:
                    cursor.execute(
                        "INSERT INTO playlist_tracks (playlist_id,title,url,duration,platform) VALUES (?,?,?,?,?)",
                        (playlist_id, t["title"], t["url"], t["duration"], t["platform"]),
                    )
                conn.commit()
                pending_atmp.pop(message.author.id, None)
                if len(tracks) == 1:
                    await message.channel.send(f"✅ Added **{tracks[0]['title']}** to playlist **{playlist_name}**!")
                else:
                    await message.channel.send(f"✅ Added **{len(tracks)}** track(s) to playlist **{playlist_name}**!")
            except Exception as e:
                pending_atmp.pop(message.author.id, None)
                print(f"Error in atmp: {e}")
                await message.channel.send(f"❌ Error: {type(e).__name__}")
    
    elif message.author.id in pending_rfp:
        workflow = pending_rfp[message.author.id]
        if workflow["step"] == "select_playlist":
            try:
                idx = int(message.content) - 1
                playlists = workflow["playlists"]
                playlist_id = playlists[idx][0]
                playlist_name = playlists[idx][1]
                cursor.execute(
                    "SELECT track_id, title, duration, platform FROM playlist_tracks WHERE playlist_id=?",
                    (playlist_id,),
                )
                tracks = cursor.fetchall()
                if not tracks:
                    pending_rfp.pop(message.author.id, None)
                    await message.channel.send(f"📋 Playlist **{playlist_name}** is empty.")
                    return
                track_list = []
                for i, (track_id, title, duration, platform) in enumerate(tracks[:20], start=1):
                    duration_str = f"{duration // 60}:{duration % 60:02d}" if duration else "?"
                    platform_emoji = "🎵" if platform == "youtube" else "🎧"
                    track_list.append(f"{i}. {platform_emoji} {title} ({duration_str})")
                msg = f"📋 **Playlist: {playlist_name}**\n"
                msg += f"Total tracks: {len(tracks)}\n\n"
                msg += "\n".join(track_list)
                if len(tracks) > 20:
                    msg += f"\n\n... and {len(tracks) - 20} more track(s)"
                msg += "\n\n**Send the track number to remove:**"
                await message.channel.send(msg)
                pending_rfp[message.author.id] = {
                    "step": "remove_track",
                    "playlist_id": playlist_id,
                    "playlist_name": playlist_name,
                    "tracks": tracks
                }
            except (ValueError, IndexError):
                pending_rfp.pop(message.author.id, None)
                await message.channel.send("❌ Invalid playlist number.")
        elif workflow["step"] == "remove_track":
            try:
                track_idx = int(message.content) - 1
                tracks = workflow["tracks"]
                playlist_name = workflow["playlist_name"]
                if track_idx < 0 or track_idx >= len(tracks):
                    pending_rfp.pop(message.author.id, None)
                    await message.channel.send(f"❌ Invalid track number! Must be between 1 and {len(tracks)}.")
                    return
                track_id, title, _, _ = tracks[track_idx]
                cursor.execute("DELETE FROM playlist_tracks WHERE track_id=?", (track_id,))
                conn.commit()
                pending_rfp.pop(message.author.id, None)
                await message.channel.send(f"🗑️ Removed **{title}** from playlist **{playlist_name}**!")
            except (ValueError, IndexError):
                pending_rfp.pop(message.author.id, None)
                await message.channel.send("❌ Invalid track number.")

    await bot.process_commands(message)

# =============================
# COMMANDS - VOICE
# =============================
@bot.command(name="invite", aliases=["join", "connect"])
async def invite_cmd(ctx):
    """Invite bot to your voice channel"""
    if not ctx.author.voice or not ctx.author.voice.channel:
        await ctx.send("❌ You need to be in a voice channel!")
        return
    state = get_state(ctx.guild.id)
    channel = ctx.author.voice.channel
    try:
        if state.voice and state.voice.is_connected():
            if state.voice.channel.id == channel.id:
                await ctx.send(f"✅ Already in {channel.name}")
            else:
                await state.voice.move_to(channel)
                await ctx.send(f"✅ Moved to {channel.name}")
            return
        state.voice = await channel.connect()
# Set higher bitrate if server supports it
        try:
                await ctx.guild.change_voice_state(channel=channel, self_deaf=True)
        except:
            pass
        await ctx.send(f"✅ Joined {channel.name}")
        bot.loop.create_task(auto_disconnect(ctx.guild))
    except Exception as e:
        await ctx.send(f"❌ Failed to join: `{type(e).__name__}`")

@bot.command(name="leave", aliases=["disconnect", "dc"])
async def leave_cmd(ctx):
    """Disconnect bot from voice channel"""
    state = get_state(ctx.guild.id)
    if state.voice and state.voice.is_connected():
        await state.voice.disconnect()
        state.queue.clear()
        state.current = None
        await ctx.send("👋 Disconnected.")
    else:
        await ctx.send("❌ Not in a voice channel.")

# =============================
# COMMANDS - PLAYBACK
# =============================
@bot.command(name="play", aliases=["resume", "unpause"])
async def play_cmd(ctx):
    """Resume playback"""
    state = get_state(ctx.guild.id)
    if state.voice and state.voice.is_paused():
        state.voice.resume()
        await ctx.send("▶️ Resumed.")
    else:
        await ctx.send("❌ Nothing is paused.")

@bot.command(name="pause", aliases=["stop"])
async def pause_cmd(ctx):
    """Pause playback"""
    state = get_state(ctx.guild.id)
    if state.voice and state.voice.is_playing():
        state.voice.pause()
        await ctx.send("⏸️ Paused.")
    else:
        await ctx.send("❌ Nothing is playing.")

@bot.command(name="next", aliases=["skip", "s"])
async def next_cmd(ctx):
    """Skip to next song"""
    state = get_state(ctx.guild.id)
    if state.voice and state.voice.is_playing():
        if state.loop:
            state.loop = False
        state.voice.stop()
        await ctx.send("⏭️ Skipped (loop disabled).")
    else:
        await ctx.send("❌ Nothing is playing.")

@bot.command(name="prev", aliases=["previous"])
async def prev_cmd(ctx):
    """Play previous song"""
    state = get_state(ctx.guild.id)
    if not state.history:
        await ctx.send("❌ No previous track in history.")
        return
    state.queue.appendleft(state.history.pop())
    if state.voice and state.voice.is_playing():
        state.voice.stop()
    else:
        await play_next(ctx.guild)
    await ctx.send("⏮️ Playing previous track.")

@bot.command(name="nowplaying", aliases=["np", "current", "playing"])
async def nowplaying_cmd(ctx):
    """Show currently playing song"""
    state = get_state(ctx.guild.id)
    if not state.current:
        await ctx.send("❌ Nothing is playing.")
        return
    duration = (
        f"{state.current['duration'] // 60}:{state.current['duration'] % 60:02d}"
        if state.current["duration"]
        else "Unknown"
    )
    msg = f"🎵 Now playing: **{state.current['title']}** ({duration})"
    if state.loop:
        msg += "\n🔁 Song loop enabled"
    if state.loop_queue:
        msg += "\n🔂 Queue loop enabled"
    await ctx.send(msg)

# =============================
# COMMANDS - QUEUE
# =============================
@bot.command(name="queue", aliases=["q", "add"])
async def queue_cmd(ctx, *, arg):
    """Add song/playlist to queue"""
    state = get_state(ctx.guild.id)
    if not state.voice or not state.voice.is_connected():
        if ctx.author.voice:
            state.voice = await ctx.author.voice.channel.connect()
        else:
            return await ctx.send("❌ Join a voice channel first!")
    cursor.execute(
        "SELECT playlist_id FROM playlists WHERE user_id=? AND name=?",
        (str(ctx.author.id), arg),
    )
    row = cursor.fetchone()
    tracks = []
    if row:
        cursor.execute(
            "SELECT title,url,duration,platform FROM playlist_tracks WHERE playlist_id=?",
            (row[0],),
        )
        for t in cursor.fetchall():
            tracks.append({
                "title": t[0], "url": t[1], "duration": t[2], "platform": t[3]
            })
        await ctx.send(f"📋 Loading playlist **{arg}**...")
    else:
        await ctx.send(f"🔍 Extracting tracks...")
        try:
            tracks = await extract_tracks(arg)
        except Exception as e:
            return await ctx.send(f"❌ Invalid or unsupported link: `{type(e).__name__}`")
    for t in tracks:
        state.queue.append(t)
    await ctx.send(f"✅ Added **{len(tracks)}** track(s) to queue.")
    if not state.voice.is_playing() and not state.voice.is_paused():
        await play_next(ctx.guild)

@bot.command(name="queueshuffle", aliases=["queueshuffled", "qs"])
async def queueshuffle_cmd(ctx, *, arg):
    """Add and shuffle playlist to queue"""
    state = get_state(ctx.guild.id)
    if not state.voice or not state.voice.is_connected():
        if ctx.author.voice:
            state.voice = await ctx.author.voice.channel.connect()
        else:
            return await ctx.send("❌ Join a voice channel first!")
    cursor.execute(
        "SELECT playlist_id FROM playlists WHERE user_id=? AND name=?",
        (str(ctx.author.id), arg),
    )
    row = cursor.fetchone()
    tracks = []
    if row:
        cursor.execute(
            "SELECT title,url,duration,platform FROM playlist_tracks WHERE playlist_id=?",
            (row[0],),
        )
        for t in cursor.fetchall():
            tracks.append({
                "title": t[0], "url": t[1], "duration": t[2], "platform": t[3]
            })
        await ctx.send(f"📋 Loading and shuffling playlist **{arg}**...")
    else:
        await ctx.send(f"🔍 Extracting and shuffling tracks...")
        try:
            tracks = await extract_tracks(arg)
        except Exception as e:
            return await ctx.send(f"❌ Invalid or unsupported link: `{type(e).__name__}`")
    random.shuffle(tracks)
    for t in tracks:
        state.queue.append(t)
    await ctx.send(f"🔀 Added and shuffled **{len(tracks)}** track(s) to queue!")
    if not state.voice.is_playing() and not state.voice.is_paused():
        await play_next(ctx.guild)

@bot.command(name="showqueue", aliases=["sq", "queueinfo"])
async def showqueue_cmd(ctx):
    """Show current queue"""
    state = get_state(ctx.guild.id)
    import inspect
    if not state.queue and not state.current:
        await ctx.send("📭 Queue is empty.")
        return
    msg = "🎵 **Current Queue:**\n\n"
    if state.current:
        title = state.current.get("title", "Unknown title")
        loop_status = ""
        if state.loop:
            loop_status = " 🔁"
        if state.loop_queue:
            loop_status += " 🔂"
        msg += f"▶️ **Now Playing:**\n{title}{loop_status}\n\n"
    if state.queue and len(state.queue) > 0:
        msg += f"⏭️ **Up Next ({len(state.queue)} track(s)):**\n"
        for i, track in enumerate(state.queue):
            if i >= 10:
                break
            if inspect.iscoroutine(track):
                msg += f"{i+1}. ❌ ERROR: Coroutine object (bug in queue)\n"
                continue
            if not track:
                continue
            title = track.get("title", "Unknown title")
            msg += f"{i+1}. {title}\n"
        if len(state.queue) > 10:
            msg += f"\n... and {len(state.queue) - 10} more track(s)"
    try:
        await ctx.send(msg)
    except Exception as e:
        print(f"[ERROR] Failed to send queue message: {e}")
        await ctx.send(f"❌ Error displaying queue: {str(e)}")

@bot.command(name="shuffle", aliases=["randomize"])
async def shuffle_cmd(ctx):
    """Shuffle the current queue"""
    state = get_state(ctx.guild.id)
    if not state.queue or len(state.queue) == 0:
        await ctx.send("❌ Queue is empty. Nothing to shuffle!")
        return
    queue_list = list(state.queue)
    random.shuffle(queue_list)
    state.queue = deque(queue_list)
    await ctx.send(f"🔀 Shuffled {len(queue_list)} track(s) in the queue!")

@bot.command(name="rq", aliases=["removequeue", "remove"])
async def rq_cmd(ctx, position: int):
    """Remove a song from queue by position"""
    state = get_state(ctx.guild.id)
    if not state.queue or len(state.queue) == 0:
        await ctx.send("❌ Queue is empty. Nothing to remove!")
        return
    if position < 1 or position > len(state.queue):
        await ctx.send(f"❌ Invalid position! Please choose a number between 1 and {len(state.queue)}.")
        return
    queue_list = list(state.queue)
    removed_track = queue_list.pop(position - 1)
    state.queue = deque(queue_list)
    if state.loop_queue and state.original_queue:
        try:
            state.original_queue = [t for t in state.original_queue if t != removed_track]
        except:
            pass
    await ctx.send(f"🗑️ Removed: **{removed_track.get('title', 'Unknown')}**")

@bot.command(name="clear", aliases=["clearqueue", "cq"])
async def clear_cmd(ctx):
    """Clear the entire queue"""
    state = get_state(ctx.guild.id)
    if not state.queue or len(state.queue) == 0:
        await ctx.send("❌ Queue is already empty!")
        return
    count = len(state.queue)
    state.queue.clear()
    if state.loop_queue:
        state.loop_queue = False
        state.original_queue = []
    await ctx.send(f"🗑️ Cleared {count} track(s) from the queue.")

# =============================
# COMMANDS - LOOP
# =============================
@bot.command(name="loop")
async def loop_cmd(ctx):
    """Loop the currently playing song"""
    state = get_state(ctx.guild.id)
    if not state.current:
        await ctx.send("❌ No song is currently playing.")
        return
    if state.loop:
        await ctx.send("🔁 The current song is already looped.")
        return
    state.loop = True
    await ctx.send(f"🔁 Loop enabled for **{state.current.get('title', 'this track')}**")

@bot.command(name="unloop")
async def unloop_cmd(ctx):
    """Disable looping for the current song"""
    state = get_state(ctx.guild.id)
    if not state.loop:
        await ctx.send("⚠️ Loop is already disabled.")
        return
    state.loop = False
    await ctx.send("⏹️ Loop disabled.")

@bot.command(name="loopq", aliases=["loopqueue", "qloop"])
async def loopq_cmd(ctx):
    """Loop the entire queue"""
    state = get_state(ctx.guild.id)
    if not state.current and not state.queue:
        await ctx.send("❌ Queue is empty. Add some songs first!")
        return
    if state.loop_queue:
        await ctx.send("🔂 Queue is already looping.")
        return
    state.loop_queue = True
    state.original_queue = []
    if state.current:
        state.original_queue.append(state.current)
    state.original_queue.extend(list(state.queue))
    total_tracks = len(state.original_queue)
    await ctx.send(f"🔂 Queue loop enabled! ({total_tracks} track(s) will repeat)")

@bot.command(name="unloopq", aliases=["unloopqueue", "unqloop"])
async def unloopq_cmd(ctx):
    """Disable queue looping"""
    state = get_state(ctx.guild.id)
    if not state.loop_queue:
        await ctx.send("⚠️ Queue loop is already disabled.")
        return
    state.loop_queue = False
    state.original_queue = []
    await ctx.send("⏹️ Queue loop disabled.")

# =============================
# COMMANDS - PLAYLISTS
# =============================
@bot.command(name="createplaylist", aliases=["cp", "newplaylist"])
async def createplaylist_cmd(ctx, *, name: str):
    """Create a new playlist"""
    user_id = str(ctx.author.id)
    try:
        cursor.execute(
            "INSERT INTO playlists (user_id, name, created_at) VALUES (?, ?, ?)",
            (user_id, name, datetime.utcnow().isoformat()),
        )
        conn.commit()
        await ctx.send(f"✅ Created playlist: **{name}**")
    except sqlite3.IntegrityError:
        await ctx.send(f"❌ You already have a playlist named **{name}**!")

@bot.command(name="deleteplaylist", aliases=["dp", "removeplaylist"])
async def deleteplaylist_cmd(ctx, *, name: str):
    """Delete a playlist"""
    user_id = str(ctx.author.id)
    cursor.execute(
        "SELECT playlist_id FROM playlists WHERE user_id=? AND name=?",
        (user_id, name),
    )
    row = cursor.fetchone()
    if not row:
        await ctx.send(f"❌ You don't have a playlist named **{name}**!")
        return
    playlist_id = row[0]
    cursor.execute("DELETE FROM playlist_tracks WHERE playlist_id=?", (playlist_id,))
    cursor.execute("DELETE FROM playlists WHERE playlist_id=?", (playlist_id,))
    conn.commit()
    await ctx.send(f"🗑️ Deleted playlist: **{name}**")

@bot.command(name="playlists", aliases=["myplaylists", "pl"])
async def playlists_cmd(ctx):
    """Show all your playlists"""
    user_id = str(ctx.author.id)
    cursor.execute(
        "SELECT playlist_id, name FROM playlists WHERE user_id=?",
        (user_id,),
    )
    playlists = cursor.fetchall()
    if not playlists:
        await ctx.send("📭 You don't have any playlists yet! Create one with `.c createplaylist <n>`")
        return
    msg = "📋 **Your Playlists:**\n\n"
    for pid, name in playlists:
        cursor.execute(
            "SELECT COUNT(*) FROM playlist_tracks WHERE playlist_id=?",
            (pid,),
        )
        count = cursor.fetchone()[0]
        msg += f"• **{name}** ({count} track(s))\n"
    await ctx.send(msg)

@bot.command(name="showplaylist", aliases=["sp", "viewplaylist"])
async def showplaylist_cmd(ctx, *, name: str):
    """Show tracks in a playlist"""
    user_id = str(ctx.author.id)
    cursor.execute(
        "SELECT playlist_id FROM playlists WHERE user_id=? AND name=?",
        (user_id, name),
    )
    row = cursor.fetchone()
    if not row:
        await ctx.send(f"❌ You don't have a playlist named **{name}**!")
        return
    cursor.execute(
        "SELECT title, duration, platform FROM playlist_tracks WHERE playlist_id=?",
        (row[0],),
    )
    tracks = cursor.fetchall()
    if not tracks:
        await ctx.send(f"📋 Playlist **{name}** is empty.")
        return
    msg = f"📋 **Playlist: {name}**\n\n"
    for i, (title, duration, platform) in enumerate(tracks[:20], start=1):
        duration_str = f"{duration // 60}:{duration % 60:02d}" if duration else "?"
        platform_emoji = "🎵" if platform == "youtube" else "🎧"
        msg += f"{i}. {platform_emoji} {title} ({duration_str})\n"
    if len(tracks) > 20:
        msg += f"\n... and {len(tracks) - 20} more track(s)"
    await ctx.send(msg)

@bot.command(name="atp", aliases=["addtoplaylist"])
async def atp_cmd(ctx):
    """Add currently playing song to a playlist"""
    user_id = str(ctx.author.id)
    cursor.execute(
        "SELECT playlist_id, name FROM playlists WHERE user_id=?",
        (user_id,),
    )
    playlists = cursor.fetchall()
    if not playlists:
        await ctx.send("❌ You don't have any playlists! Create one with `.c createplaylist <n>`")
        return
    msg = "📋 **Select a playlist:**\n\n"
    for i, (pid, name) in enumerate(playlists, start=1):
        msg += f"{i}. **{name}**\n"
    msg += "\n**Reply with the playlist number:**"
    await ctx.send(msg)
    pending_atp[ctx.author.id] = playlists

@bot.command(name="atmp", aliases=["addtomyplaylist"])
async def atmp_cmd(ctx):
    """Add a specific song to a playlist"""
    user_id = str(ctx.author.id)
    cursor.execute(
        "SELECT playlist_id, name FROM playlists WHERE user_id=?",
        (user_id,),
    )
    playlists = cursor.fetchall()
    if not playlists:
        await ctx.send("❌ You don't have any playlists! Create one with `.c createplaylist <n>`")
        return
    msg = "📋 **Select a playlist:**\n\n"
    for i, (pid, name) in enumerate(playlists, start=1):
        cursor.execute(
            "SELECT COUNT(*) FROM playlist_tracks WHERE playlist_id=?",
            (pid,),
        )
        count = cursor.fetchone()[0]
        msg += f"{i}. **{name}** ({count} track(s))\n"
    msg += "\n**Reply with the playlist number:**"
    await ctx.send(msg)
    pending_atmp[ctx.author.id] = {
        "step": "select_playlist",
        "playlists": playlists
    }

@bot.command(name="rfp", aliases=["removefromplaylist", "deletetrack"])
async def rfp_cmd(ctx):
    """Remove a track from one of your playlists"""
    user_id = str(ctx.author.id)
    cursor.execute(
        "SELECT playlist_id, name FROM playlists WHERE user_id=?",
        (user_id,),
    )
    playlists = cursor.fetchall()
    if not playlists:
        await ctx.send("❌ You don't have any playlists yet! Create one with `.c createplaylist <n>`")
        return
    msg = "📋 **Your Playlists:**\n\n"
    for i, (pid, name) in enumerate(playlists, start=1):
        cursor.execute(
            "SELECT COUNT(*) FROM playlist_tracks WHERE playlist_id=?",
            (pid,),
        )
        count = cursor.fetchone()[0]
        msg += f"{i}. **{name}** ({count} track(s))\n"
    msg += "\n**Send the playlist number to view tracks:**"
    await ctx.send(msg)
    pending_rfp[ctx.author.id] = {
        "step": "select_playlist",
        "playlists": playlists
    }

# =============================
# COMMANDS - BACKUP (Manual)
# =============================
@bot.command(name="backup", aliases=["backupnow"])
@commands.has_permissions(administrator=True)
async def backup_cmd(ctx):
    """Manually trigger a backup to Google Drive (Admin only)"""
    if not gdrive_backup.enabled:
        await ctx.send("❌ Google Drive backup is not enabled!")
        return
    
    await ctx.send("🔄 Creating backup...")
    
    try:
        backup_file = f"{DB_FILE}.backup"
        shutil.copy2(DB_FILE, backup_file)
        success = gdrive_backup.upload_backup(backup_file)
        
        if os.path.exists(backup_file):
            os.remove(backup_file)
        
        if success:
            await ctx.send("✅ Backup uploaded to Google Drive successfully!")
        else:
            await ctx.send("❌ Failed to upload backup to Google Drive.")
    except Exception as e:
        await ctx.send(f"❌ Backup failed: {type(e).__name__}")
        print(f"Backup error: {e}")

@bot.command(name="restore", aliases=["restorenow"])
@commands.has_permissions(administrator=True)
async def restore_cmd(ctx):
    """Manually restore database from Google Drive (Admin only)"""
    global conn, cursor  # ✅ ONLY ONE - AT THE TOP!

    if not gdrive_backup.enabled:
        await ctx.send("❌ Google Drive backup is not enabled!")
        return
    
    await ctx.send("🔄 Restoring from Google Drive...")
    
    try:
        backup_file = f"{DB_FILE}.restore"
        success = gdrive_backup.download_latest_backup(backup_file)
        
        if success:
            # Close current connection
            conn.close()
            
            # Replace current database
            shutil.move(backup_file, DB_FILE)
            
            # Reconnect
            conn = sqlite3.connect(DB_FILE)
            cursor = conn.cursor()
            
            await ctx.send("✅ Database restored successfully from Google Drive!")
        else:
            await ctx.send("❌ Failed to restore from Google Drive.")
    except Exception as e:
        await ctx.send(f"❌ Restore failed: {type(e).__name__}")
        print(f"Restore error: {e}")

@bot.command(name="backupstatus", aliases=["bs"])
async def backupstatus_cmd(ctx):
    """Check backup system status"""
    if not gdrive_backup.enabled:
        await ctx.send("❌ Google Drive backup is **DISABLED**\n\nTo enable:\n1. Set up Google Drive API credentials\n2. Add credentials to .env file\n3. Restart the bot")
        return
    
    msg = "✅ **Google Drive Backup Status**\n\n"
    msg += f"📁 Database: `{DB_FILE}`\n"
    msg += f"🔄 Auto-backup: Every {BACKUP_INTERVAL_HOURS} hours\n"
    msg += f"📊 Running: {'Yes' if auto_backup_task.is_running() else 'No'}\n"
    
    try:
        results = gdrive_backup.service.files().list(
            q=f"'{GDRIVE_FOLDER_ID}' in parents and name contains 'playlists_backup' and trashed=false",
            orderBy='createdTime desc',
            pageSize=5,
            fields="files(name, createdTime)"
        ).execute()
        
        files = results.get('files', [])
        
        if files:
            msg += f"\n📦 **Recent Backups ({len(files)} found):**\n"
            for f in files[:5]:
                created = f.get('createdTime', 'Unknown')
                msg += f"• {f['name']} - {created[:10]}\n"
        else:
            msg += "\n⚠️ No backups found in Google Drive"
    except Exception as e:
        msg += f"\n❌ Error checking backups: {type(e).__name__}"
    
    await ctx.send(msg)

# =============================
# HELP COMMAND
# =============================
@bot.command(name="help", aliases=["h", "commands"])
async def help_cmd(ctx):
    """Show all commands"""
    help_text = """
🎵 **ProjectC Music Bot - Commands**

**Voice:**
`.c invite` / `join` / `connect` - Join your voice channel
`.c leave` / `disconnect` / `dc` - Leave voice channel

**Playback:**
`.c play` / `resume` / `unpause` - Resume playback
`.c pause` / `stop` - Pause playback
`.c next` / `skip` / `s` - Skip to next song
`.c prev` / `previous` - Play previous song
`.c nowplaying` / `np` - Show current song

**Queue:**
`.c queue <song/url>` / `q` / `add` - Add to queue
`.c queueshuffle <song/url>` / `qs` - Add & shuffle
`.c showqueue` / `sq` - Show current queue
`.c shuffle` / `randomize` - Shuffle queue
`.c rq <position>` - Remove song from queue
`.c clear` / `clearqueue` - Clear entire queue

**Loop:**
`.c loop` - Loop current song
`.c unloop` - Disable song loop
`.c loopq` / `loopqueue` - Loop entire queue
`.c unloopq` / `unloopqueue` - Disable queue loop

**Playlists:**
`.c createplaylist <n>` / `cp` - Create playlist
`.c deleteplaylist <n>` / `dp` - Delete playlist
`.c playlists` / `myplaylists` / `pl` - Show your playlists
`.c showplaylist <n>` / `sp` - View playlist tracks
`.c atp` - Add current song to playlist
`.c atmp` - Add specific song to playlist
`.c rfp` - Remove song from playlist

**Backup (Admin):**
`.c backup` - Manual backup to Google Drive
`.c restore` - Restore from Google Drive
`.c backupstatus` / `bs` - Check backup status

Supports: YouTube, Spotify (tracks/playlists/albums)
    """
    await ctx.send(help_text)

# =============================
# RUN BOT
# =============================
if __name__ == "__main__":
    # Restore database from cloud if neeydlded
    restore_database_if_needed()
    
    if not TOKEN:
        print("❌ DISCORD_TOKEN not found in .env file!")
    else:
        bot.run(TOKEN)