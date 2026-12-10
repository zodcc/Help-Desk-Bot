import re
from aiogram import F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from bot.config import settings
from bot.database.models import User, Dialog, DialogStatus, CannedResponse
from bot.keyboards import main_menu_kb
from bot.services.operator_service import create_dialog, save_message
from bot.services.user_service import get_or_create_user

router = Router()

# Вспомогательная функция для создания кнопок из базы
async def get_canned_kb(session: AsyncSession) -> InlineKeyboardMarkup | None:
    result = await session.execute(select(CannedResponse))
    items = result.scalars().all()
    if not items:
        return None
    
    rows = []
    for item in items:
        # Обрезаем текст до 30 символов для кнопки
        button_text = item.text[:30] + "..." if len(item.text) > 30 else item.text
        rows.append([InlineKeyboardButton(text=button_text, callback_data=f"canned:{item.id}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

# ==========================================
# ЧАСТЬ 1: КЛИЕНТ
# ==========================================

@router.message(F.text == "👤 Связаться с оператором")
async def start_dialog(message: Message, state: FSMContext, session: AsyncSession) -> None:
    user = await get_or_create_user(session, message.from_user)
    dialog = await create_dialog(session, user.id)
    
    await state.set_state("in_dialog")
    await state.update_data(dialog_id=dialog.id)
    
    await message.answer("Вы подключены к оператору. Напишите ваш вопрос, и мы ответим вам здесь.")
    
    if settings.OPERATOR_CHAT_ID:
        await message.bot.send_message(
            chat_id=settings.OPERATOR_CHAT_ID,
            text=f"🆘 <b>Новый диалог #{dialog.id}</b>\n"
                 f"Клиент: {user.full_name or 'Аноним'} (@{user.username or 'нет'})\n\n"
                 f"<i>Чтобы ответить, сделайте Reply на сообщение клиента.</i>"
        )

@router.message(F.text, StateFilter("in_dialog"))
async def client_message(message: Message, state: FSMContext, session: AsyncSession) -> None:
    data = await state.get_data()
    dialog_id = data.get("dialog_id")
    
    result = await session.execute(select(Dialog.status).where(Dialog.id == dialog_id))
    status = result.scalar_one_or_none()

    if status == DialogStatus.CLOSED:
        await state.clear()
        await message.answer("Этот диалог уже завершен.", reply_markup=main_menu_kb())
        return
    
    user = await get_or_create_user(session, message.from_user)
    await save_message(session, dialog_id, "client", message.text)
    
    if settings.OPERATOR_CHAT_ID:
        kb = await get_canned_kb(session)
        await message.bot.send_message(
            chat_id=settings.OPERATOR_CHAT_ID,
            text=f"💬 <b>Диалог #{dialog_id}</b> | {user.full_name or 'Аноним'}:\n{message.text}",
            reply_markup=kb 
        )

# ==========================================
# ЧАСТЬ 2: ОПЕРАТОР
# ==========================================

@router.callback_query(F.data.startswith("canned:"))
async def send_canned_response(call: CallbackQuery, session: AsyncSession) -> None:
    canned_id = int(call.data.split(":")[1])
    original_text = call.message.text or ""
    match = re.search(r"Диалог #(\d+)", original_text, re.IGNORECASE)
    
    if not match:
        await call.answer("Не удалось найти ID диалога.", show_alert=True)
        return
        
    dialog_id = int(match.group(1))
    canned = await session.get(CannedResponse, canned_id)
    if not canned:
        return

    result = await session.execute(
        select(User.tg_id).join(Dialog, Dialog.user_id == User.id).where(Dialog.id == dialog_id)
    )
    client_tg_id = result.scalar_one_or_none()

    if client_tg_id:
        await call.bot.send_message(
            chat_id=client_tg_id,
            text=f"👨‍💻 <b>Оператор:</b>\n{canned.text}"
        )
        await save_message(session, dialog_id, "operator", canned.text)
        await call.message.edit_reply_markup(reply_markup=None)
        await call.answer("Ответ отправлен клиенту!")

@router.message(F.chat.id == settings.OPERATOR_CHAT_ID, Command("close"), F.reply_to_message)
async def close_dialog(message: Message, session: AsyncSession) -> None:
    original_text = message.reply_to_message.text or ""
    match = re.search(r"Диалог #(\d+)", original_text, re.IGNORECASE)
    
    if not match:
        await message.reply("⚠️ Сделайте Reply на сообщение бота.")
        return

    dialog_id = int(match.group(1))
    dialog = await session.get(Dialog, dialog_id)
    
    if dialog:
        dialog.status = DialogStatus.CLOSED
        await session.commit()
        
        result = await session.execute(select(User.tg_id).where(User.id == dialog.user_id))
        client_tg_id = result.scalar_one_or_none()
        
        if client_tg_id:
            await message.bot.send_message(
                chat_id=client_tg_id,
                text="Оператор завершил диалог. Если остались вопросы, задайте их снова.",
                reply_markup=main_menu_kb()
            )
        await message.reply(f"✅ Диалог #{dialog_id} закрыт.")

@router.message(F.chat.id == settings.OPERATOR_CHAT_ID, F.reply_to_message, F.text)
async def operator_reply(message: Message, session: AsyncSession) -> None:
    original_text = message.reply_to_message.text or ""
    match = re.search(r"Диалог #(\d+)", original_text, re.IGNORECASE)
    
    if not match:
        await message.reply("⚠️ Не могу найти ID диалога.")
        return

    dialog_id = int(match.group(1))
    result = await session.execute(
        select(User.tg_id).join(Dialog, Dialog.user_id == User.id).where(Dialog.id == dialog_id)
    )
    client_tg_id = result.scalar_one_or_none()

    if client_tg_id:
        try:
            await message.bot.send_message(
                chat_id=client_tg_id,
                text=f"👨‍💻 <b>Оператор:</b>\n{message.text}"
            )
            await save_message(session, dialog_id, "operator", message.text)
            await message.react([{"type": "emoji", "emoji": "👍"}])
        except Exception as e:
            await message.reply(f"❌ Ошибка отправки: {e}")