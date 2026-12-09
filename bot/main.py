import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from bot.config import settings
from bot.middlewares.db import DBSessionMiddleware
from bot.middlewares.throttling import ThrottlingMiddleware
from bot.handlers import start, faq, booking, operator, personal_data, admin, errors
from bot.services.backup_service import backup_scheduler

logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

async def main() -> None:
    bot = Bot(
        token=settings.BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher()

    # 1. Антиспам
    dp.update.middleware(ThrottlingMiddleware(rate_limit=1.0))
    
    # 2. База данных
    dp.update.middleware(DBSessionMiddleware())

    # 3. Роутеры
    dp.include_router(start.router)
    dp.include_router(booking.router)
    dp.include_router(operator.router)
    dp.include_router(personal_data.router)
    dp.include_router(admin.router)
    dp.include_router(faq.router)
    
    # 4. Обработчик ошибок
    dp.include_router(errors.router)

    # 5. Бэкапы
    asyncio.create_task(backup_scheduler())

    await bot.delete_webhook(drop_pending_updates=True)
    logging.info("HelpDeskBot запущен! (Этап 7: Надёжность завершена)")
    await dp.start_polling(bot)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Бот остановлен.")