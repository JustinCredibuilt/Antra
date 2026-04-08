"""
CLI commands for Spotify playlist sync scheduling.

Usage:
  antra sync status           — Show sync status (JSON with --json flag)
  antra sync enable           — Enable 24-hour recurring sync
  antra sync disable          — Disable scheduled sync
  antra sync run              — Run sync immediately
  antra sync set-token <tok>  — Store a Spotify access token (no login needed)
  antra sync set-cookie <dc>  — Store the sp_dc web-player cookie
"""
import argparse
import json
import sys

from antra.core.sync_scheduler import SyncScheduler, SYNC_INTERVAL_HOURS


def setup_sync_cli(subparsers: argparse._SubParsersAction) -> None:
    sync_parser = subparsers.add_parser(
        "sync", help="Spotify saved-playlist sync management"
    )
    sync_sub = sync_parser.add_subparsers(dest="sync_command")

    # status
    status_p = sync_sub.add_parser("status", help="Show current sync status")
    status_p.add_argument(
        "--json", dest="output_json", action="store_true",
        help="Output in JSON format"
    )

    # enable
    enable_p = sync_sub.add_parser(
        "enable", help="Enable 24-hour recurring sync of your saved playlists"
    )
    enable_p.add_argument("--token", help="Spotify access token to use for sync")
    enable_p.add_argument("--cookie", help="Spotify sp_dc cookie to use for sync")
    enable_p.add_argument(
        "--interval", type=int, default=SYNC_INTERVAL_HOURS,
        help=f"Sync interval in hours (default: {SYNC_INTERVAL_HOURS})"
    )

    # disable
    sync_sub.add_parser("disable", help="Disable scheduled sync")

    # run
    run_p = sync_sub.add_parser(
        "run", help="Run a full Spotify library sync right now"
    )
    run_p.add_argument("-o", "--output", help="Override music output directory")
    run_p.add_argument(
        "--json", dest="output_json", action="store_true",
        help="Output results in JSON format"
    )

    # set-token
    tok_p = sync_sub.add_parser(
        "set-token",
        help="Store a Spotify access token for token-only auth (no browser login)",
    )
    tok_p.add_argument(
        "token",
        help="Your Spotify accessToken (grab from browser Network tab)",
    )

    # set-cookie
    dc_p = sync_sub.add_parser(
        "set-cookie",
        help="Store the Spotify sp_dc cookie for auto-refresh auth",
    )
    dc_p.add_argument("cookie", help="The sp_dc cookie value from open.spotify.com")


def handle_sync_cli(args) -> None:
    scheduler = SyncScheduler()
    cmd = args.sync_command

    # ── status ────────────────────────────────────────────────────────────────
    if cmd == "status":
        state = scheduler.load_state()
        has_creds = state.has_credentials
        data = state.to_dict()

        # Redact credentials before any output
        data["access_token"] = "***" if data.get("access_token") else ""
        data["sp_dc"] = "***" if data.get("sp_dc") else ""
        data["has_credentials"] = has_creds

        if getattr(args, "output_json", False):
            print(json.dumps(data))
            return

        _divider = "═" * 52
        print(f"\n{_divider}")
        print("  ANTRA — Spotify Sync Status")
        print(_divider)
        print(f"  Enabled          : {'Yes' if state.enabled else 'No'}")
        print(f"  Has credentials  : {'Yes' if has_creds else 'No — run: antra sync set-token <token>'}")
        print(f"  Interval         : Every {state.interval_hours}h")
        if state.is_running:
            print(f"  Currently running: Yes")
        print(f"  Last sync        : {state.last_sync_at or 'Never'}")
        print(f"  Next sync        : {state.next_sync_at or 'N/A (enable sync first)'}")
        if state.last_result:
            r = state.last_result
            dl = r.get("downloaded", 0)
            sk = r.get("skipped", 0)
            fa = r.get("failed", 0)
            pl = r.get("playlists_synced", 0)
            print(f"  Last result      : {dl} downloaded, {sk} already in library, {fa} failed ({pl} playlists)")
        print(f"{_divider}\n")

    # ── enable ────────────────────────────────────────────────────────────────
    elif cmd == "enable":
        token = getattr(args, "token", None) or ""
        cookie = getattr(args, "cookie", None) or ""
        interval = getattr(args, "interval", SYNC_INTERVAL_HOURS)

        state = scheduler.enable(
            access_token=token,
            sp_dc=cookie,
            interval_hours=interval,
        )

        print(f"✅ Spotify sync enabled — runs every {state.interval_hours}h")
        if not state.has_credentials:
            print(
                "⚠️  No credentials stored yet. "
                "Run: antra sync set-token <token>  to authenticate without a browser login."
            )
        else:
            print("   Auth: token-only (no browser required)")

    # ── disable ───────────────────────────────────────────────────────────────
    elif cmd == "disable":
        scheduler.disable()
        print("✅ Spotify sync disabled. Credentials are preserved.")

    # ── run ───────────────────────────────────────────────────────────────────
    elif cmd == "run":
        output = getattr(args, "output", None)
        use_json = getattr(args, "output_json", False)

        if not use_json:
            print("Running Spotify library sync now...")

        try:
            result = scheduler.run_sync(output_dir=output)
        except Exception as exc:
            if use_json:
                print(json.dumps({"error": str(exc)}))
            else:
                print(f"❌ Sync failed: {exc}", file=sys.stderr)
            sys.exit(1)

        if use_json:
            print(json.dumps(result))
        else:
            dl = result["downloaded"]
            sk = result["skipped"]
            fa = result["failed"]
            pl = result["playlists_synced"]
            print(
                f"\n✅ Sync complete — {pl} playlist(s) processed\n"
                f"   {dl} tracks added to library\n"
                f"   {sk} already in library\n"
                f"   {fa} could not be sourced"
            )
            if result.get("playlists_failed"):
                print("\n   Playlists that failed:")
                for name in result["playlists_failed"]:
                    print(f"     • {name}")

    # ── set-token ─────────────────────────────────────────────────────────────
    elif cmd == "set-token":
        token = args.token.strip()
        if not token:
            print("❌ Token cannot be empty.", file=sys.stderr)
            sys.exit(1)
        scheduler.set_credentials(access_token=token)
        print("✅ Spotify access token saved for auto-sync.")
        print("   Tokens expire after ~1 hour — prefer sp_dc cookie for long-term use.")
        print("   To enable 24-hour sync: antra sync enable")

    # ── set-cookie ────────────────────────────────────────────────────────────
    elif cmd == "set-cookie":
        cookie = args.cookie.strip()
        if not cookie:
            print("❌ Cookie value cannot be empty.", file=sys.stderr)
            sys.exit(1)
        scheduler.set_credentials(sp_dc=cookie)
        print("✅ Spotify sp_dc cookie saved for auto-sync.")
        print("   To enable 24-hour sync: antra sync enable")

    else:
        print(
            "Usage: antra sync [status|enable|disable|run|set-token|set-cookie]\n"
            "Run `antra sync <command> --help` for details."
        )
