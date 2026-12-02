"""CLI utility for idempotent seeding and Admin user creation (Diagram 2 flow)."""

from __future__ import annotations

import argparse
import getpass
import json
import sys

from app.backend.core.config import load_settings
from app.backend.core.database import close_engine, get_session, init_engine
from app.backend.modules.auth.service import AuthService
from app.backend.modules.policies.rag_qdrant import QdrantMultiTenantRAG
from app.backend.modules.policies.service import PolicyService


def cmd_seed() -> int:
    settings = load_settings()
    init_engine(settings)
    rag = QdrantMultiTenantRAG(settings)
    try:
        with get_session(settings) as db:
            tok_count = AuthService().sync_tenants_and_auth_tokens(db, settings.data_dir)
            pol_summary = PolicyService().seed_documents_from_file(db, settings.data_dir, rag)
        print(
            json.dumps(
                {
                    "auth_tokens": tok_count,
                    **pol_summary,
                },
                indent=2,
            ),
            flush=True,
        )
    finally:
        close_engine()
    return 0


def cmd_create_admin(args: argparse.Namespace) -> int:
    settings = load_settings()
    init_engine(settings)
    email = args.email or input("Admin email: ").strip()
    display_name = args.name or input("Admin display name: ").strip() or "Tenant Admin"
    tenant_id = args.tenant or input("Tenant ID (e.g. atlas, boreal): ").strip()
    password = args.password or getpass.getpass("Admin password: ")
    if len(password) < 6:
        print("Error: Password must be at least 6 characters.", file=sys.stderr)
        return 1
    try:
        with get_session(settings) as db:
            user = AuthService().create_admin_user(
                db,
                email=email,
                display_name=display_name,
                password=password,
                tenant_id=tenant_id,
            )
        print(
            json.dumps(
                {
                    "created": True,
                    "user_id": user.user_id,
                    "email": user.email,
                    "display_name": user.display_name,
                    "tenant_id": tenant_id,
                    "role": "admin",
                },
                indent=2,
            ),
            flush=True,
        )
    finally:
        close_engine()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Payment Support Admin & Seeding CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("seed", help="Idempotently seed auth tokens, policy documents, and Qdrant vectors.")

    admin_p = sub.add_parser("create-admin", help="Create or update an Admin user in PostgreSQL.")
    admin_p.add_argument("--email", help="Admin email address")
    admin_p.add_argument("--name", help="Admin display name")
    admin_p.add_argument("--tenant", help="Tenant ID (e.g., atlas, boreal)")
    admin_p.add_argument("--password", help="Admin password")

    args = parser.parse_args()
    if args.command == "seed":
        return cmd_seed()
    if args.command == "create-admin":
        return cmd_create_admin(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
