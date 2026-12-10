from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from bot.database.models import PromoCode

async def check_promo(session: AsyncSession, code: str) -> PromoCode | None:
    """Ищет активный промокод по названию."""
    result = await session.execute(
        select(PromoCode).where(
            PromoCode.code == code.upper().strip(), 
            PromoCode.is_active == True
        )
    )
    return result.scalar_one_or_none()