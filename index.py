# Copyright (c) 2026 f4rsantos. All rights reserved.
# Unauthorized copying, modification, or distribution of this file,
# via any medium, is strictly prohibited without explicit written
# permission from the copyright holder. Contact: f4rsantos@gmail.com

import logging
import os
import sys
import time
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent / "core"))

logging.basicConfig(
    level=logging.ERROR,
    format='%(message)s',
    handlers=[
        logging.StreamHandler(),
    ]
)
logging.getLogger(__name__).setLevel(logging.INFO)
logger = logging.getLogger(__name__)

from supabase import create_client
from dotenv import load_dotenv
import asyncio


def get_bundle_dir() -> Path:
    if getattr(sys, 'frozen', False):
        if hasattr(sys, '_MEIPASS'):
            return Path(sys._MEIPASS)
        return Path(sys.executable).parent
    return Path(__file__).parent


bundle_dir = get_bundle_dir()

if getattr(sys, 'frozen', False):
    try:
        from _credentials import get_credential, is_secure_mode
        if is_secure_mode():
            for key in ("SUPABASE_URL", "SUPABASE_ANON_KEY", "DISCORD_TOKEN", "DATABASE_URL", "BOT_VERSION"):
                val = get_credential(key)
                if val:
                    os.environ[key] = val
        else:
            raise ImportError("Not in secure mode")
    except (ImportError, Exception):
        env_path = bundle_dir / ".env"
        load_dotenv(env_path if env_path.exists() else None, override=True)
else:
    env_path = bundle_dir / ".env"
    load_dotenv(env_path if env_path.exists() else None, override=True)

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_ANON_KEY = os.getenv("SUPABASE_ANON_KEY")
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")

_no_income = '--no-income' in sys.argv


def _console_attached() -> bool:
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except Exception:
        return False


def wait_for_exit():
    if _console_attached():
        input("Press Enter to exit...")


def print_header():
    version = os.getenv("BOT_VERSION", "")
    byline = f"v{version}" if version else "v unknown"
    print("=" * 70)
    print("SOLAR ECONOMY".center(70))
    print(byline.center(70))
    print("=" * 70)
    print()
    if getattr(sys, 'frozen', False):
        print("Loading... (This may take a moment on first run)")
        print()


def validate_environment():
    missing = [k for k, v in {
        "SUPABASE_URL": SUPABASE_URL,
        "SUPABASE_ANON_KEY": SUPABASE_ANON_KEY,
        "DISCORD_TOKEN": DISCORD_TOKEN,
    }.items() if not v]
    if missing:
        print("ERROR: Configuration missing.")
        if getattr(sys, 'frozen', False):
            print("Please contact the administrator for a properly configured build.")
        else:
            print(f"Missing: {', '.join(missing)}")
            print("Create a .env file in the project root with your credentials.")
        print()
        wait_for_exit()
        sys.exit(1)


async def force_income(faction_name: str):
    from database.db_manager import db
    from services.income_service import execute_income

    logger.info("=" * 70)
    logger.info(" " * 20 + "FORCING INCOME PROCESSING")
    logger.info("=" * 70)
    await db.connect()
    try:
        if faction_name == 'ALL':
            factions = await db.fetch("SELECT id, name FROM factions ORDER BY name")
            if not factions:
                logger.info("No factions found.")
                return
            statuses = await db.fetch("SELECT id, name FROM fleet_status")
            resources = await db.fetch("SELECT id, name FROM resources")
            shared_cache = {
                'status_ids': {s['name'].lower(): s['id'] for s in statuses},
                'resource_map': {r['name']: r['id'] for r in resources},
            }
            success_count = fail_count = 0
            for faction in factions:
                try:
                    logger.info(f"  Processing: {faction['name']}...")
                    await execute_income(faction['id'], shared_cache)
                    logger.info(f"  ✓ {faction['name']}")
                    success_count += 1
                except Exception as e:
                    logger.error(f"  ✗ {faction['name']}: {e}")
                    fail_count += 1
            logger.info(f"Completed: {success_count} ok, {fail_count} failed")
        else:
            faction = await db.fetchrow(
                "SELECT id, name FROM factions WHERE LOWER(name) = LOWER($1) OR LOWER(formal_name) = LOWER($1)",
                faction_name
            )
            if not faction:
                logger.info(f"Faction '{faction_name}' not found.")
                return
            logger.info(f"Processing: {faction['name']}...")
            await execute_income(faction['id'])
            logger.info("✓ Complete")
        logger.info("=" * 70)
        logger.info(" " * 25 + "INCOME PROCESSED")
        logger.info("=" * 70)
    except Exception as e:
        logger.exception(f"ERROR in force_income: {e}")
    finally:
        await db.disconnect()


def main():
    print_header()
    validate_environment()

    try:
        supabase_client = create_client(SUPABASE_URL, SUPABASE_ANON_KEY)
    except Exception:
        print("ERROR: Failed to initialize Supabase client.")
        print()
        wait_for_exit()
        sys.exit(1)

    import auth
    auth.init(bundle_dir, supabase_client)

    print("STEP 0: Saved Credentials")
    print("-" * 70)
    auto_logged_in = False
    if auth.login_with_saved_credentials():
        print("Auto-login successful using saved credentials.")
        auto_logged_in = True
    else:
        print("No valid saved credentials. Proceeding with interactive login.")
    print()

    if not auto_logged_in:
        if not auth.run_oauth(logger):
            sys.exit(1)

        if not auth.login_with_license_key():
            sys.exit(1)

    assets = asyncio.run(auth.fetch_operator_assets())
    if not assets or not assets.get("database_url"):
        print("ERROR: Required operator assets unavailable. Contact administrator.")
        print()
        wait_for_exit()
        sys.exit(1)

    from database.db_manager import db
    db.set_database_url(assets["database_url"])
    if assets.get("firebase_api_key"):
        os.environ["MAP_FIREBASE_API_KEY"] = assets["firebase_api_key"]

    from bot import start_bot, is_shutdown_intentional

    RESTART_DELAY = 30
    while True:
        start_bot(supabase_client, auth.supabase_user_uuid, _no_income, assets)
        if is_shutdown_intentional():
            print()
            print("Goodbye.")
            break
        print()
        print("=" * 60)
        print(f"  Bot crashed. Restarting in {RESTART_DELAY} seconds...")
        print("  Press Ctrl+C to abort restart.")
        print("=" * 60)
        print()
        try:
            for i in range(RESTART_DELAY, 0, -1):
                print(f"\r  Restarting in {i}s...  ", end="", flush=True)
                time.sleep(1)
            print()
        except KeyboardInterrupt:
            print()
            print("Restart aborted. Goodbye.")
            break


if __name__ == "__main__":
    main()
