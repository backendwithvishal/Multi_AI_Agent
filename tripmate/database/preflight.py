"""Database and Redis Startup Preflight Verification.

Verifies without ever printing secrets:
1. DB env variables present
2. DB reachable (TCP)
3. Credentials valid (SELECT 1)
4. Expected tables exist (Alembic + LangGraph checkpoints + app core tables)
5. Redis reachable (PING)

Runnable via:
    python -m tripmate.database.preflight
    python scripts/db_preflight.py
"""

from __future__ import annotations

import socket
import sys
from typing import Any, Dict, List, Tuple

from tripmate.config.settings import settings
from tripmate.database import _sanitize_db_error, get_formatted_db_url

REQUIRED_TABLES: Tuple[str, ...] = (
    "alembic_version",
    "checkpoints",
    "checkpoint_blobs",
    "checkpoint_writes",
    "checkpoint_migrations",
    "users",
)


def run_preflight_checks(print_report: bool = True) -> Dict[str, Any]:
    """Runs preflight checks for PostgreSQL and Redis and returns structured PASS/FAIL results."""
    results: List[Dict[str, Any]] = []
    target = settings.get_db_target_summary()

    # 1. DB env variables present
    url = get_formatted_db_url() or settings.build_database_url()
    has_split_vars = all(
        [
            settings.POSTGRES_HOST,
            settings.POSTGRES_PORT,
            settings.POSTGRES_USER,
            settings.POSTGRES_PASSWORD,
            settings.POSTGRES_DB,
        ]
    )
    env_ok = bool(url) or has_split_vars
    results.append(
        {
            "check": "db_env_present",
            "status": "PASS" if env_ok else "FAIL",
            "detail": (
                f"host={target['host']} port={target['port']} user={target['user']} database={target['database']}"
                if env_ok
                else "Missing POSTGRES_HOST/PORT/USER/PASSWORD/DB or DATABASE_URL"
            ),
        }
    )

    # 2. DB reachable (TCP)
    tcp_ok = False
    tcp_detail = "Skipped (DB env missing)"
    if env_ok and target["host"] != "unset":
        try:
            with socket.create_connection((target["host"], int(target["port"])), timeout=3.0):
                tcp_ok = True
                tcp_detail = f"TCP reachable at {target['host']}:{target['port']}"
        except Exception as exc:
            tcp_detail = _sanitize_db_error(exc)
    results.append({"check": "db_reachable", "status": "PASS" if tcp_ok else "FAIL", "detail": tcp_detail})

    # 3. Credentials valid (SELECT 1) & 4. Tables exist
    creds_ok = False
    creds_detail = "Skipped (DB unreachable)"
    tables_ok = False
    tables_detail = "Skipped (DB unreachable)"
    if url and tcp_ok:
        try:
            import psycopg

            with psycopg.connect(url, connect_timeout=3) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1;")
                    row = cur.fetchone()
                    if row and row[0] == 1:
                        creds_ok = True
                        creds_detail = f"Authenticated as user={target['user']} on database={target['database']}"

                    cur.execute(
                        """
                        SELECT table_name
                        FROM information_schema.tables
                        WHERE table_schema = 'public'
                        """
                    )
                    existing = {r[0] for r in cur.fetchall()}
                    missing = [t for t in REQUIRED_TABLES if t not in existing]
                    if not missing:
                        tables_ok = True
                        tables_detail = f"All {len(REQUIRED_TABLES)} required tables present ({len(existing)} total)"
                    else:
                        tables_detail = f"Missing tables: {', '.join(missing)}"
        except Exception as exc:
            err = _sanitize_db_error(exc)
            if not creds_ok:
                creds_detail = err
            else:
                tables_detail = err

    results.append({"check": "db_credentials_valid", "status": "PASS" if creds_ok else "FAIL", "detail": creds_detail})
    results.append({"check": "db_tables_exist", "status": "PASS" if tables_ok else "FAIL", "detail": tables_detail})

    # 5. Redis reachable
    redis_ok = False
    redis_detail = "REDIS_URL not configured"
    if settings.REDIS_URL:
        try:
            import redis

            client = redis.from_url(settings.REDIS_URL, socket_connect_timeout=2.0, socket_timeout=2.0)
            try:
                if client.ping():
                    redis_ok = True
                    redis_detail = "Redis PING OK"
            finally:
                client.close()
        except Exception as exc:
            redis_detail = _sanitize_db_error(exc)
    results.append({"check": "redis_reachable", "status": "PASS" if redis_ok else "FAIL", "detail": redis_detail})

    all_passed = all(r["status"] == "PASS" for r in results)
    if print_report:
        print("=== TripMate Preflight Check ===", flush=True)
        for item in results:
            print(f"[{item['status']}] {item['check']}: {item['detail']}", flush=True)

    return {"passed": all_passed, "checks": results}


def main() -> int:
    report = run_preflight_checks(print_report=True)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
