"""Operator commands for the AI Control Plane.

Usage (inside the gateway container):

    python -m app.cli issue-key <application_id> [--expires-in-days N]

The new API key is printed once, on standard output. Only its SHA-256
digest is stored. More commands (rotate, revoke, list) arrive in P9.
"""

import argparse
import sys
from datetime import datetime, timedelta

from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.credentials import IssuedKey, generate_api_key, utc_now
from app.governance_db import create_governance_engine, database_url_from_env
from app.governance_models import ApiCredential, Application
from app.model_registry import MODEL_ACCESS_DATA


class CommandError(Exception):
    """A refused operator command; the message is safe to print."""


def issue_key(
    engine: Engine,
    application_id: str,
    *,
    expires_in_days: int | None = None,
    now: datetime | None = None,
) -> IssuedKey:
    """Store a new credential for an application and return its key once."""

    # Only applications in policies/data.json can be authorized by OPA,
    # so a key for any other application would be useless.
    if application_id not in MODEL_ACCESS_DATA.applications:
        raise CommandError(
            f"Application {application_id!r} is not in policies/data.json."
        )

    if expires_in_days is not None and expires_in_days < 1:
        raise CommandError("--expires-in-days must be at least 1.")

    issued = generate_api_key()
    expires_at = None
    if expires_in_days is not None:
        expires_at = (now or utc_now()) + timedelta(days=expires_in_days)

    with Session(engine) as session, session.begin():
        application = session.get(Application, application_id)

        if application is None:
            session.add(
                Application(
                    application_id=application_id,
                    display_name=application_id,
                )
            )
        elif not application.is_active:
            raise CommandError(f"Application {application_id!r} is inactive.")

        session.add(
            ApiCredential(
                credential_id=issued.credential_id,
                application_id=application_id,
                key_sha256=issued.key_sha256,
                expires_at=expires_at,
            )
        )

    return issued


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)

    issue = commands.add_parser("issue-key", help="Issue a new API key.")
    issue.add_argument("application_id")
    issue.add_argument("--expires-in-days", type=int, default=None)

    args = parser.parse_args(argv)

    engine = create_governance_engine(database_url_from_env())
    try:
        issued = issue_key(
            engine,
            args.application_id,
            expires_in_days=args.expires_in_days,
        )
    except CommandError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        engine.dispose()

    print(
        f"Issued credential {issued.credential_id} for {args.application_id}. "
        "Store the key now; it is not shown again.",
        file=sys.stderr,
    )
    print(issued.api_key)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
