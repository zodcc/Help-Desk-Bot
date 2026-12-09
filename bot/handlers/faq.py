from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from bot.services.faq_service import find_answer, get_popular_faqs
from bot.keyboards import faq_suggestions_kb, main_menu_kb, faq_answer_kb
from bot.database.models import FAQ

router = Router()

@router.message(F.text == "❓ Задать вопрос")
async def ask_question(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Напишите ваш вопрос одним сообщением — я постараюсь найти ответ.")

@router.message(StateFilter(None), F.text, ~F.text.startswith("/"))
async def answer_faq(message: Message, session: AsyncSession) -> None:
    ignore_buttons = [
        "📅 Записаться на занятие", 
        "📋 Мои записи",
        "👤 Связаться с оператором", 
        "🧹 Удалить мои данные",
        "⬅️ Назад",
        "🏠 В главное меню"
    ]
    if message.text in ignore_buttons:
        return

    answer = await find_answer(session, message.text)
    if answer:
        await message.answer(answer)
    else:
        faqs = await get_popular_faqs(session, limit=4)
        if faqs:
            await message.answer(
                "Я не совсем понял ваш вопрос 🤔\n\n"
                "Возможно, вы искали это (нажмите на кнопку):",
                reply_markup=faq_suggestions_kb(faqs)
            )
        else:
            await message.answer(
                "К сожалению, я не нашел ответа. Нажмите «👤 Связаться с оператором», и я передам вопрос сотруднику."
            )

# Показ ответа на выбранный вопрос
@router.callback_query(F.data.startswith("faq_ans:"))
async def show_faq_answer(call: CallbackQuery, session: AsyncSession):
    faq_id = int(call.data.split(":")[1])
    faq = await session.get(FAQ, faq_id)
    if faq:
        await call.message.edit_text(
            f"<b>Ответ:</b>\n{faq.answer}",
            reply_markup=faq_answer_kb()
        )
    await call.answer()

# Кнопка "Назад" к списку вопросов
@router.callback_query(F.data == "back_to_faqs")
async def back_to_faqs(call: CallbackQuery, session: AsyncSession):
    faqs = await get_popular_faqs(session, limit=4)
    if faqs:
        await call.message.edit_text(
            "Я не совсем понял ваш вопрос 🤔\n\n"
            "Возможно, вы искали это (нажмите на кнопку):",
            reply_markup=faq_suggestions_kb(faqs)
        )
    else:
        await call.message.edit_text("Нажмите «👤 Связаться с оператором» в меню для связи с сотрудником.")
    await call.answer()

# Кнопка "В главное меню"
@router.callback_query(F.data == "faq_home")
async def faq_home(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.delete()
    await call.message.answer("Вы вернулись в главное меню.", reply_markup=main_menu_kb())
    await call.answer()

# Переход к оператору из подсказок
@router.callback_query(F.data == "go_to_operator")
async def go_to_operator_cb(call: CallbackQuery, state: FSMContext) -> None:
    await call.message.delete()
    await call.message.answer(
        "Чтобы связаться с живым оператором, нажмите кнопку «👤 Связаться с оператором» в главном меню ниже.",
        reply_markup=main_menu_kb()
    )
    await call.answer()