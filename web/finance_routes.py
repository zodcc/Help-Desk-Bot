import json
import shutil
import uuid
from pathlib import Path
from datetime import datetime, timedelta, date as _date
from typing import Annotated

from fastapi import APIRouter, Request, Form, Depends, File, UploadFile, HTTPException, status
from fastapi.responses import HTMLResponse, RedirectResponse, FileResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from bot.database.session import async_session
from bot.database.models import (
    Booking, Expense, ExpenseCategory, ExpenseType,
    FinancialPlan, PaymentStatus
)
from bot.services import finance_service as fin

router = APIRouter()

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


async def get_db():
    async with async_session() as session:
        yield session


async def _save_receipt(upload: UploadFile | None) -> str | None:
    if not upload or not upload.filename:
        return None
    receipts_dir = Path("data/receipts")
    receipts_dir.mkdir(parents=True, exist_ok=True)
    suffix = Path(upload.filename).suffix.lower()
    if suffix not in (".jpg", ".jpeg", ".png", ".webp", ".pdf"):
        suffix = ".bin"
    fname = f"{uuid.uuid4().hex}{suffix}"
    dest = receipts_dir / fname
    with dest.open("wb") as buffer:
        shutil.copyfileobj(upload.file, buffer)
    await upload.close()
    return str(dest)


async def _auto_clone_recurring_expenses(db: AsyncSession):
    today = _date.today()
    first_this = today.replace(day=1)
    last_prev = first_this - timedelta(days=1)
    prev_month_prefix = last_prev.strftime("%Y-%m")

    res = await db.execute(
        select(Expense).where(Expense.is_recurring.is_(True), Expense.is_paid.is_(True))
    )
    recurring = res.scalars().all()
    changed = False
    for exp in recurring:
        if exp.date.strftime("%Y-%m") == prev_month_prefix:
            exists = await db.execute(
                select(Expense).where(
                    Expense.name == exp.name,
                    Expense.category_id == exp.category_id,
                    Expense.date >= first_this
                )
            )
            if not exists.scalar_one_or_none():
                db.add(Expense(
                    category_id=exp.category_id,
                    name=exp.name,
                    amount=exp.amount,
                    date=first_this,
                    is_paid=False,
                    is_recurring=True,
                    comment="Автосоздано (повторяющийся расход)",
                ))
                changed = True
    if changed:
        await db.commit()


@router.get("/finance", response_class=HTMLResponse)
async def finance_page(
    request: Request,
    period: str = "month",
    start: str | None = None,
    end: str | None = None,
    edit_id: int | None = None,
    db: AsyncSession = Depends(get_db),
):
    if not request.cookies.get("access_token"):
        return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

    await fin.ensure_default_settings(db)
    await _auto_clone_recurring_expenses(db)

    s_date, e_date = fin.get_period_range(period)
    if period == "custom" and start and end:
        try:
            s_date = datetime.strptime(start, "%Y-%m-%d").date()
            e_date = datetime.strptime(end, "%Y-%m-%d").date()
        except ValueError:
            pass

    summary = await fin.get_financial_summary(db, s_date, e_date)
    settings_dict = await fin.get_all_settings(db)

    exp_res = await db.execute(
        select(Expense)
        .options(joinedload(Expense.category))
        .where(Expense.date >= s_date, Expense.date <= e_date)
        .order_by(Expense.date.desc(), Expense.id.desc())
    )
    expenses_list = exp_res.scalars().all()

    cats_res = await db.execute(select(ExpenseCategory).order_by(ExpenseCategory.id))
    categories = cats_res.scalars().all()

    unpaid_res = await db.execute(
        select(Booking)
        .options(joinedload(Booking.user), joinedload(Booking.slot))
        .where(Booking.payment_status == PaymentStatus.UNPAID)
        .order_by(Booking.id.desc())
        .limit(30)
    )
    unpaid_bookings = unpaid_res.scalars().all()

    plan_month = _date.today().strftime("%Y-%m")
    plan_res = await db.execute(select(FinancialPlan).where(FinancialPlan.month == plan_month))
    plan = plan_res.scalar_one_or_none()

    chart_year = _date.today().year
    monthly = await fin.get_monthly_dynamics(db, chart_year)
    monthly_json = json.dumps({
        "labels": [m["month"][-2:] + "." + m["month"][:4] for m in monthly],
        "revenue": [round(m["revenue"], 2) for m in monthly],
        "expenses": [round(m["expenses"], 2) for m in monthly],
        "profit": [round(m["net_profit"], 2) for m in monthly],
        "planned_revenue": [round(m["planned_revenue"], 2) for m in monthly],
        "paid_classes": [m["paid_classes"] for m in monthly],
    }, ensure_ascii=False)

    daily_revenue = await fin.get_daily_revenue(db, s_date, e_date)
    daily_json = json.dumps({
        "labels": [d["date"][5:] for d in daily_revenue],
        "revenue": [d["revenue"] for d in daily_revenue],
    }, ensure_ascii=False)

    month_comparison = await fin.get_month_comparison(db)

    cat_totals = {}
    for e in expenses_list:
        cat_totals[e.category.name] = cat_totals.get(e.category.name, 0.0) + e.amount
    category_json = json.dumps({
        "labels": list(cat_totals.keys()),
        "values": [round(v, 2) for v in cat_totals.values()]
    }, ensure_ascii=False)

    edit_expense = await db.get(Expense, edit_id) if edit_id else None

    return templates.TemplateResponse(
        request=request,
        name="finance.html",
        context={
            "period": period,
            "summary": summary,
            "expenses": expenses_list,
            "categories": categories,
            "unpaid_bookings": unpaid_bookings,
            "settings": settings_dict,
            "plan": plan,
            "plan_month": plan_month,
            "today": _date.today().isoformat(),
            "default_price": float(settings_dict.get("default_price", "1500") or 1500),
            "monthly_json": monthly_json,
            "daily_json": daily_json,
            "month_comparison": month_comparison,
            "category_json": category_json,
            "chart_year": chart_year,
            "edit_expense": edit_expense,
        }
    )


@router.post("/finance/expenses/add")
async def finance_add_expense(
    name: Annotated[str, Form()],
    category_id: Annotated[int, Form()],
    amount: Annotated[float, Form()],
    date: Annotated[str, Form()],
    is_paid: Annotated[str, Form()],
    is_recurring: Annotated[str, Form()],
    comment: Annotated[str | None, Form()] = None,
    receipt: UploadFile | None = File(None),
    db: AsyncSession = Depends(get_db),
):
    d = datetime.strptime(date, "%Y-%m-%d").date()
    receipt_path = await _save_receipt(receipt)
    db.add(Expense(
        category_id=category_id,
        name=name,
        amount=amount,
        date=d,
        is_paid=(is_paid == "1"),
        is_recurring=(is_recurring == "1"),
        comment=comment or None,
        receipt_path=receipt_path,
    ))
    await db.commit()
    return RedirectResponse(url="/finance?period=month", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/finance/expenses/edit/{expense_id}")
async def finance_edit_expense(
    expense_id: int,
    name: Annotated[str, Form()],
    category_id: Annotated[int, Form()],
    amount: Annotated[float, Form()],
    date: Annotated[str, Form()],
    is_paid: Annotated[str, Form()],
    is_recurring: Annotated[str, Form()],
    comment: Annotated[str | None, Form()] = None,
    receipt: UploadFile | None = File(None),
    db: AsyncSession = Depends(get_db),
):
    exp = await db.get(Expense, expense_id)
    if exp:
        exp.name = name
        exp.category_id = category_id
        exp.amount = amount
        exp.date = datetime.strptime(date, "%Y-%m-%d").date()
        exp.is_paid = (is_paid == "1")
        exp.is_recurring = (is_recurring == "1")
        exp.comment = comment or None
        new_receipt = await _save_receipt(receipt)
        if new_receipt:
            exp.receipt_path = new_receipt
        await db.commit()
    return RedirectResponse(url="/finance?period=month", status_code=status.HTTP_303_SEE_OTHER)


@router.get("/finance/receipt/{expense_id}")
async def finance_get_receipt(expense_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    if not request.cookies.get("access_token"):
        raise HTTPException(status_code=401, detail="Unauthorized")
    exp = await db.get(Expense, expense_id)
    if not exp or not exp.receipt_path:
        raise HTTPException(status_code=404, detail="Receipt not found")
    file_path = Path(exp.receipt_path)
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="File missing")
    return FileResponse(path=file_path, filename=file_path.name)


@router.post("/finance/expenses/toggle_paid/{expense_id}")
async def finance_toggle_expense(expense_id: int, db: AsyncSession = Depends(get_db)):
    exp = await db.get(Expense, expense_id)
    if exp:
        exp.is_paid = not exp.is_paid
        await db.commit()
    return RedirectResponse(url="/finance?period=month", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/finance/expenses/delete/{expense_id}")
async def finance_delete_expense(expense_id: int, db: AsyncSession = Depends(get_db)):
    exp = await db.get(Expense, expense_id)
    if exp:
        await db.delete(exp)
        await db.commit()
    return RedirectResponse(url="/finance?period=month", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/finance/categories/add")
async def finance_add_category(
    name: Annotated[str, Form()],
    type: Annotated[str, Form()],
    db: AsyncSession = Depends(get_db),
):
    try:
        etype = ExpenseType[type]
    except KeyError:
        etype = ExpenseType.FIXED
    exists = await db.execute(select(ExpenseCategory).where(ExpenseCategory.name == name))
    if not exists.scalar_one_or_none():
        db.add(ExpenseCategory(name=name, type=etype))
        await db.commit()
    return RedirectResponse(url="/finance?period=month", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/finance/settings/save")
async def finance_save_settings(request: Request, db: AsyncSession = Depends(get_db)):
    form = await request.form()
    keys = [
        "default_price", "tax_regime", "tax_rate", "tax_patent_amount",
        "has_employees", "insurance_employees", "insurance_ip",
        "tax_manual_override", "tax_advance_paid",
        "entity_type", "region", "vat_enabled", "vat_rate",
        "patent_period_start", "patent_period_end",
    ]
    for k in keys:
        if k in form:
            await fin.set_setting(db, k, str(form[k]))
    return RedirectResponse(url="/finance?period=month", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/finance/plan/save")
async def finance_save_plan(
    month: Annotated[str, Form()],
    planned_revenue: Annotated[float, Form()],
    planned_profit: Annotated[float, Form()],
    planned_classes: Annotated[int, Form()],
    db: AsyncSession = Depends(get_db),
):
    await fin.set_financial_plan(db, month, planned_revenue, planned_profit, planned_classes)
    return RedirectResponse(url="/finance?period=month", status_code=status.HTTP_303_SEE_OTHER)


@router.post("/finance/booking_pay/{booking_id}")
async def finance_mark_booking_paid(
    booking_id: int,
    amount: Annotated[float, Form()],
    db: AsyncSession = Depends(get_db),
):
    booking = await db.get(Booking, booking_id)
    if booking:
        booking.amount_paid = amount
        booking.payment_status = PaymentStatus.PAID
        await db.commit()
    return RedirectResponse(url="/finance?period=month", status_code=status.HTTP_303_SEE_OTHER)