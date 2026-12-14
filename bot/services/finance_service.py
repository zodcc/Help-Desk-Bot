from datetime import date, datetime, timedelta
from calendar import monthrange
import math
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from bot.database.models import (
    Setting, Booking, Slot, Expense, ExpenseCategory, ExpenseType,
    FinancialPlan, PaymentStatus, BookingStatus
)


DEFAULT_SETTINGS = {
    "default_price": "1500",
    "tax_regime": "usn_income",          # usn_income | usn_profit | patent
    "tax_rate": "6",
    "tax_patent_amount": "0",
    "has_employees": "0",
    "insurance_employees": "0",
    "insurance_ip": "0",
    "tax_manual_override": "",
    "tax_advance_paid": "0",
}


async def get_setting(session: AsyncSession, key: str) -> str:
    result = await session.execute(select(Setting).where(Setting.key == key))
    obj = result.scalar_one_or_none()
    if obj:
        return obj.value
    return DEFAULT_SETTINGS.get(key, "")


async def set_setting(session: AsyncSession, key: str, value: str) -> None:
    result = await session.execute(select(Setting).where(Setting.key == key))
    obj = result.scalar_one_or_none()
    if obj:
        obj.value = str(value)
    else:
        session.add(Setting(key=key, value=str(value)))
    await session.commit()


async def get_all_settings(session: AsyncSession) -> dict[str, str]:
    result = await session.execute(select(Setting))
    db_settings = {s.key: s.value for s in result.scalars().all()}
    merged = DEFAULT_SETTINGS.copy()
    merged.update(db_settings)
    return merged


async def ensure_default_settings(session: AsyncSession) -> None:
    result = await session.execute(select(Setting))
    existing_keys = {s.key for s in result.scalars().all()}
    changed = False
    for k, v in DEFAULT_SETTINGS.items():
        if k not in existing_keys:
            session.add(Setting(key=k, value=v))
            changed = True
    if changed:
        await session.commit()


def get_period_range(period: str, custom_start: date | None = None, custom_end: date | None = None) -> tuple[date, date]:
    today = date.today()
    if period == "today":
        return today, today
    if period == "week":
        start = today - timedelta(days=today.weekday())
        return start, start + timedelta(days=6)
    if period == "month":
        start = today.replace(day=1)
        last_day = monthrange(today.year, today.month)[1]
        return start, today.replace(day=last_day)
    if period == "prev_month":
        first_this = today.replace(day=1)
        last_prev = first_this - timedelta(days=1)
        start_prev = last_prev.replace(day=1)
        return start_prev, last_prev
    if period == "year":
        return today.replace(month=1, day=1), today.replace(month=12, day=31)
    if period == "custom" and custom_start and custom_end:
        return custom_start, custom_end
    start = today.replace(day=1)
    last_day = monthrange(today.year, today.month)[1]
    return start, today.replace(day=last_day)


async def get_financial_summary(
    session: AsyncSession,
    start_date: date,
    end_date: date
) -> dict:
    settings = await get_all_settings(session)

    bookings_query = (
        select(Booking, Slot)
        .join(Slot, Booking.slot_id == Slot.id)
        .where(Slot.date >= start_date, Slot.date <= end_date)
    )
    bookings_res = await session.execute(bookings_query)
    bookings_rows = bookings_res.all()

    revenue = 0.0
    refunds = 0.0
    paid_classes_count = 0

    for booking, slot in bookings_rows:
        if booking.payment_status == PaymentStatus.UNPAID:
            continue
        if booking.amount_paid <= 0:
            continue
        if booking.payment_status == PaymentStatus.REFUNDED:
            refunds += booking.amount_paid
            continue
        revenue += booking.amount_paid
        paid_classes_count += 1

    gross_revenue = revenue
    net_revenue = max(0.0, gross_revenue - refunds)

    expenses_query = (
        select(Expense, ExpenseCategory)
        .join(ExpenseCategory, Expense.category_id == ExpenseCategory.id)
        .where(Expense.date >= start_date, Expense.date <= end_date)
    )
    expenses_res = await session.execute(expenses_query)
    expenses_rows = expenses_res.all()

    fixed_expenses = 0.0
    variable_expenses = 0.0
    one_time_expenses = 0.0
    total_expenses = 0.0
    unpaid_debt = 0.0

    for expense, category in expenses_rows:
        if not expense.is_paid:
            unpaid_debt += expense.amount

        if category.type == ExpenseType.FIXED:
            fixed_expenses += expense.amount
        elif category.type == ExpenseType.VARIABLE:
            variable_expenses += expense.amount
        else:
            one_time_expenses += expense.amount

        total_expenses += expense.amount

    has_employees = settings.get("has_employees", "0") == "1"
    ins_emp = float(settings.get("insurance_employees", "0") or 0)
    ins_ip = float(settings.get("insurance_ip", "0") or 0)
    insurance_total = ins_emp + ins_ip

    tax_regime = settings.get("tax_regime", "usn_income")
    tax_rate = float(settings.get("tax_rate", "6") or 6)
    patent_amount = float(settings.get("tax_patent_amount", "0") or 0)
    tax_manual = settings.get("tax_manual_override", "").strip()
    tax_advance_paid = float(settings.get("tax_advance_paid", "0") or 0)

    tax_warning = ""
    tax_auto_calculated = True

    if tax_manual != "":
        calculated_tax = float(tax_manual)
    else:
        if tax_regime == "usn_income":
            calculated_tax = net_revenue * (tax_rate / 100.0)
            max_reduction = calculated_tax * (0.5 if has_employees else 1.0)
            reduction = min(insurance_total, max_reduction)
            calculated_tax = max(0.0, calculated_tax - reduction)
        elif tax_regime == "usn_profit":
            tax_base = max(0.0, net_revenue - total_expenses)
            calculated_tax = tax_base * (tax_rate / 100.0)
        elif tax_regime == "patent":
            calculated_tax = patent_amount
            if patent_amount == 0:
                tax_warning = "⚠️ Стоимость патента не указана в настройках."
                tax_auto_calculated = False
        else:
            calculated_tax = 0.0
            tax_warning = "⚠️ Неизвестный налоговый режим."
            tax_auto_calculated = False

    tax_to_pay = max(0.0, calculated_tax - tax_advance_paid)
    net_profit = net_revenue - total_expenses - tax_to_pay - insurance_total
    profitability = (net_profit / net_revenue * 100.0) if net_revenue > 0 else 0.0

    paid_expenses_sum = 0.0
    for expense, _ in expenses_rows:
        if expense.is_paid:
            paid_expenses_sum += expense.amount
    actual_cash_flow = net_revenue - paid_expenses_sum - tax_to_pay - insurance_total

    avg_price = (net_revenue / paid_classes_count) if paid_classes_count > 0 else float(settings.get("default_price", "1500") or 1500)
    avg_variable_per_class = (variable_expenses / paid_classes_count) if paid_classes_count > 0 else 0.0
    marginal_income = avg_price - avg_variable_per_class
    if marginal_income > 0:
        break_even_classes = math.ceil(fixed_expenses / marginal_income)
    else:
        break_even_classes = None

    return {
        "period": {"start": start_date.isoformat(), "end": end_date.isoformat()},
        "revenue": round(net_revenue, 2),
        "gross_revenue": round(gross_revenue, 2),
        "refunds": round(refunds, 2),
        "paid_classes_count": paid_classes_count,
        "fixed_expenses": round(fixed_expenses, 2),
        "variable_expenses": round(variable_expenses, 2),
        "one_time_expenses": round(one_time_expenses, 2),
        "total_expenses": round(total_expenses, 2),
        "unpaid_debt": round(unpaid_debt, 2),
        "tax_regime": tax_regime,
        "tax_rate": tax_rate,
        "calculated_tax": round(calculated_tax, 2),
        "tax_advance_paid": round(tax_advance_paid, 2),
        "tax_to_pay": round(tax_to_pay, 2),
        "insurance_total": round(insurance_total, 2),
        "tax_warning": tax_warning,
        "tax_auto_calculated": tax_auto_calculated,
        "net_profit": round(net_profit, 2),
        "profitability": round(profitability, 2),
        "actual_cash_flow": round(actual_cash_flow, 2),
        "break_even_classes": break_even_classes,
        "marginal_income": round(marginal_income, 2),
    }


async def get_monthly_dynamics(session: AsyncSession, year: int) -> list[dict]:
    result = []
    for month in range(1, 13):
        start = date(year, month, 1)
        last_day = monthrange(year, month)[1]
        end = date(year, month, last_day)
        summary = await get_financial_summary(session, start, end)
        month_key = f"{year}-{month:02d}"
        plan_res = await session.execute(select(FinancialPlan).where(FinancialPlan.month == month_key))
        plan = plan_res.scalar_one_or_none()
        result.append({
            "month": month_key,
            "revenue": summary["revenue"],
            "expenses": summary["total_expenses"],
            "tax": summary["tax_to_pay"],
            "net_profit": summary["net_profit"],
            "paid_classes": summary["paid_classes_count"],
            "planned_revenue": plan.planned_revenue if plan else 0.0,
            "planned_profit": plan.planned_profit if plan else 0.0,
            "planned_classes": plan.planned_classes if plan else 0,
        })
    return result


async def set_financial_plan(
    session: AsyncSession,
    month: str,
    planned_revenue: float,
    planned_profit: float,
    planned_classes: int
) -> None:
    res = await session.execute(select(FinancialPlan).where(FinancialPlan.month == month))
    plan = res.scalar_one_or_none()
    if plan:
        plan.planned_revenue = planned_revenue
        plan.planned_profit = planned_profit
        plan.planned_classes = planned_classes
    else:
        session.add(FinancialPlan(
            month=month,
            planned_revenue=planned_revenue,
            planned_profit=planned_profit,
            planned_classes=planned_classes
        ))
    await session.commit()