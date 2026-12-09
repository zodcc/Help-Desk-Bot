import logging
from aiogram import Router
from aiogram.types import ErrorEvent

router = Router()

@router.error()
async def global_error_handler(event: ErrorEvent):
    logging.error(f"❌ Глобальная ошибка: {event.exception}", exc_info=True)
    
    update = event.update
    if update and update.message:
        try:
            await update.message.answer(
                "😔 Произошла техническая ошибка. Мы уже работаем над её исправлением. Попробуйте позже."
            )
        except Exception:
            pass