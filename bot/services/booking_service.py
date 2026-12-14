from datetime import date as date_type, timedelta
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload
from bot.database.models import Booking, BookingStatus, PaymentStatus, Slot


async def get_available_dates(session: AsyncSession, days: int = 7) -> list[date_type]:
    today = date_type.today()
    result = await session.execute(
        select(Slot.date)
        .where(
            Slot.date > today,
            Slot.date <= today + timedelta(days=days),
            Slot.booked_seats < Slot.max_seats
        )
        .distinct()
        .order_by(Slot.date)
    )
    return [row[0] for row in result.all()]


async def get_free_slots_for_date(session: AsyncSession, d: date_type) -> list[Slot]:
    result = await session.execute(
        select(Slot)
        .where(
            Slot.date == d,
            Slot.booked_seats < Slot.max_seats
        )
        .order_by(Slot.time)
    )
    return list(result.scalars())


async def book_slot(
    session: AsyncSession,
    user_id: int,
    slot_id: int,
    promo_code: str | None = None,
    discount_amount: float = 0.0
):
    # Проверка дубля: пользователь уже записан на этот слот
    existing = await session.execute(
        select(Booking).where(
            Booking.user_id == user_id,
            Booking.slot_id == slot_id,
            Booking.status == BookingStatus.CONFIRMED
        )
    )
    if existing.scalar_one_or_none():
        return None, "already_booked"

    # Атомарно занимаем место
    result = await session.execute(
        update(Slot)
        .where(Slot.id == slot_id, Slot.booked_seats < Slot.max_seats)
        .values(booked_seats=Slot.booked_seats + 1)
    )
    if result.rowcount == 0:
        return None, "no_seats"

    booking = Booking(
        user_id=user_id,
        slot_id=slot_id,
        status=BookingStatus.CONFIRMED,
        amount_paid=0.0,
        payment_status=PaymentStatus.UNPAID,
        promo_code=promo_code,
        discount_amount=discount_amount,
    )
    session.add(booking)
    await session.commit()
    await session.refresh(booking)
    return booking, "ok"


async def get_user_bookings(session: AsyncSession, user_id: int) -> list[Booking]:
    result = await session.execute(
        select(Booking)
        .options(joinedload(Booking.slot))
        .where(Booking.user_id == user_id, Booking.status == BookingStatus.CONFIRMED)
        .order_by(Booking.slot_id)
    )
    return list(result.scalars().all())


async def cancel_client_booking(session: AsyncSession, booking_id: int, user_id: int) -> bool:
    booking = await session.get(Booking, booking_id)
    if booking and booking.user_id == user_id and booking.status == BookingStatus.CONFIRMED:
        booking.status = BookingStatus.CANCELLED
        slot = await session.get(Slot, booking.slot_id)
        if slot and slot.booked_seats > 0:
            slot.booked_seats -= 1
        await session.commit()
        return True
    return False