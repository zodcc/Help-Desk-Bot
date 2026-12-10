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

    dp.update.middleware(ThrottlingMiddleware(rate_limit=1.0))
    dp.update.middleware(DBSessionMiddleware())

    dp.include_router(start.router)
    dp.include_router(booking.router)
    dp.include_router(operator.router)
    dp.include_router(personal_data.router)
    dp.include_router(admin.router)
    dp.include_router(faq.router)
    dp.include_router(errors.router)

    asyncio.create_task(backup_scheduler())

    print("⏳ Подключение к Telegram...")
    try:
        await bot.delete_webhook(drop_pending_updates=True)
        print("✅ Связь с Telegram установлена.")
        
        logging.info("🚀 HelpDeskBot запущен! (Этап 9)")
        await dp.start_polling(bot)
    except Exception as e:
        print(f"❌ ОШИБКА ПРИ ЗАПУСКЕ: {e}")
    finally:
        print("⏳ Закрываем сессию...")
        await bot.session.close()
        print("✅ Сессия закрыта.")

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nБот остановлен вручную.")