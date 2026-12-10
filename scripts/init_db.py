import asyncio
from datetime import date, time, timedelta
from sqlalchemy import select
from bot.database.models import FAQ, Slot
from bot.database.session import async_session

SEED_FAQ = [
    ("цена,стоимость,сколько стоит", "Стоимость занятия — 1500 ₽ за одно посещение."),
    ("адрес,где находитесь,как добраться", "Мы находимся по адресу: г. Санкт-Петербург, Невский пр., д. 1."),
    ("график,часы работы,когда работаете", "Мы работаем ежедневно с 09:00 до 21:00 без выходных."),
    ("отмена,перенести,отменить запись", "Перенести запись можно не позднее чем за 3 часа до начала."),
]

async def seed() -> None:
    async with async_session() as session:
        existing = await session.execute(select(FAQ.id).limit(1))
        if existing.scalar_one_or_none() is None:
            for kw, ans in SEED_FAQ:
                session.add(FAQ(keywords=kw, answer=ans))
            print(f"[seed] добавлено FAQ: {len(SEED_FAQ)}")

        today = date.today()
        slot_times = [time(10, 0), time(12, 0), time(14, 0), time(16, 0), time(18, 0)]
        created = 0
        for offset in range(1, 8):
            d = today + timedelta(days=offset)
            for t in slot_times:
                exists = await session.execute(select(Slot.id).where(Slot.date == d, Slot.time == t))
                if exists.scalar_one_or_none() is None:
                    # ТЕ САМЫЕ ИЗМЕНЕНИЯ: вместо is_booked используем новые поля
                    session.add(Slot(date=d, time=t, max_seats=5, booked_seats=0))
                    created += 1
        print(f"[seed] добавлено слотов: {created}")
        await session.commit()

if __name__ == "__main__":
    asyncio.run(seed())