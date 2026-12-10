import re
from aiogram import F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardRemove
from aiogram.enums import ChatType
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from bot.config import settings
from bot.database.models import User, Dialog, DialogStatus, CannedResponse
from bot.keyboards import main_menu_kb, faq_suggestions_kb, exit_dialog_kb
from bot.services.operator_service import create_dialog, save_message, get_active_dialog
from bot.services.user_service import get_or_create_user
from bot.services.faq_service import find_answer, get_popular_faqs

router = Router()

async def get_canned_kb(session: AsyncSession) -> InlineKeyboardMarkup | None:
    result = await session.execute(select(CannedResponse))
    items = result.scalars().all()
    if not items:
        return None
    rows = []
    for item in items:
        button_text = item.text[:30] + "..." if len(item.text) > 30 else item.text
        rows.append([InlineKeyboardButton(text=button_text, callback_data=f"canned:{item.id}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

# ==========================================
# СПЕЦИАЛЬНАЯ КОМАНДА ДЛЯ ОЧИСТКИ МЕНЮ В ГРУППЕ
# ==========================================
@router.message(F.chat.id == settings.OPERATOR_CHAT_ID, Command("clearmenu"))
async def clear_group_menu(message: Message) -> None:
    await message.answer("🧹 Кнопки главного меню успешно удалены из этого чата.", reply_markup=ReplyKeyboardRemove())

# ==========================================
# ЧАСТЬ 1: КЛИЕНТ
# ==========================================

@router.message(F.text == "👤 Связаться с оператором", F.chat.type == ChatType.PRIVATE)
async def start_dialog(message: Message, state: FSMContext, session: AsyncSession) -> None:
    user = await get_or_create_user(session, message.from_user)
    
    active_dialog = await get_active_dialog(session, user.id)
    
    if active_dialog:
        await state.set_state("in_dialog")
        await state.update_data(dialog_id=active_dialog.id)
        await message.answer(
            "Вы уже находитесь в диалоге с оператором.\nНапишите ваш вопрос, или нажмите кнопку ниже, чтобы выйти:",
            reply_markup=exit_dialog_kb()
        )
        return

    dialog = await create_dialog(session, user.id)
    await state.set_state("in_dialog")
    await state.update_data(dialog_id=dialog.id)
    
    await message.answer(
        "Вы подключены к оператору. Напишите ваш вопрос, и мы ответим вам здесь.\n\n"
        "Чтобы вернуться в меню, нажмите кнопку ниже:",
        reply_markup=exit_dialog_kb()
    )
    
    if settings.OPERATOR_CHAT_ID:
        kb = await get_canned_kb(session)
        username_text = f" (@{user.username})" if user.username else ""
        
        await message.bot.send_message(
            chat_id=settings.OPERATOR_CHAT_ID,
            text=f"🆘 <b>Новый диалог #{dialog.id}</b>\n"
                 f"Клиент: {user.full_name or 'Аноним'}{username_text}\n\n"
                 f"<i>Чтобы ответить, сделайте Reply или нажмите кнопку.\nЧтобы закрыть, напишите /close.</i>",
            reply_markup=kb
        )

@router.message(F.text, StateFilter("in_dialog"), F.chat.type == ChatType.PRIVATE)
async def client_message(message: Message, state: FSMContext, session: AsyncSession) -> None:
    data = await state.get_data()
    dialog_id = data.get("dialog_id")
    
    result = await session.execute(select(Dialog.status).where(Dialog.id == dialog_id))
    status = result.scalar_one_or_none()

    if status == DialogStatus.CLOSED:
        await state.clear()
        ignore_buttons = ["📅 Записаться на занятие", "📋 Мои записи", "👤 Связаться с оператором", "🧹 Удалить мои данные"]
        if message.text in ignore_buttons:
            return

        answer = await find_answer(session, message.text)
        if answer:
            await message.answer(answer, reply_markup=main_menu_kb())
        else:
            faqs = await get_popular_faqs(session, limit=4)
            if faqs:
                await message.answer("Я не совсем понял ваш вопрос 🤔\n\nВозможно, вы искали это:", reply_markup=faq_suggestions_kb(faqs))
            else:
                await message.answer("К сожалению, я не нашел ответа. Нажмите «👤 Связаться с оператором».", reply_markup=main_menu_kb())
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

# --- ОБРАБОТЧИК КНОПКИ "ЗАВЕРШИТЬ ДИАЛОГ" ---
@router.callback_query(F.data == "client_exit_dialog")
async def client_exit_dialog(call: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    data = await state.get_data()
    dialog_id = data.get("dialog_id")
    
    if dialog_id:
        dialog = await session.get(Dialog, dialog_id)
        if dialog and dialog.status == DialogStatus.OPEN:
            dialog.status = DialogStatus.CLOSED
            await session.commit()
            
            if settings.OPERATOR_CHAT_ID:
                user = await get_or_create_user(session, call.from_user)
                await call.bot.send_message(
                    chat_id=settings.OPERATOR_CHAT_ID,
                    text=f"🚪 <b>Клиент покинул диалог #{dialog_id}</b>\nКлиент: {user.full_name or 'Аноним'}"
                )
    
    await state.clear()
    await call.message.delete()
    await call.message.answer("Вы завершили диалог. Возвращаю в главное меню.", reply_markup=main_menu_kb())
    await call.answer("Диалог завершен")

# ==========================================
# ЧАСТЬ 2: ОПЕРАТОР (В ГРУППЕ)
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
    
    # ПРОВЕРКА: не закрыт ли диалог
    dialog = await session.get(Dialog, dialog_id)
    if not dialog or dialog.status == DialogStatus.CLOSED:
        await call.answer("Этот диалог уже завершен. Вы не можете отправить сообщение.", show_alert=True)
        return

    canned = await session.get(CannedResponse, canned_id)
    if not canned:
        return
    result = await session.execute(select(User.tg_id).join(Dialog, Dialog.user_id == User.id).where(Dialog.id == dialog_id))
    client_tg_id = result.scalar_one_or_none()
    if client_tg_id:
        await call.bot.send_message(chat_id=client_tg_id, text=f"👨‍💻 <b>Оператор:</b>\n{canned.text}")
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
    
    if dialog and dialog.status == DialogStatus.OPEN:
        dialog.status = DialogStatus.CLOSED
        await session.commit()
        result = await session.execute(select(User.tg_id).where(User.id == dialog.user_id))
        client_tg_id = result.scalar_one_or_none()
        if client_tg_id:
            await message.bot.send_message(
                chat_id=client_tg_id, 
                text="Оператор завершил диалог. Вы вернулись в главное меню.", 
                reply_markup=main_menu_kb()
            )
        await message.reply(f"✅ Диалог #{dialog_id} закрыт.")
    else:
        await message.reply("⚠️ Этот диалог уже был закрыт.")

@router.message(F.chat.id == settings.OPERATOR_CHAT_ID, F.reply_to_message, F.text)
async def operator_reply(message: Message, session: AsyncSession) -> None:
    if message.text.startswith("/"):
        return
    original_text = message.reply_to_message.text or ""
    match = re.search(r"Диалог #(\d+)", original_text, re.IGNORECASE)
    if not match:
        await message.reply("⚠️ Не могу найти ID диалога.")
        return
        
    dialog_id = int(match.group(1))
    
    # ПРОВЕРКА: не закрыт ли диалог
    dialog = await session.get(Dialog, dialog_id)
    if not dialog or dialog.status == DialogStatus.CLOSED:
        await message.reply("⚠️ Этот диалог уже завершен. Вы не можете отправить сообщение.")
        return

    result = await session.execute(select(User.tg_id).join(Dialog, Dialog.user_id == User.id).where(Dialog.id == dialog_id))
    client_tg_id = result.scalar_one_or_none()
    if client_tg_id:
        try:
            await message.bot.send_message(chat_id=client_tg_id, text=f"👨‍💻 <b>Оператор:</b>\n{message.text}")
            await save_message(session, dialog_id, "operator", message.text)
            await message.react([{"type": "emoji", "emoji": "👍"}])
        except Exception as e:
            await message.reply(f"❌ Ошибка отправки: {e}")