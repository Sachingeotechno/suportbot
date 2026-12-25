from fastapi import APIRouter, Request

from app.config import get_settings
from app.deps import CurrentUser, client_ip
from app.errors import AppError
from app.schemas.auth import SignupIn, SignupOptions, SignupOut, ChangePasswordIn, LoginIn, MeOut, ProfileIn, RefreshIn, TokenPair, TotpCodeIn, TotpDisableIn, TotpSetupOut, UserOut
from app.services import auth, signup as signup_svc, templates
from app.services.ratelimit import login_limiter

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=TokenPair)
async def login(body: LoginIn, request: Request):
    ip = client_ip(request)
    if not login_limiter.hit(f"login:{ip}", get_settings().login_rate_limit_per_minute):
        raise AppError(429, "rate_limited", "too many login attempts, try again in a minute")
    user, access, refresh = await auth.login(body.email, body.password, ip, body.totp_code)
    return TokenPair(access_token=access, refresh_token=refresh, user=UserOut.model_validate(user))


@router.get("/signup", response_model=SignupOptions)
async def signup_options():
    """Public: is sign-up open, and which templates can the first bot start from."""
    enabled = get_settings().signup_enabled
    return SignupOptions(enabled=enabled, templates=templates.list_templates() if enabled else [])


@router.post("/signup", response_model=SignupOut, status_code=201)
async def signup(body: SignupIn, request: Request):
    settings = get_settings()
    if not settings.signup_enabled:
        raise AppError(403, "signup_closed", "Sign-up is closed. Ask your administrator for an account.")
    ip = client_ip(request)
    if not login_limiter.hit(f"signup:{ip}", settings.signup_rate_limit_per_hour, window_s=3600):
        raise AppError(429, "rate_limited", "Too many sign-ups from this address. Try again later.")
    user, access, refresh, org_id, bot_id = await signup_svc.signup(
        email=body.email, password=body.password, full_name=body.full_name.strip(), org_name=body.org_name.strip(),
        bot_name=body.bot_name.strip(), template=body.template or None, ip=ip)
    return SignupOut(access_token=access, refresh_token=refresh, user=UserOut.model_validate(user), org_id=org_id, bot_id=bot_id)


@router.post("/refresh", response_model=TokenPair)
async def refresh(body: RefreshIn):
    user, access, new_refresh = await auth.refresh(body.refresh_token)
    return TokenPair(access_token=access, refresh_token=new_refresh, user=UserOut.model_validate(user))


@router.post("/logout", status_code=204)
async def logout(body: RefreshIn):
    await auth.logout(body.refresh_token)


@router.get("/me", response_model=MeOut)
async def me(user: CurrentUser):
    return MeOut(user=UserOut.model_validate(user), memberships=await auth.memberships_of(user.id))


@router.patch("/me", response_model=UserOut)
async def update_me(body: ProfileIn, user: CurrentUser, request: Request):
    u = await auth.update_profile(user.id, full_name=body.full_name, email=body.email, current_password=body.current_password,
                                  ip=client_ip(request))
    return UserOut.model_validate(u)


@router.post("/me/password", status_code=204)
async def change_password(body: ChangePasswordIn, user: CurrentUser, request: Request):
    await auth.change_password(user.id, body.current_password, body.new_password, client_ip(request))


@router.post("/me/totp/setup", response_model=TotpSetupOut)
async def totp_setup(user: CurrentUser, request: Request):
    """Start 2FA: returns a new secret (shown once) for an authenticator app. Not active until confirmed."""
    return await auth.totp_setup(user.id, client_ip(request))


@router.post("/me/totp/enable", status_code=204)
async def totp_enable(body: TotpCodeIn, user: CurrentUser, request: Request):
    await auth.totp_enable(user.id, body.code, client_ip(request))


@router.post("/me/totp/disable", status_code=204)
async def totp_disable(body: TotpDisableIn, user: CurrentUser, request: Request):
    await auth.totp_disable(user.id, body.password, body.code, client_ip(request))
