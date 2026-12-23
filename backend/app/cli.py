"""Admin CLI.

  python -m app.cli templates
  python -m app.cli seed-template hospital --org <org-slug> [--slug help-desk] [--provider gemini|fake] [--secret NAME]

Runs as the platform (RLS bypass) and attributes audit entries to the super admin.
"""

import argparse
import asyncio
import json

from sqlalchemy import select

from app.config import get_settings
from app.db import session_scope
from app.models import Organization, User
from app.services.templates import create_from_template, list_templates


async def _seed(args) -> None:
    async with session_scope(bypass=True) as s:
        org = await s.scalar(select(Organization).where(Organization.slug == args.org))
        if org is None:
            raise SystemExit(f"no organization with slug {args.org!r}")
        admin = await s.scalar(select(User).where(User.email == get_settings().superadmin_email.lower()))
        cfg = {}
        if args.provider:
            cfg["llm"] = {"provider": args.provider, **({"model": "fake"} if args.provider == "fake" else {})}
            cfg["embedding"] = {"provider": args.provider, **({"model": "fake"} if args.provider == "fake" else {})}
        if args.secret:
            cfg.setdefault("llm", {})["api_key_secret"] = args.secret
        bot = await create_from_template(s, org_id=org.id, key=args.template, name=args.name, slug=args.slug, config=cfg,
                                         sample_data=True, actor=admin.id if admin else None, ip=None)
        print(json.dumps({"bot_id": str(bot.id), "slug": bot.slug, "org": org.slug}))


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m app.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("templates")
    sp = sub.add_parser("seed-template")
    sp.add_argument("template")
    sp.add_argument("--org", required=True, help="organization slug")
    sp.add_argument("--name")
    sp.add_argument("--slug")
    sp.add_argument("--provider", choices=["gemini", "openai", "anthropic", "fake"])
    sp.add_argument("--secret", help="name of an llm_api_key secret in the org")
    a = p.parse_args()
    if a.cmd == "templates":
        print(json.dumps(list_templates(), indent=2))
    else:
        asyncio.run(_seed(a))


if __name__ == "__main__":
    main()
