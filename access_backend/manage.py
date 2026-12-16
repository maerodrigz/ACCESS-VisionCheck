#!/usr/bin/env python
"""
ACCESS VisionCheck — project management CLI (Django-style).

Usage:
  python manage.py runserver
  python manage.py runserver --port 3001
  python manage.py runserver --env-file .env.waverep_test --host 127.0.0.1 --port 3002
  python manage.py create_tables
  python manage.py bootstrap_admin --email admin@example.com --password '...'
  python manage.py check
"""

from __future__ import annotations

import argparse
import sys

from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent


def _resolve_bind_port(cli_port: int | None) -> int:
    """CLI --port wins; then Render/Heroku PORT; then API_PORT from settings."""
    import os

    if cli_port is not None:
        return int(cli_port)
    env_port = (os.environ.get("PORT") or "").strip()
    if env_port.isdigit():
        return int(env_port)
    from app.config import settings

    return int(settings.api_port)


def cmd_runserver(args: argparse.Namespace) -> None:
    import uvicorn

    from app.config import settings

    host = args.host or settings.api_host or "0.0.0.0"
    port = _resolve_bind_port(args.port)
    # Never auto-reload in production (file watchers + dual workers are unsafe).
    reload = False if settings.is_production else (not args.no_reload)

    from app.config import facebook_credentials

    public = settings.public_api_url
    _, fb_token = facebook_credentials()
    fb_ready = bool(fb_token)
    from app.services.detector_startup_status import integrity_detector_status

    integrity = integrity_detector_status()
    backend = integrity.get("detector_backend", "probe")
    print(f"Starting ACCESS VisionCheck API (bind {host}:{port})")
    print(f"  Public: {public}")
    print(f"  Facebook Graph API: {'ready' if fb_ready else 'token missing in .env'}")
    print(f"  AI detector backend: {backend}")
    print(f"  Media evaluation workers: {max(1, int(settings.max_media_evaluation_workers))}")
    pytorch_ok = integrity.get("pytorch_available", False)
    print(f"  PyTorch runtime: {'ready' if pytorch_ok else 'BLOCKED or missing'}")
    if not pytorch_ok and integrity.get("pytorch_error"):
        print(f"  PyTorch note: {integrity['pytorch_error'][:200]}")
    if backend == "probe":
        print(f"  PROBE max long edge: {int(settings.probe_max_long_edge)}")
        print(
            f"  PROBE risk thresholds: {float(settings.probe_low_risk_threshold)} / "
            f"{float(settings.probe_high_risk_threshold)}"
        )
        ckpt_name = integrity.get("probe_checkpoint", "DINOv2_best_model_step_34999.pth")
        on_disk = integrity.get("probe_checkpoint_on_disk", False)
        inference = integrity.get("probe_checkpoint_ready", False)
        ckpt_state = "inference ready" if inference else ("on disk only" if on_disk else "MISSING")
        print(f"  PROBE checkpoint: {ckpt_state} ({ckpt_name})")
    if integrity.get("waverep"):
        wr = integrity["waverep"]
        print(
            f"  WaveRep G4: enabled={wr.get('enabled')} "
            f"detector_loaded={wr.get('detector_initialized')}"
        )
    from app.dev_lan import detect_default_route_ipv4

    lan_ip = detect_default_route_ipv4()
    print(f"  Docs:   {public}/docs")
    print(f"  Health: {public}/api/health")
    print(f"  Local:  http://127.0.0.1:{port}/api/health")
    if lan_ip:
        print(f"  Phone:  http://{lan_ip}:{port}/api/health  (physical device on same hotspot/LAN)")
    print(f"  DB:     PostgreSQL on {settings.db_host}:{settings.db_port} (local only)")
    print(
        f"  Auth lockout: {'ON' if settings.auth_lockout_enabled else 'OFF'} "
        f"(APP_ENV={settings.app_env})"
    )
    if not settings.auth_lockout_enabled and not settings.is_production:
        print("  Auth lockout note: disabled for local UI testing only — re-enable AUTH_LOCKOUT_ENABLED=true when done.")
    if reload:
        print("  Reload: on (code changes restart the worker; stop stray uvicorn on the same port if LAN sees stale API).")
    print("Press CTRL+C to stop.\n")

    uvicorn.run(
        "main:app",
        host=host,
        port=port,
        reload=reload,
        log_level="info",
    )


def cmd_create_tables(_: argparse.Namespace) -> None:
    from create_tables import main as create_tables_main

    create_tables_main()


def cmd_bootstrap_admin(args: argparse.Namespace) -> None:
    """Create the first approved Admin using env and/or CLI credentials (never prints password)."""
    from app.config import settings
    from app.crud import user as user_crud
    from app.database import SessionLocal
    from app.db_init_safety import (
        ProductionDbInitError,
        clear_bootstrap_password_from_environ,
        resolve_bootstrap_admin,
    )
    from app.models import Role

    try:
        creds = resolve_bootstrap_admin(
            is_production=settings.is_production,
            cli_email=args.email,
            cli_password=args.password,
            cli_fullname=args.name,
        )
    except ProductionDbInitError as exc:
        print(f"ERROR: {exc}")
        sys.exit(1)

    if creds is None:
        print(
            "ERROR: Provide --email/--password or set BOOTSTRAP_ADMIN_EMAIL and "
            "BOOTSTRAP_ADMIN_PASSWORD. Passwords are never printed."
        )
        sys.exit(1)

    db = SessionLocal()
    try:
        if not db.query(Role).first():
            print("ERROR: Run `python manage.py create_tables` first (roles missing).")
            sys.exit(1)
        existing = user_crud.get_by_email(db, creds.email)
        if existing:
            print(f"Admin already exists: {existing.email} (id={existing.id})")
            sys.exit(0)
        user = user_crud.create_user(
            db,
            creds.fullname,
            creds.email,
            creds.password,
            "Admin",
            status="approved",
        )
        print("Admin bootstrapped successfully.")
        print(f"  ID:     {user.id}")
        print(f"  Name:   {user.fullname}")
        print(f"  Email:  {user.email}")
        print(f"  Role:   {user.role.role_name}")
        print(f"  Status: {user.status}")
        print("  Password: (not shown)")
    finally:
        db.close()
        clear_bootstrap_password_from_environ()


def cmd_createuser(args: argparse.Namespace) -> None:
    from app.config import settings
    from app.crud import user as user_crud
    from app.database import SessionLocal
    from app.db_init_safety import DEV_ADMIN_EMAIL, DEV_ADMIN_PASSWORD, ProductionDbInitError
    from app.models import Role

    if settings.is_production and args.role == "Admin":
        email_n = (args.email or "").strip().lower()
        if email_n == DEV_ADMIN_EMAIL and (args.password or "").strip() == DEV_ADMIN_PASSWORD:
            print(
                "ERROR: Refusing to create production Admin with known development credentials."
            )
            sys.exit(1)
        if (args.password or "").strip().lower() in {
            DEV_ADMIN_PASSWORD.lower(),
            "password",
            "password123",
            "admin",
            "123456",
            "changeme",
        }:
            print("ERROR: Refusing weak/default Admin password in production.")
            sys.exit(1)
        if len(args.password or "") < 12:
            print("ERROR: Production Admin password must be at least 12 characters.")
            sys.exit(1)

    db = SessionLocal()
    try:
        if not db.query(Role).first():
            print("ERROR: Run `python manage.py create_tables` first (roles missing).")
            sys.exit(1)
        if user_crud.get_by_email(db, args.email):
            print(f"ERROR: Email already registered: {args.email}")
            sys.exit(1)
        status = "approved" if args.approved else None
        user = user_crud.create_user(
            db,
            args.name,
            args.email,
            args.password,
            args.role,
            status=status,
        )
        print("User created successfully.")
        print(f"  ID:     {user.id}")
        print(f"  Name:   {user.fullname}")
        print(f"  Email:  {user.email}")
        print(f"  Role:   {user.role.role_name}")
        print(f"  Status: {user.status}")
        if settings.is_production:
            print("  Password: (not shown)")
    except ProductionDbInitError as exc:
        print(f"ERROR: {exc}")
        sys.exit(1)
    finally:
        db.close()


def cmd_check(_: argparse.Namespace) -> None:
    from sqlalchemy import text

    from app.config import settings
    from app.database import engine

    print(f"Database URL: {settings.database_url.replace(settings.db_password, '****')}")
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        print("OK: PostgreSQL connection successful.")
    except Exception as exc:
        print(f"ERROR: Cannot connect to database.\n  {exc}")
        sys.exit(1)


def cmd_backfill_documentation_completion(args: argparse.Namespace) -> None:
    """Dry-run report for approved requests already fulfilled by approved media."""
    from app.database import SessionLocal
    from app.services.documentation_request_completion_backfill import (
        CompletionBackfillApplyDisabled,
        ProductionMutationRefused,
        format_backfill_report,
        run_completion_backfill,
    )

    dry_run = not bool(args.apply)
    db = SessionLocal()
    try:
        report = run_completion_backfill(db, dry_run=dry_run)
        print(format_backfill_report(report))
        if dry_run:
            print(
                "Dry-run only. Apply is disabled because request completion now "
                "requires Admin confirmation."
            )
    except (ProductionMutationRefused, CompletionBackfillApplyDisabled) as exc:
        print(f"ERROR: {exc}")
        raise SystemExit(1) from exc
    finally:
        db.close()


def cmd_repair_completed_request_calendars(args: argparse.Namespace) -> None:
    """Dry-run or repair calendar rows for requests already marked completed."""
    from app.database import SessionLocal
    from app.services.documentation_request_completion_backfill import (
        ProductionMutationRefused,
        format_calendar_repair_report,
        run_calendar_repair,
    )

    dry_run = not bool(args.apply)
    db = SessionLocal()
    try:
        report = run_calendar_repair(db, dry_run=dry_run)
        print(format_calendar_repair_report(report))
        if dry_run:
            print(
                "Dry-run only. Re-run with --apply on a non-production database to sync "
                "calendar status to completed (idempotent; never notifies)."
            )
    except ProductionMutationRefused as exc:
        print(f"ERROR: {exc}")
        raise SystemExit(1) from exc
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="ACCESS VisionCheck backend management",
        prog="manage.py",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="Optional env file (e.g. .env.waverep_test). Loaded before app settings and DB engine.",
    )
    sub = parser.add_subparsers(dest="command", help="Available commands")

    # python manage.py runserver
    run = sub.add_parser("runserver", help="Start the FastAPI development server")
    run.add_argument("--host", default=None, help="Bind host (default: API_HOST from .env)")
    run.add_argument("--port", type=int, default=None, help="Bind port (default: API_PORT from .env)")
    run.add_argument(
        "--no-reload",
        action="store_true",
        help="Disable auto-reload on file changes",
    )
    run.set_defaults(func=cmd_runserver)

    # python manage.py create_tables
    ct = sub.add_parser(
        "create_tables",
        help="Create all database tables + seed roles (dev admin or BOOTSTRAP_ADMIN_*)",
    )
    ct.set_defaults(func=cmd_create_tables)

    # python manage.py bootstrap_admin
    ba = sub.add_parser(
        "bootstrap_admin",
        help="Create the first approved Admin from CLI/env credentials (never prints password)",
    )
    ba.add_argument(
        "--name",
        default=None,
        help="Full name (optional; or BOOTSTRAP_ADMIN_NAME)",
    )
    ba.add_argument(
        "--email",
        default=None,
        help="Login email (or BOOTSTRAP_ADMIN_EMAIL)",
    )
    ba.add_argument(
        "--password",
        default=None,
        help="Login password (or BOOTSTRAP_ADMIN_PASSWORD). Never printed.",
    )
    ba.set_defaults(func=cmd_bootstrap_admin)

    # python manage.py createuser --email ... --password ...
    cu = sub.add_parser("createuser", help="Add a user account to the database")
    cu.add_argument("--name", required=True, help="Full name")
    cu.add_argument("--email", required=True, help="Login email")
    cu.add_argument("--password", required=True, help="Login password")
    cu.add_argument(
        "--role",
        default="Member",
        choices=["Admin", "Member", "Organization"],
        help="Account role (default: Member)",
    )
    cu.add_argument(
        "--approved",
        action="store_true",
        help="Set status to approved (can log in immediately)",
    )
    cu.set_defaults(func=cmd_createuser)

    # python manage.py check
    chk = sub.add_parser("check", help="Test PostgreSQL connection")
    chk.set_defaults(func=cmd_check)

    # python manage.py backfill_documentation_completion [--apply]
    bf = sub.add_parser(
        "backfill_documentation_completion",
        help=(
            "Dry-run report for approved documentation requests already fulfilled "
            "by admin-approved media. Apply cannot auto-complete requests."
        ),
    )
    bf.add_argument(
        "--apply",
        action="store_true",
        help="Apply is disabled. Dry-run reporting remains available.",
    )
    bf.set_defaults(func=cmd_backfill_documentation_completion)

    # python manage.py repair_completed_request_calendars [--apply]
    cr = sub.add_parser(
        "repair_completed_request_calendars",
        help=(
            "Dry-run (default) or sync calendar events to completed for documentation "
            "requests already marked completed (no notifications)"
        ),
    )
    cr.add_argument(
        "--apply",
        action="store_true",
        help="Apply calendar repairs (default is dry-run). Refused when APP_ENV=production.",
    )
    cr.set_defaults(func=cmd_repair_completed_request_calendars)

    def cmd_reset_data(args: argparse.Namespace) -> None:
        from app.config import settings
        from app.db_init_safety import ProductionDbInitError, assert_reset_data_allowed

        try:
            assert_reset_data_allowed(is_production=settings.is_production)
        except ProductionDbInitError as exc:
            print(f"ERROR: {exc}")
            sys.exit(1)

        from scripts.reset_operational_data import main as reset_main

        sys.argv = ["reset_operational_data.py"]
        if args.dry_run:
            sys.argv.append("--dry-run")
        if args.confirm:
            sys.argv.append("--confirm")
        if args.keep_demo_users:
            sys.argv.append("--keep-demo-users")
        if args.skip_upload_dir:
            sys.argv.append("--skip-upload-dir")
        reset_main()

    reset = sub.add_parser(
        "reset_data",
        help="Remove media, requests, notifications; keep Admin + real registered emails (dev/test only)",
    )
    reset.add_argument("--dry-run", action="store_true", help="Preview only (default)")
    reset.add_argument("--confirm", action="store_true", help="Apply reset (needs RESET_ACCESS_DATA=YES)")
    reset.add_argument("--keep-demo-users", action="store_true", help="Keep demo seed accounts")
    reset.add_argument("--skip-upload-dir", action="store_true", help="Do not delete uploads/ files")
    reset.set_defaults(func=cmd_reset_data)

    args = parser.parse_args()

    if not args.command:
        # Default to runserver when no command given (like many Django workflows)
        args = parser.parse_args(["runserver"] + sys.argv[1:])

    from app.env_bootstrap import bootstrap_environment

    try:
        bootstrap_environment(args.env_file)
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}")
        sys.exit(1)

    args.func(args)


if __name__ == "__main__":
    main()
