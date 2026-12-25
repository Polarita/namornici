"""Cashbox / Finance routes."""
from datetime import datetime, timezone
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy import select

from app.access import require_vessel
from app.database import get_db
from app.models import CashboxExpense
from app.schemas import CashboxExpenseCreate, CashboxExpenseResponse
from app.api.v1.auth import get_current_user

router = APIRouter()


@router.get("/vessel/{vessel_id}", response_model=list[CashboxExpenseResponse])
def list_expenses(
    vessel_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_vessel(db, vessel_id, current_user, owner_only=True)
    return db.execute(
        select(CashboxExpense)
        .where(CashboxExpense.vessel_id == str(vessel_id))
        .order_by(CashboxExpense.date.desc())
    ).scalars().all()


@router.post("", response_model=CashboxExpenseResponse, status_code=201)
def create_expense(
    data: CashboxExpenseCreate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_vessel(db, data.vessel_id, current_user, owner_only=True)
    expense_date = data.date
    if expense_date is not None and expense_date.tzinfo is not None:
        expense_date = expense_date.astimezone(timezone.utc).replace(tzinfo=None)
    if expense_date is None:
        expense_date = datetime.now(timezone.utc).replace(tzinfo=None)

    expense = CashboxExpense(
        vessel_id=str(data.vessel_id),
        payer_name=data.payer_name or "Kapitán",
        category=data.category or "proviant",
        amount=data.amount,
        currency=data.currency or "EUR",
        description=data.description,
        date=expense_date,
    )
    db.add(expense)
    db.flush()
    db.refresh(expense)
    return expense


@router.delete("/{expense_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_expense(
    expense_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    expense = db.execute(
        select(CashboxExpense).where(CashboxExpense.id == str(expense_id))
    ).scalar_one_or_none()
    if not expense:
        raise HTTPException(status_code=404, detail="Expense entry not found")
    require_vessel(db, expense.vessel_id, current_user, owner_only=True)
    db.delete(expense)
    db.flush()
    return
