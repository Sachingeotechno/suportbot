from fastapi import APIRouter

from app.api.admin import (actions, analytics, audit, auth, bots, channels, conversations, datasources, entities, knowledge, orgs,
                           platform, playground, secrets, users, webhooks)

router = APIRouter(prefix="/api/admin")
for m in (auth, orgs, secrets, audit, bots, knowledge, entities, actions, datasources, channels, conversations, analytics, playground, webhooks, users, platform):
    router.include_router(m.router)
