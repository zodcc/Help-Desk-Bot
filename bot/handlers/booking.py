from datetime import datetime
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, ReplyKeyboardRemove
from aiogram.enums import ChatType
from sqlalchemy.ext.asyncio import AsyncSession

from bot.keyboards import (
    confirm_kb, dates_kb, main_menu_kb, slots_kb, name_kb, phone_reply_kb, my_bookings_kb, promo_kb
)
from bot.services.booking_service import (
    book_slot, get_available_dates, get_free_slots_for_date, get_user_bookings, cancel_client_booking
)
from bot.services.user_service import get_or_create_user
from bot.services.promo_service import check_promo
from bot.states import BookingSG
from bot.services.finance_service import get_setting

router = Router()

@router.message(Command("cancel"), F.chat.type == ChatType.PRIVATE)
async def cancel_cmd(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Действие отменено.", reply_markup=main_menu_kb())

# --- МОИ ЗАПИСИ ---
@router.message(F.text == "📋 Мои записи", F.chat.type == ChatType.PRIVATE)
async def show_my_bookings(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    user = await get_or_create_user(session, message.from_user)
    bookings = await get_user_bookings(session, user.id)
    
    if not bookings:
        await message.answer("У вас пока нет активных записей.", reply_markup=main_menu_kb())
        return
    await message.answer("Ваши активные записи:\nНажмите, чтобы отменить.", reply_markup=my_bookings_kb(bookings))

@router.callback_query(F.data.startswith("client_cancel:"))
async def cancel_my_booking(call: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    booking_id = int(call.data.split(":")[1])
    user = await get_or_create_user(session, call.from_user)
    success = await cancel_client_booking(session, booking_id, user.id)
    
    if success:
        await call.answer("Запись отменена!", show_alert=True)
        await call.message.delete()
        await call.message.answer("Вы отменили запись. Слот свободен.", reply_markup=main_menu_kb())
    else:
        await call.answer("Не удалось отменить.", show_alert=True)

# --- ЗАПИСЬ (FSM) ---
@router.message(F.text == "📅 Записаться на занятие", F.chat.type == ChatType.PRIVATE)
async def start_booking(message: Message, state: FSMContext, session: AsyncSession) -> None:
    await state.clear()
    dates = await get_available_dates(session)
    if not dates:
        await message.answer("Нет свободных слотов.", reply_markup=main_menu_kb())
        return
    await state.set_state(BookingSG.choose_date)
    await message.answer("Выберите дату:", reply_markup=dates_kb(dates))

@router.callback_query(F.data == "booking:back_to_dates")
async def back_to_dates(call: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    dates = await get_available_dates(session)
    await state.set_state(BookingSG.choose_date)
    await call.message.edit_text("Выберите дату:", reply_markup=dates_kb(dates))
    await call.answer()

@router.callback_query(BookingSG.choose_date, F.data.startswith("date:"))
async def choose_date(call: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    iso_date = call.data.split(":")[1]
    d = datetime.fromisoformat(iso_date).date()
    slots = await get_free_slots_for_date(session, d)
    
    if not slots:
        await call.answer("Мест нет", show_alert=True)
        dates = await get_available_dates(session)
        await call.message.edit_text("Выберите другую дату:", reply_markup=dates_kb(dates))
        return

    await state.update_data(slot_date=iso_date)
    await state.set_state(BookingSG.choose_slot)
    await call.message.edit_text(f"Время на {d.strftime('%d.%m.%Y')}:", reply_markup=slots_kb(slots))
    await call.answer()

@router.callback_query(BookingSG.choose_slot, F.data.startswith("slot:"))
async def choose_slot(call: CallbackQuery, state: FSMContext) -> None:
    slot_id = int(call.data.split(":")[1])
    await state.update_data(slot_id=slot_id)
    
    await state.set_state(BookingSG.enter_promo)
    await call.message.edit_text(
        "Есть ли у вас промокод на скидку?\n\n"
        "Введите его текстом или нажмите «Пропустить»:",
        reply_markup=promo_kb()
    )
    await call.answer()

@router.callback_query(F.data == "promo:skip")
async def skip_promo(call: CallbackQuery, state: FSMContext) -> None:
    await state.update_data(promo_code=None)
    await state.set_state(BookingSG.enter_name)
    await call.message.edit_text("Введите ваше имя:", reply_markup=name_kb())
    await call.answer()

@router.message(BookingSG.enter_promo, F.text, F.chat.type == ChatType.PRIVATE)
async def enter_promo(message: Message, state: FSMContext, session: AsyncSession) -> None:
    code = message.text.strip()
    promo = await check_promo(session, code)
    
    if promo:
        await state.update_data(promo_code=promo.code)
        await message.answer(f"✅ Промокод применен! Скидка {promo.discount_percent}%.")
    else:
        await message.answer("❌ Такого промокода нет. Попробуйте другой или нажмите «Пропустить» выше.")
        return 

    await state.set_state(BookingSG.enter_name)
    await message.answer("Введите ваше имя:", reply_markup=name_kb())

@router.callback_query(F.data == "booking:back_to_slots")
async def back_to_slots(call: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    data = await state.get_data()
    d = datetime.fromisoformat(data.get('slot_date')).date()
    slots = await get_free_slots_for_date(session, d)
    await state.set_state(BookingSG.choose_slot)
    await call.message.edit_text(f"Время на {d.strftime('%d.%m.%Y')}:", reply_markup=slots_kb(slots))
    await call.answer()

@router.message(BookingSG.enter_name, F.text, F.chat.type == ChatType.PRIVATE)
async def enter_name(message: Message, state: FSMContext) -> None:
    name = message.text.strip()
    if len(name) < 2:
        await message.answer("Слишком коротко:", reply_markup=name_kb())
        return
    await state.update_data(full_name=name)
    await state.set_state(BookingSG.enter_phone)
    await message.answer("Введите телефон:", reply_markup=phone_reply_kb())

@router.callback_query(F.data == "booking:back_to_name")
async def back_to_name(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(BookingSG.enter_name)
    await call.message.answer("Введите имя:", reply_markup=name_kb())
    await call.message.delete()
    await call.answer()

@router.message(BookingSG.enter_phone, F.contact)
async def enter_phone_contact(message: Message, state: FSMContext, session: AsyncSession) -> None:
    if message.contact.user_id != message.from_user.id:
        await message.answer("Это не ваш контакт.", reply_markup=phone_reply_kb())
        return
    await process_phone(message, state, message.contact.phone_number, session)

@router.message(BookingSG.enter_phone, F.text, F.chat.type == ChatType.PRIVATE)
async def enter_phone_text(message: Message, state: FSMContext, session: AsyncSession) -> None:
    text = message.text.strip()
    if text == "⬅️ Назад":
        await state.set_state(BookingSG.enter_name)
        await message.answer("Введите имя:", reply_markup=name_kb())
        return
    digits = "".join(ch for ch in text if ch.isdigit())
    if not (10 <= len(digits) <= 15):
        await message.answer("Неверный номер:", reply_markup=phone_reply_kb())
        return
    await process_phone(message, state, text, session)

async def process_phone(message: Message, state: FSMContext, phone: str, session: AsyncSession) -> None:
    await state.update_data(phone=phone)
    data = await state.get_data()
    await state.set_state(BookingSG.confirm)

    base_price = float(await get_setting(session, "default_price") or 1500)

    promo_code = data.get("promo_code")
    promo_discount = 0.0
    if promo_code:
        try:
            promo = await check_promo(session, promo_code)
            if promo:
                promo_discount = float(promo.discount_percent or 0)
        except Exception:
            promo_discount = 0.0
        await state.update_data(promo_discount=promo_discount)

    discount_amount = round(base_price * promo_discount / 100.0, 2)
    final_price = base_price - discount_amount

    promo_text = ""
    if promo_code:
        promo_text = f"\n🎁 Промокод: <b>{promo_code}</b> (-{discount_amount:.0f} ₽)"

    await message.answer("Данные приняты!", reply_markup=ReplyKeyboardRemove())
    await message.answer(
        f"Проверьте запись:\n\n📅 {data['slot_date']}\n👤 {data['full_name']}\n📞 {phone}{promo_text}\n\n"
        f"💰 Стоимость: <b>{final_price:.0f} ₽</b>",
        reply_markup=confirm_kb()
    )

@router.callback_query(F.data == "booking:back_to_phone")
async def back_to_phone(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(BookingSG.enter_phone)
    await call.message.answer("Введите телефон:", reply_markup=phone_reply_kb())
    await call.message.delete()
    await call.answer()

@router.callback_query(BookingSG.confirm, F.data == "booking:confirm")
async def confirm_booking(call: CallbackQuery, state: FSMContext, session: AsyncSession) -> None:
    data = await state.get_data()
    user = await get_or_create_user(session, call.from_user)
    user.full_name, user.phone, user.consent_given = data["full_name"], data["phone"], True
    await session.commit()

    booking, status_code = await book_slot(session, user.id, data["slot_id"])
    await state.clear()
    await call.message.delete()

    if status_code == "already_booked":
        await call.message.answer("Вы уже записаны сюда!", reply_markup=main_menu_kb())
    elif status_code == "no_seats":
        await call.message.answer("Мест нет.", reply_markup=main_menu_kb())
    else:
        await call.message.answer(f"✅ Запись подтверждена!\nЖдём вас!", reply_markup=main_menu_kb())
    await call.answer()

@router.callback_query(F.data == "booking:cancel")
async def cancel_booking(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.message.delete()
    await call.message.answer("Отменено.", reply_markup=main_menu_kb())
    await call.answer()

@router.callback_query(F.data == "mybookings:back")
async def my_bookings_back(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.message.delete()
    await call.message.answer("Вы вернулись в главное меню.", reply_markup=main_menu_kb())
    await call.answer()