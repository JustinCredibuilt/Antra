"""
Spotify playlist sync scheduler.

Manages a 24-hour recurring sync of the authenticated user's saved Spotify
playlists.  Auth is token-only — no browser login required.

State is persisted to `sync.json` alongside config.json in the platform
app-data directory (~/.local/share/Antra/ on Linux).
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional

try:
    from platformdirs import user_data_dir
    _data_dir = user_data_dir("Antra", "Antra")
except Exception:
    _data_dir = str(Path(__file__).resolve().parents[3])

DEFAULT_SYNC_STATE_PATH = str(Path(_data_dir) / "sync.json")

logger = logging.getLogger(__name__)

SYNC_INTERVAL_HOURS = 24


# ── State model ───────────────────────────────────────────────────────────────

class SyncState:
    """Persistent sync configuration and last-run metadata."""

    def __init__(
        self,
        enabled: bool = False,
        interval_hours: int = SYNC_INTERVAL_HOURS,
        last_sync_at: Optional[str] = None,
        next_sync_at: Optional[str] = None,
        access_token: str = "",
        sp_dc: str = "",
        playlists: str = "all",
        last_result: Optional[dict] = None,
        is_running: bool = False,
    ):
        self.enabled = enabled
        self.interval_hours = interval_hours
        self.last_sync_at = last_sync_at
        self.next_sync_at = next_sync_at
        self.access_token = access_token
        self.sp_dc = sp_dc
        self.playlists = playlists
        self.last_result: dict = last_result or {}
        self.is_running = is_running

    # ── Serialisation ─────────────────────────────────────────────────────────

    def to_dict(self) -> dict:
        return {
            "enabled": self.enabled,
            "interval_hours": self.interval_hours,
            "last_sync_at": self.last_sync_at,
            "next_sync_at": self.next_sync_at,
            "access_token": self.access_token,
            "sp_dc": self.sp_dc,
            "playlists": self.playlists,
            "last_result": self.last_result,
            "is_running": self.is_running,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "SyncState":
        return cls(
            enabled=d.get("enabled", False),
            interval_hours=d.get("interval_hours", SYNC_INTERVAL_HOURS),
            last_sync_at=d.get("last_sync_at"),
            next_sync_at=d.get("next_sync_at"),
            access_token=d.get("access_token", ""),
            sp_dc=d.get("sp_dc", ""),
            playlists=d.get("playlists", "all"),
            last_result=d.get("last_result", {}),
            is_running=d.get("is_running", False),
        )

    # ── Helpers ───────────────────────────────────────────────────────────────

    @property
    def has_credentials(self) -> bool:
        return bool(self.access_token or self.sp_dc)

    def is_sync_due(self) -> bool:
        """True when sync is enabled and the next_sync_at time has passed."""
        if not self.enabled:
            return False
        if not self.next_sync_at:
            return True  # never synced — run immediately
        try:
            next_sync = datetime.fromisoformat(self.next_sync_at)
            # Make timezone-aware if naive
            if next_sync.tzinfo is None:
                next_sync = next_sync.replace(tzinfo=timezone.utc)
            return datetime.now(timezone.utc) >= next_sync
        except Exception:
            return True

    def seconds_until_next_sync(self) -> Optional[float]:
        """Seconds remaining until the next scheduled sync, or None if not set."""
        if not self.next_sync_at:
            return None
        try:
            next_sync = datetime.fromisoformat(self.next_sync_at)
            if next_sync.tzinfo is None:
                next_sync = next_sync.replace(tzinfo=timezone.utc)
            delta = (next_sync - datetime.now(timezone.utc)).total_seconds()
            return max(0.0, delta)
        except Exception:
            return None


# ── Scheduler ────────────────────────────────────────────────────────────────

class SyncScheduler:
    """Manages Spotify playlist sync scheduling and execution."""

    def __init__(self, state_path: str = DEFAULT_SYNC_STATE_PATH):
        self._state_path = state_path

    # ── Persistence ───────────────────────────────────────────────────────────

    def load_state(self) -> SyncState:
        path = Path(self._state_path)
        if not path.exists():
            return SyncState()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return SyncState.from_dict(data)
        except Exception as e:
            logger.warning(f"[Sync] Could not load sync state: {e}")
            return SyncState()

    def save_state(self, state: SyncState) -> None:
        path = Path(self._state_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(state.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        logger.debug(f"[Sync] State saved to {path}")

    # ── Control ───────────────────────────────────────────────────────────────

    def set_credentials(
        self,
        access_token: str = "",
        sp_dc: str = "",
    ) -> SyncState:
        """Store Spotify credentials in the sync state (no browser needed)."""
        state = self.load_state()
        if access_token:
            state.access_token = access_token.strip()
        if sp_dc:
            state.sp_dc = sp_dc.strip()
        self.save_state(state)
        logger.info("[Sync] Credentials updated.")
        return state

    def enable(
        self,
        access_token: str = "",
        sp_dc: str = "",
        playlists: str = "all",
        interval_hours: int = SYNC_INTERVAL_HOURS,
    ) -> SyncState:
        """Enable recurring sync.  Optionally update credentials at the same time."""
        state = self.load_state()
        state.enabled = True
        state.interval_hours = interval_hours
        state.playlists = playlists
        if access_token:
            state.access_token = access_token.strip()
        if sp_dc:
            state.sp_dc = sp_dc.strip()

        # Schedule the first run immediately if never synced before
        if not state.next_sync_at:
            state.next_sync_at = datetime.now(timezone.utc).isoformat()

        self.save_state(state)
        logger.info(
            f"[Sync] Enabled — every {state.interval_hours}h. "
            f"Next sync: {state.next_sync_at}"
        )
        return state

    def disable(self) -> SyncState:
        """Disable scheduled sync (credentials are preserved)."""
        state = self.load_state()
        state.enabled = False
        self.save_state(state)
        logger.info("[Sync] Disabled.")
        return state

    # ── Execution ─────────────────────────────────────────────────────────────

    def run_sync(self, output_dir: Optional[str] = None) -> dict:
        """
        Fetch all saved Spotify playlists and download any tracks not already
        in the library.

        Auth priority: stored access_token → stored sp_dc → global .env config.
        Returns a dict summarising the run.
        """
        from antra.core.config import load_config
        from antra.core.spotify_auth import SpotifyWebPlayerAuth
        from antra.core.spotify_fetcher import SpotifyFetcher
        from antra.core.service import AntraService, RuntimeOptions

        state = self.load_state()

        # Resolve credentials — fall back to the global .env if not in sync.json
        token = state.access_token
        sp_dc = state.sp_dc
        if not token and not sp_dc:
            cfg = load_config()
            token = cfg.spotify_access_token
            sp_dc = cfg.spotify_sp_dc

        if not token and not sp_dc:
            raise RuntimeError(
                "[Sync] No Spotify credentials configured. "
                "Run: antra sync set-token <token>  or  antra sync set-cookie <sp_dc>"
            )

        # Mark as running
        state.is_running = True
        self.save_state(state)

        cfg = load_config()
        if output_dir:
            cfg.output_dir = output_dir

        web_auth = SpotifyWebPlayerAuth(sp_dc=sp_dc, manual_token=token)
        fetcher = SpotifyFetcher(web_player_auth=web_auth)

        logger.info("[Sync] Fetching saved playlists...")
        playlists = fetcher.fetch_user_playlists()
        logger.info(f"[Sync] {len(playlists)} playlists found.")

        service = AntraService(cfg)
        options = RuntimeOptions(output_dir=output_dir)

        total = downloaded = skipped = failed = 0
        failed_playlists: list[str] = []

        for playlist in playlists:
            name = playlist.get("name", "?")
            try:
                logger.info(f"[Sync] Syncing: {name}")
                tracks = fetcher.fetch_playlist_tracks(playlist["url"])
                results = service.download_tracks(tracks, options=options)
                for r in results:
                    total += 1
                    status_name = (
                        r.status.name if hasattr(r.status, "name") else str(r.status)
                    )
                    if status_name == "COMPLETED":
                        downloaded += 1
                    elif status_name == "SKIPPED":
                        skipped += 1
                    else:
                        failed += 1
            except Exception as exc:
                logger.error(f"[Sync] Failed playlist '{name}': {exc}")
                failed_playlists.append(name)
                failed += 1

        result = {
            "downloaded": downloaded,
            "skipped": skipped,
            "failed": failed,
            "total": total,
            "playlists_synced": len(playlists),
            "playlists_failed": failed_playlists,
        }

        # Persist updated state
        now = datetime.now(timezone.utc)
        state = self.load_state()  # re-read in case it changed during the run
        state.last_sync_at = now.isoformat()
        state.next_sync_at = (
            now + timedelta(hours=state.interval_hours)
        ).isoformat()
        state.last_result = {
            k: v for k, v in result.items() if k != "playlists_failed"
        }
        state.is_running = False
        self.save_state(state)

        logger.info(
            f"[Sync] Done — {downloaded} downloaded, "
            f"{skipped} skipped, {failed} failed. "
            f"Next sync: {state.next_sync_at}"
        )
        return result
