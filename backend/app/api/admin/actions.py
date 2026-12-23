"""Actions (design §10): CRUD and a test runner (dry run by default)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import select

from app.deps import OrgContext, require, tenant_session
from app.engine.actions import ActionCtx, run
from app.models import Action
from app.schemas.actions import ActionCreate, ActionOut, ActionTestIn, ActionUpdate
from app.services import actions, audit, bots, entities
from app.services.fields import load_entities

router = APIRouter(tags=["actions"])
Viewer = Annotated[OrgContext, Depends(require("viewer"))]
Editor = Annotated[OrgContext, Depends(require("editor"))]


@router.get("/bots/{bot_id}/actions", response_model=list[ActionOut])
async def list_actions(bot_id: UUID, ctx: Viewer):
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        return (await s.scalars(select(Action).where(Action.bot_id == bot.id).order_by(Action.name))).all()


@router.post("/bots/{bot_id}/actions", response_model=ActionOut, status_code=201)
async def create_action(bot_id: UUID, body: ActionCreate, ctx: Editor):
    async with tenant_session(ctx) as s:
        bot = await bots.get_bot(s, ctx.org_id, bot_id)
        data = body.model_dump(mode="python")
        data["config"] = body.config.model_dump(mode="json", exclude_none=True)
        return await actions.create_action(s, bot, data, actor=ctx.user.id, ip=ctx.ip)


@router.get("/actions/{action_id}", response_model=ActionOut)
async def get_action(action_id: UUID, ctx: Viewer):
    async with tenant_session(ctx) as s:
        return await actions.get_action(s, ctx.org_id, action_id)


@router.patch("/actions/{action_id}", response_model=ActionOut)
async def update_action(action_id: UUID, body: ActionUpdate, ctx: Editor):
    async with tenant_session(ctx) as s:
        a = await actions.get_action(s, ctx.org_id, action_id)
        changes = body.model_dump(exclude_unset=True)
        if body.config is not None:
            changes["config"] = body.config.model_dump(mode="json", exclude_none=True)
        return await actions.update_action(s, a, changes, actor=ctx.user.id, ip=ctx.ip)


@router.delete("/actions/{action_id}", status_code=204)
async def delete_action(action_id: UUID, ctx: Editor):
    async with tenant_session(ctx) as s:
        a = await actions.get_action(s, ctx.org_id, action_id)
        await s.delete(a)
        await audit.log(s, action="action.delete", org_id=ctx.org_id, user_id=ctx.user.id, target_type="action", target_id=a.id, diff={"name": a.name}, ip=ctx.ip)


@router.post("/actions/{action_id}/test")
async def test_action(action_id: UUID, body: ActionTestIn, ctx: Editor):
    """Run the action with sample args. dry_run=true (default) runs every step and rolls back."""
    async with tenant_session(ctx) as s:
        a = await actions.get_action(s, ctx.org_id, action_id)
        if a.type == "external_query":  # read-only: always really runs
            from app.connectors.run import run_external

            return {"dry_run": False, **await run_external(ctx.org_id, a.bot_id, actions.action_dict(a), body.args)}
        ents = {e["id"]: e for e in await load_entities(s, a.bot_id)}
        ac = ActionCtx(s=s, org_id=ctx.org_id, bot_id=a.bot_id, action=actions.action_dict(a), entities_by_id=ents,
                       tz=await entities.bot_tz(s, a.bot_id), created_via="admin")
        result = await run(ac, body.args, "dry_run" if body.dry_run else "execute")
        if not body.dry_run and result.get("status") == "success":
            await audit.log(s, action="action.test", org_id=ctx.org_id, user_id=ctx.user.id, target_type="action", target_id=a.id,
                            diff={"ref_code": result.get("ref_code")}, ip=ctx.ip)
        result.pop("data", None)
        return {"dry_run": body.dry_run, **result}
