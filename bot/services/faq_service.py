from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from bot.database.models import FAQ

async def find_answer(session: AsyncSession, text: str) -> str | None:
    text_lower = text.lower()
    result = await session.execute(select(FAQ))
    for item in result.scalars():
        for kw in (k.strip().lower() for k in item.keywords.split(",") if k.strip()):
            if kw in text_lower:
                return item.answer
    return None

async def get_popular_faqs(session: AsyncSession, limit: int = 4) -> list[FAQ]:
    """Возвращает последние добавленные вопросы для подсказки."""
    result = await session.execute(select(FAQ).order_by(FAQ.id.desc()).limit(limit))
    return list(result.scalars().all())