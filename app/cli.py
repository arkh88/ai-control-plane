"""Operator commands for the AI Control Plane.

Run inside the gateway container, for example:

    docker compose exec -T gateway python -m app.cli <command> ...

Commands:

    issue-key <application_id> [--expires-in-days N]
    rotate-key <credential_id> [--grace-hours N] [--expires-in-days N]
    revoke-key <credential_id>
    list-keys [--application <application_id>]
    deactivate-application <application_id>
    activate-application <application_id>
    seed
    issue-admin-key <name> --role admin|auditor [--expires-in-days N]
    revoke-admin-key <credential_id>
    list-admin-keys

New API keys are printed once, alone on standard output, so that
``API_KEY=$(...)`` captures them. Only their SHA-256 digest is stored.
Messages go to standard error. Exit codes: 0 done, 2 refused.
"""

import argparse
import re
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import Connection, Engine, select
from sqlalchemy.orm import Session

from app.admin_auth import ADMIN_KEY_PREFIX, ROLES
from app.credentials import IssuedKey, generate_api_key, utc_now
from app.governance_db import create_governance_engine, database_url_from_env
from app.governance_models import AdminCredential, ApiCredential, Application, Model
from app.model_registry import MODEL_ACCESS_DATA


class CommandError(Exception):
    """A refused operator command; the message is safe to print."""


@dataclass(frozen=True)
class KeyInfo:
    """One credential as an operator sees it. Never includes the digest."""

    credential_id: str
    application_id: str
    status: str
    created_at: datetime
    expires_at: datetime | None


@dataclass
class SeedReport:
    applications_added: list[str] = field(default_factory=list)
    applications_deactivated: list[str] = field(default_factory=list)
    models_added: list[str] = field(default_factory=list)
    models_deactivated: list[str] = field(default_factory=list)


def _aware(value: datetime | None) -> datetime | None:
    # SQLite (unit tests) drops the time zone; stored values are UTC.
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def _status(credential: ApiCredential, application: Application, now: datetime) -> str:
    if not credential.is_active:
        return "revoked"
    if not application.is_active:
        return "application-inactive"
    expires_at = _aware(credential.expires_at)
    if expires_at is not None and expires_at <= now:
        return "expired"
    return "active"


def _expiry(days: int | None, now: datetime) -> datetime | None:
    if days is None:
        return None
    if days < 1:
        raise CommandError("--expires-in-days must be at least 1.")
    return now + timedelta(days=days)


def _get_credential(session: Session, credential_id: str) -> ApiCredential:
    credential = session.get(ApiCredential, credential_id)
    if credential is None:
        raise CommandError(f"Credential {credential_id!r} not found.")
    return credential


def issue_key(
    engine: Engine | Connection,
    application_id: str,
    *,
    expires_in_days: int | None = None,
    now: datetime | None = None,
) -> IssuedKey:
    """Store a new credential for an application and return its key once."""

    now = now or utc_now()

    # Only applications in policies/data.json can be authorized by OPA,
    # so a key for any other application would be useless.
    if application_id not in MODEL_ACCESS_DATA.applications:
        raise CommandError(
            f"Application {application_id!r} is not in policies/data.json."
        )

    expires_at = _expiry(expires_in_days, now)
    issued = generate_api_key()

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


def revoke_key(
    engine: Engine | Connection,
    credential_id: str,
    *,
    now: datetime | None = None,
) -> bool:
    """Revoke a key. Returns False if it was already revoked."""

    with Session(engine) as session, session.begin():
        credential = _get_credential(session, credential_id)

        if not credential.is_active:
            return False

        credential.is_active = False
        credential.revoked_at = now or utc_now()

    return True


def rotate_key(
    engine: Engine | Connection,
    credential_id: str,
    *,
    grace_hours: int = 0,
    expires_in_days: int | None = None,
    now: datetime | None = None,
) -> IssuedKey:
    """Issue a replacement key and retire the old one, in one transaction.

    With ``grace_hours=0`` the old key is revoked immediately. Otherwise
    it keeps working until the grace period ends (or its own earlier
    expiry), so clients can switch without downtime.
    """

    now = now or utc_now()

    if grace_hours < 0 or grace_hours > 24 * 30:
        raise CommandError("--grace-hours must be between 0 and 720.")

    new_expires_at = _expiry(expires_in_days, now)
    issued = generate_api_key()

    with Session(engine) as session, session.begin():
        old = _get_credential(session, credential_id)
        application = session.get(Application, old.application_id)
        status = _status(old, application, now)

        if status != "active":
            raise CommandError(
                f"Credential {credential_id!r} is {status}; "
                "issue a new key instead of rotating."
            )

        if grace_hours == 0:
            old.is_active = False
            old.revoked_at = now
        else:
            grace_end = now + timedelta(hours=grace_hours)
            current = _aware(old.expires_at)
            old.expires_at = grace_end if current is None else min(current, grace_end)

        session.add(
            ApiCredential(
                credential_id=issued.credential_id,
                application_id=old.application_id,
                key_sha256=issued.key_sha256,
                expires_at=new_expires_at,
            )
        )

    return issued


def list_keys(
    engine: Engine | Connection,
    *,
    application_id: str | None = None,
    now: datetime | None = None,
) -> list[KeyInfo]:
    now = now or utc_now()
    query = (
        select(ApiCredential, Application)
        .join(Application)
        .order_by(ApiCredential.application_id, ApiCredential.created_at)
    )
    if application_id is not None:
        query = query.where(ApiCredential.application_id == application_id)

    with Session(engine) as session:
        return [
            KeyInfo(
                credential_id=credential.credential_id,
                application_id=credential.application_id,
                status=_status(credential, application, now),
                created_at=_aware(credential.created_at),
                expires_at=_aware(credential.expires_at),
            )
            for credential, application in session.execute(query)
        ]


def set_application_active(
    engine: Engine | Connection, application_id: str, active: bool
) -> None:
    """Turn every key of an application off (or back on) at once."""

    if active and application_id not in MODEL_ACCESS_DATA.applications:
        raise CommandError(
            f"Application {application_id!r} is not in policies/data.json."
        )

    with Session(engine) as session, session.begin():
        application = session.get(Application, application_id)
        if application is None:
            raise CommandError(f"Application {application_id!r} not found.")
        application.is_active = active


def seed(engine: Engine | Connection) -> SeedReport:
    """Make the applications and models tables match policies/data.json.

    Adds what is missing and deactivates what was removed. It never deletes
    rows, so evidence and credentials keep their history. Reactivating an
    application that is still listed is an explicit operator decision
    (activate-application), not something seed does.
    """

    report = SeedReport()
    wanted_apps = MODEL_ACCESS_DATA.applications
    wanted_models = MODEL_ACCESS_DATA.models

    with Session(engine) as session, session.begin():
        existing_apps = {
            a.application_id: a for a in session.scalars(select(Application))
        }

        for application_id in sorted(wanted_apps):
            if application_id not in existing_apps:
                session.add(
                    Application(
                        application_id=application_id, display_name=application_id
                    )
                )
                report.applications_added.append(application_id)

        for application_id, application in sorted(existing_apps.items()):
            if application_id not in wanted_apps and application.is_active:
                application.is_active = False
                report.applications_deactivated.append(application_id)

        existing_models = {m.model_id: m for m in session.scalars(select(Model))}

        for model_id, entry in sorted(wanted_models.items()):
            model = existing_models.get(model_id)
            if model is None:
                session.add(
                    Model(model_id=model_id, provider_id=entry.provider, is_active=True)
                )
                report.models_added.append(model_id)
            else:
                model.provider_id = entry.provider
                model.is_active = True

        for model_id, model in sorted(existing_models.items()):
            if model_id not in wanted_models and model.is_active:
                model.is_active = False
                report.models_deactivated.append(model_id)

    return report


ADMIN_NAME_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@-]{0,63}")


@dataclass(frozen=True)
class AdminKeyInfo:
    credential_id: str
    name: str
    role: str
    status: str
    created_at: datetime
    expires_at: datetime | None


def _admin_status(credential: AdminCredential, now: datetime) -> str:
    if not credential.is_active:
        return "revoked"
    expires_at = _aware(credential.expires_at)
    if expires_at is not None and expires_at <= now:
        return "expired"
    return "active"


def issue_admin_key(
    engine: Engine | Connection,
    name: str,
    *,
    role: str,
    expires_in_days: int | None = None,
    now: datetime | None = None,
) -> IssuedKey:
    """Create an administrator key. Running this needs container access:
    that is the bootstrap trust anchor (threat boundary B4)."""

    now = now or utc_now()

    if not ADMIN_NAME_PATTERN.fullmatch(name):
        raise CommandError("Name must be 1-64 letters, digits, '.', '_', '@' or '-'.")
    if role not in ROLES:
        raise CommandError(f"Role must be one of: {', '.join(ROLES)}.")

    expires_at = _expiry(expires_in_days, now)
    issued = generate_api_key(ADMIN_KEY_PREFIX)

    with Session(engine) as session, session.begin():
        session.add(
            AdminCredential(
                credential_id=issued.credential_id,
                name=name,
                role=role,
                key_sha256=issued.key_sha256,
                expires_at=expires_at,
            )
        )

    return issued


def revoke_admin_key(
    engine: Engine | Connection,
    credential_id: str,
    *,
    now: datetime | None = None,
) -> bool:
    with Session(engine) as session, session.begin():
        credential = session.get(AdminCredential, credential_id)
        if credential is None:
            raise CommandError(f"Administrator credential {credential_id!r} not found.")
        if not credential.is_active:
            return False
        credential.is_active = False
        credential.revoked_at = now or utc_now()
    return True


def list_admin_keys(
    engine: Engine | Connection,
    *,
    now: datetime | None = None,
) -> list[AdminKeyInfo]:
    now = now or utc_now()
    query = select(AdminCredential).order_by(AdminCredential.created_at)
    with Session(engine) as session:
        return [
            AdminKeyInfo(
                credential_id=c.credential_id,
                name=c.name,
                role=c.role,
                status=_admin_status(c, now),
                created_at=_aware(c.created_at),
                expires_at=_aware(c.expires_at),
            )
            for c in session.scalars(query)
        ]


def _format_time(value: datetime | None) -> str:
    return "-" if value is None else value.astimezone(UTC).strftime("%Y-%m-%dT%H:%MZ")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)

    issue = commands.add_parser("issue-key", help="Issue a new API key.")
    issue.add_argument("application_id")
    issue.add_argument("--expires-in-days", type=int, default=None)

    rotate = commands.add_parser("rotate-key", help="Replace a key.")
    rotate.add_argument("credential_id")
    rotate.add_argument("--grace-hours", type=int, default=0)
    rotate.add_argument("--expires-in-days", type=int, default=None)

    revoke = commands.add_parser("revoke-key", help="Revoke a key now.")
    revoke.add_argument("credential_id")

    listing = commands.add_parser("list-keys", help="List keys (never secrets).")
    listing.add_argument("--application", default=None)

    deactivate = commands.add_parser(
        "deactivate-application", help="Turn off every key of an application."
    )
    deactivate.add_argument("application_id")

    activate = commands.add_parser(
        "activate-application", help="Turn an application's keys back on."
    )
    activate.add_argument("application_id")

    commands.add_parser("seed", help="Sync applications and models from data.json.")

    admin_issue = commands.add_parser(
        "issue-admin-key", help="Issue an administrator key."
    )
    admin_issue.add_argument("name")
    admin_issue.add_argument("--role", choices=ROLES, required=True)
    admin_issue.add_argument("--expires-in-days", type=int, default=None)

    admin_revoke = commands.add_parser(
        "revoke-admin-key", help="Revoke an administrator key now."
    )
    admin_revoke.add_argument("credential_id")

    commands.add_parser("list-admin-keys", help="List administrator keys.")

    return parser


def _run(engine: Engine, args: argparse.Namespace) -> None:
    def info(message: str) -> None:
        print(message, file=sys.stderr)

    if args.command == "issue-key":
        issued = issue_key(
            engine, args.application_id, expires_in_days=args.expires_in_days
        )
        info(
            f"Issued credential {issued.credential_id} for {args.application_id}. "
            "Store the key now; it is not shown again."
        )
        print(issued.api_key)

    elif args.command == "rotate-key":
        issued = rotate_key(
            engine,
            args.credential_id,
            grace_hours=args.grace_hours,
            expires_in_days=args.expires_in_days,
        )
        old_state = (
            "revoked now"
            if args.grace_hours == 0
            else f"valid for {args.grace_hours} more hour(s)"
        )
        info(
            f"Rotated {args.credential_id} -> {issued.credential_id}; "
            f"old key {old_state}. Store the new key now; it is not shown again."
        )
        print(issued.api_key)

    elif args.command == "revoke-key":
        if revoke_key(engine, args.credential_id):
            info(f"Revoked credential {args.credential_id}.")
        else:
            info(f"Credential {args.credential_id} was already revoked.")

    elif args.command == "list-keys":
        print("CREDENTIAL_ID\tAPPLICATION\tSTATUS\tCREATED\tEXPIRES")
        for key in list_keys(engine, application_id=args.application):
            print(
                f"{key.credential_id}\t{key.application_id}\t{key.status}\t"
                f"{_format_time(key.created_at)}\t{_format_time(key.expires_at)}"
            )

    elif args.command in {"deactivate-application", "activate-application"}:
        active = args.command == "activate-application"
        set_application_active(engine, args.application_id, active)
        state = "activated" if active else "deactivated: all its keys now return 401"
        info(f"Application {args.application_id} {state}.")

    elif args.command == "issue-admin-key":
        issued = issue_admin_key(
            engine, args.name, role=args.role, expires_in_days=args.expires_in_days
        )
        info(
            f"Issued {args.role} key {issued.credential_id} for {args.name}. "
            "Store the key now; it is not shown again."
        )
        print(issued.api_key)

    elif args.command == "revoke-admin-key":
        if revoke_admin_key(engine, args.credential_id):
            info(f"Revoked administrator credential {args.credential_id}.")
        else:
            info(f"Administrator credential {args.credential_id} was already revoked.")

    elif args.command == "list-admin-keys":
        print("CREDENTIAL_ID\tNAME\tROLE\tSTATUS\tCREATED\tEXPIRES")
        for key in list_admin_keys(engine):
            print(
                f"{key.credential_id}\t{key.name}\t{key.role}\t{key.status}\t"
                f"{_format_time(key.created_at)}\t{_format_time(key.expires_at)}"
            )

    elif args.command == "seed":
        report = seed(engine)
        info(
            "Seed: applications added "
            f"{report.applications_added or '-'}, deactivated "
            f"{report.applications_deactivated or '-'}; models added "
            f"{report.models_added or '-'}, deactivated "
            f"{report.models_deactivated or '-'}."
        )


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)

    engine = create_governance_engine(database_url_from_env())
    try:
        _run(engine, args)
    except CommandError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        engine.dispose()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
