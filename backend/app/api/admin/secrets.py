from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import select

from app.deps import OrgContext, require, tenant_session
from app.errors import conflict, not_found
from app.models import Secret
from app.schemas.secrets import SecretCreate, SecretOut
from app.security import encrypt_secret
from app.services import audit

router = APIRouter(prefix="/secrets", tags=["secrets"])


@router.get("", response_model=list[SecretOut])
async def list_secrets(ctx: Annotated[OrgContext, Depends(require("editor"))]):
    async with tenant_session(ctx) as s:
        return (await s.scalars(select(Secret).where(Secret.org_id == ctx.org_id).order_by(Secret.name))).all()


@router.post("", response_model=SecretOut, status_code=201)
async def create_secret(body: SecretCreate, ctx: Annotated[OrgContext, Depends(require("org_admin"))]):
    async with tenant_session(ctx) as s:
        if await s.scalar(select(Secret.id).where(Secret.org_id == ctx.org_id, Secret.name == body.name)):
            raise conflict("a secret with this name exists", {"name": "already exists"})
        sec = Secret(org_id=ctx.org_id, name=body.name, kind=body.kind, ciphertext=encrypt_secret(body.value))
        s.add(sec)
        await s.flush()
        await s.refresh(sec)
        await audit.log(s, action="secret.create", org_id=ctx.org_id, user_id=ctx.user.id, target_type="secret", target_id=sec.id, diff={"name": body.name, "kind": body.kind}, ip=ctx.ip)
        return sec


@router.delete("/{secret_id}", status_code=204)
async def delete_secret(secret_id: UUID, ctx: Annotated[OrgContext, Depends(require("org_admin"))]):
    async with tenant_session(ctx) as s:
        sec = await s.scalar(select(Secret).where(Secret.id == secret_id, Secret.org_id == ctx.org_id))
        if sec is None:
            raise not_found("secret")
        await s.delete(sec)
        await audit.log(s, action="secret.delete", org_id=ctx.org_id, user_id=ctx.user.id, target_type="secret", target_id=secret_id, diff={"name": sec.name}, ip=ctx.ip)
