from pathlib import Path
from typing import Annotated
from datetime import datetime
from fastapi import FastAPI, status, Request, Form, Depends
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from bot.config import settings
from bot.database.session import async_session
# ИМПОРТИРУЕМ ВСЕ МОДЕЛИ
from bot.database.models import (
    User, Booking, Slot, BookingStatus, PaymentStatus, FAQ, PromoCode, CannedResponse
)
from bot.services import finance_service as fin
from web.auth import create_access_token

app = FastAPI(title="HelpDeskBot Admin Panel")

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

async def get_db():
    async with async_session() as session:
        yield session

@app.get("/health")
async def health():
    return {"status": "ok"}

@app.get("/", response_class=HTMLResponse)
async def login_page(request: Request):
    return templates.TemplateResponse(request=request, name="login.html", context={})

@app.post("/login")
async def login(
    request: Request,
    username: Annotated[str, Form()],
    password: Annotated[str, Form()]
):
    if username != "admin" or password != settings.ADMIN_PASSWORD:
        return templates.TemplateResponse(
            request=request, name="login.html", context={"error": "Неверный логин или пароль"}
        )

    token = create_access_token(data={"sub": username})
    redirect_response = RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)
    redirect_response.set_cookie(key="access_token", value=token, httponly=True, max_age=86400)
    return redirect_response

@app.get("/logout")
async def logout():
    response = RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
    response.delete_cookie("access_token")
    return response

# ==========================================
# ДАШБОРД С АНАЛИТИКОЙ
# ==========================================
@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request, db: AsyncSession = Depends(get_db)):
    token = request.cookies.get("access_token")
    if not token:
        return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

    await fin.ensure_default_settings(db)

    users_count = await db.scalar(select(func.count()).select_from(User))
    bookings_count = await db.scalar(
        select(func.count()).select_from(Booking).where(Booking.status == BookingStatus.CONFIRMED)
    )

    # Фактическая выручка за всё время: оплаченные и частично оплаченные (без возвратов)
    total_revenue = await db.scalar(
        select(func.coalesce(func.sum(Booking.amount_paid), 0.0)).where(
            Booking.payment_status.in_([PaymentStatus.PAID, PaymentStatus.PARTIAL])
        )
    )

    year_now = datetime.now().year
    dynamics = await fin.get_monthly_dynamics(db, year_now)
    months_ru = {
        "01": "Январь", "02": "Февраль", "03": "Март", "04": "Апрель",
        "05": "Май", "06": "Июнь", "07": "Июль", "08": "Август",
        "09": "Сентябрь", "10": "Октябрь", "11": "Ноябрь", "12": "Декабрь",
    }
    monthly_stats = []
    for m in dynamics:
        month_num = m["month"][5:7]
        monthly_stats.append({
            "month": m["month"],
            "month_name": months_ru.get(month_num, m["month"]),
            "count": m["paid_classes"],
            "revenue": m["revenue"],
            "profit": m["net_profit"],
        })

    top_clients_query = (
        select(User.full_name, User.phone, func.count(Booking.id).label("bookings_count"))
        .join(Booking, User.id == Booking.user_id)
        .where(Booking.status == BookingStatus.CONFIRMED)
        .group_by(User.id)
        .order_by(func.count(Booking.id).desc())
        .limit(5)
    )
    clients_result = await db.execute(top_clients_query)

    return templates.TemplateResponse(request=request, name="dashboard.html", context={
        "users_count": users_count or 0,
        "bookings_count": bookings_count or 0,
        "total_revenue": round(float(total_revenue or 0), 2),
        "monthly_stats": monthly_stats,
        "top_clients": clients_result.all(),
    })

# ==========================================
# ПОЛЬЗОВАТЕЛИ
# ==========================================
@app.get("/users", response_class=HTMLResponse)
async def users_page(request: Request, db: AsyncSession = Depends(get_db)):
    token = request.cookies.get("access_token")
    if not token: return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
    result = await db.execute(select(User).order_by(User.id.desc()))
    return templates.TemplateResponse(request=request, name="users.html", context={"users": result.scalars().all()})

@app.post("/users/anonymize/{user_id}")
async def anonymize_user(user_id: int, db: AsyncSession = Depends(get_db)):
    user = await db.get(User, user_id)
    if user:
        user.full_name, user.phone, user.username, user.consent_given = "Анонимный пользователь", None, None, False
        await db.commit()
    return RedirectResponse(url="/users", status_code=status.HTTP_303_SEE_OTHER)

# ==========================================
# ЗАПИСИ
# ==========================================
@app.get("/bookings", response_class=HTMLResponse)
async def bookings_page(request: Request, db: AsyncSession = Depends(get_db)):
    token = request.cookies.get("access_token")
    if not token: return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
    result = await db.execute(select(Booking).options(joinedload(Booking.user), joinedload(Booking.slot)).order_by(Booking.id.desc()))
    return templates.TemplateResponse(request=request, name="bookings.html", context={"bookings": result.scalars().all()})

@app.post("/bookings/cancel/{booking_id}")
async def cancel_booking(booking_id: int, db: AsyncSession = Depends(get_db)):
    booking = await db.get(Booking, booking_id)
    if booking and booking.status == BookingStatus.CONFIRMED:
        booking.status = BookingStatus.CANCELLED
        slot = await db.get(Slot, booking.slot_id)
        if slot and slot.booked_seats > 0: slot.booked_seats -= 1
        await db.commit()
    return RedirectResponse(url="/bookings", status_code=status.HTTP_303_SEE_OTHER)

# ==========================================
# FAQ
# ==========================================
@app.get("/faq", response_class=HTMLResponse)
async def faq_page(request: Request, db: AsyncSession = Depends(get_db)):
    token = request.cookies.get("access_token")
    if not token: return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
    result = await db.execute(select(FAQ).order_by(FAQ.id.desc()))
    return templates.TemplateResponse(request=request, name="faq.html", context={"faqs": result.scalars().all()})

@app.post("/faq/add")
async def add_faq(keywords: Annotated[str, Form()], answer: Annotated[str, Form()], db: AsyncSession = Depends(get_db)):
    db.add(FAQ(keywords=keywords, answer=answer))
    await db.commit()
    return RedirectResponse(url="/faq", status_code=status.HTTP_303_SEE_OTHER)

@app.get("/faq/edit/{faq_id}", response_class=HTMLResponse)
async def edit_faq_page(faq_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    token = request.cookies.get("access_token")
    if not token: return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
    faq = await db.get(FAQ, faq_id)
    return templates.TemplateResponse(request=request, name="faq_edit.html", context={"faq": faq})

@app.post("/faq/edit/{faq_id}")
async def edit_faq(faq_id: int, keywords: Annotated[str, Form()], answer: Annotated[str, Form()], db: AsyncSession = Depends(get_db)):
    faq = await db.get(FAQ, faq_id)
    if faq:
        faq.keywords, faq.answer = keywords, answer
        await db.commit()
    return RedirectResponse(url="/faq", status_code=status.HTTP_303_SEE_OTHER)

@app.post("/faq/delete/{faq_id}")
async def delete_faq(faq_id: int, db: AsyncSession = Depends(get_db)):
    faq = await db.get(FAQ, faq_id)
    if faq:
        await db.delete(faq)
        await db.commit()
    return RedirectResponse(url="/faq", status_code=status.HTTP_303_SEE_OTHER)

# ==========================================
# СЛОТЫ (Групповые занятия)
# ==========================================
@app.get("/slots", response_class=HTMLResponse)
async def slots_page(request: Request, db: AsyncSession = Depends(get_db)):
    token = request.cookies.get("access_token")
    if not token: return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
    result = await db.execute(select(Slot).order_by(Slot.date, Slot.time))
    return templates.TemplateResponse(request=request, name="slots.html", context={"slots": result.scalars().all()})

@app.post("/slots/add")
async def add_slots(date_str: Annotated[str, Form(alias="date")], times: Annotated[str, Form()], max_seats: Annotated[int, Form()] = 5, db: AsyncSession = Depends(get_db)):
    d = datetime.strptime(date_str, "%Y-%m-%d").date()
    for ts in [t.strip() for t in times.split(",") if t.strip()]:
        try:
            t = datetime.strptime(ts, "%H:%M").time()
            exists = await db.execute(select(Slot).where(Slot.date == d, Slot.time == t))
            if not exists.scalar_one_or_none(): db.add(Slot(date=d, time=t, max_seats=max_seats, booked_seats=0))
        except ValueError: pass
    await db.commit()
    return RedirectResponse(url="/slots", status_code=status.HTTP_303_SEE_OTHER)

@app.post("/slots/delete/{slot_id}")
async def delete_slot(slot_id: int, db: AsyncSession = Depends(get_db)):
    slot = await db.get(Slot, slot_id)
    if slot and slot.booked_seats == 0:
        await db.delete(slot)
        await db.commit()
    return RedirectResponse(url="/slots", status_code=status.HTTP_303_SEE_OTHER)

# ==========================================
# ПРОМОКОДЫ
# ==========================================
@app.get("/promos", response_class=HTMLResponse)
async def promos_page(request: Request, db: AsyncSession = Depends(get_db)):
    token = request.cookies.get("access_token")
    if not token: return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
    result = await db.execute(select(PromoCode).order_by(PromoCode.id.desc()))
    return templates.TemplateResponse(request=request, name="promos.html", context={"promos": result.scalars().all()})

@app.post("/promos/add")
async def add_promo(code: Annotated[str, Form()], discount: Annotated[int, Form()], db: AsyncSession = Depends(get_db)):
    db.add(PromoCode(code=code.upper(), discount_percent=discount, is_active=True))
    await db.commit()
    return RedirectResponse(url="/promos", status_code=status.HTTP_303_SEE_OTHER)

@app.post("/promos/delete/{promo_id}")
async def delete_promo(promo_id: int, db: AsyncSession = Depends(get_db)):
    promo = await db.get(PromoCode, promo_id)
    if promo:
        await db.delete(promo)
        await db.commit()
    return RedirectResponse(url="/promos", status_code=status.HTTP_303_SEE_OTHER)

# ==========================================
# БЫСТРЫЕ ОТВЕТЫ (Операторы)
# ==========================================
@app.get("/canned", response_class=HTMLResponse)
async def canned_page(request: Request, db: AsyncSession = Depends(get_db)):
    token = request.cookies.get("access_token")
    if not token: return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
    result = await db.execute(select(CannedResponse).order_by(CannedResponse.id))
    return templates.TemplateResponse(request=request, name="canned.html", context={"items": result.scalars().all()})

@app.post("/canned/add")
async def add_canned(text: Annotated[str, Form()], db: AsyncSession = Depends(get_db)):
    db.add(CannedResponse(text=text))
    await db.commit()
    return RedirectResponse(url="/canned", status_code=status.HTTP_303_SEE_OTHER)

@app.post("/canned/delete/{item_id}")
async def delete_canned(item_id: int, db: AsyncSession = Depends(get_db)):
    item = await db.get(CannedResponse, item_id)
    if item:
        await db.delete(item)
        await db.commit()
    return RedirectResponse(url="/canned", status_code=status.HTTP_303_SEE_OTHER)


from web.finance_routes import router as finance_router
app.include_router(finance_router)


@app.post("/promos/toggle/{promo_id}")
async def toggle_promo(promo_id: int, db: AsyncSession = Depends(get_db)):
    promo = await db.get(PromoCode, promo_id)
    if promo:
        promo.is_active = not promo.is_active
        await db.commit()
    return RedirectResponse(url="/promos", status_code=status.HTTP_303_SEE_OTHER)


@app.post("/promos/toggle/{promo_id}")
async def toggle_promo(promo_id: int, db: AsyncSession = Depends(get_db)):
    promo = await db.get(PromoCode, promo_id)
    if promo:
        promo.is_active = not promo.is_active
        await db.commit()
    return RedirectResponse(url="/promos", status_code=status.HTTP_303_SEE_OTHER)


@app.get("/canned/edit/{item_id}", response_class=HTMLResponse)
async def canned_edit_page(item_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    token = request.cookies.get("access_token")
    if not token:
        return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
    item = await db.get(CannedResponse, item_id)
    if not item:
        return RedirectResponse(url="/canned", status_code=status.HTTP_303_SEE_OTHER)
    return templates.TemplateResponse(request=request, name="canned_edit.html", context={"item": item})

@app.post("/canned/edit/{item_id}")
async def canned_edit_save(item_id: int, text: Annotated[str, Form()], db: AsyncSession = Depends(get_db)):
    item = await db.get(CannedResponse, item_id)
    if item:
        item.text = text
        await db.commit()
    return RedirectResponse(url="/canned", status_code=status.HTTP_303_SEE_OTHER)