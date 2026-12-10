from aiogram.fsm.state import State, StatesGroup

class BookingSG(StatesGroup):
    choose_date = State()
    choose_slot = State()
    enter_promo = State()  # <-- Вот оно, то самое недостающее состояние
    enter_name = State()
    enter_phone = State()
    confirm = State()