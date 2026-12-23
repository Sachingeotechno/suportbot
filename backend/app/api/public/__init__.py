from fastapi import APIRouter

from app.api.public import chat, plivo, twilio, voice, whatsapp

router = APIRouter(prefix="/api/v1")
router.include_router(chat.router)
router.include_router(whatsapp.router)
router.include_router(twilio.router)
router.include_router(plivo.router)
router.include_router(voice.router)
