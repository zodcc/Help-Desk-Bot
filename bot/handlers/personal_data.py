from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import Message
from aiogram.enums import ChatType
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from bot.database.models import Booking, BookingStatus
from bot.services.user_service import get_or_create_user

router = Router()

@router.message(F.text == "🧹 Удалить мои данные", F.chat.type == ChatType.PRIVATE)
async def delete_personal_data(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    user = await get_or_create_user(session, message.from_user)

    user.full_name = "Анонимный пользователь"
    user.phone = None
    user.username = None
    user.consent_given = False
    
    await session.execute(
        update(Booking)
        .where(Booking.user_id == user.id, Booking.status == BookingStatus.CONFIRMED)
        .values(status=BookingStatus.CANCELLED)
    )
    
    await session.commit()
    await message.answer("🧹 <b>Ваши персональные данные удалены.</b>\n\nМы стерли имя, телефон и отменили активные записи.")