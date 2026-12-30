"""Authenticated property allocation and receipt endpoints."""

import uuid
from urllib.parse import quote
from fastapi import APIRouter, Depends, Form, File, UploadFile, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy import select, update, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.flash import flash
from app.models import Property, Transaction, PropertyTransaction, PropertyReceipt
from app.models.property_transaction import RentalExpenseCategory
from app.services.rental_categories import list_rental_categories
from app.template_utils import Jinja2Templates

router = APIRouter()
MAX_RECEIPT_BYTES = 10 * 1024 * 1024


templates = Jinja2Templates(directory="app/templates")


async def category_page(request, db, error=None, status=200):
    counts = dict(
        (
            await db.execute(
                select(PropertyTransaction.expense_category, func.count()).group_by(
                    PropertyTransaction.expense_category
                )
            )
        ).all()
    )
    return templates.TemplateResponse(
        "properties/rental_categories.html",
        {
            "request": request,
            "categories": await list_rental_categories(db),
            "counts": counts,
            "error": error,
        },
        status_code=status,
    )


@router.get("/rental-categories")
async def rental_categories(request: Request, db: AsyncSession = Depends(get_db)):
    return await category_page(request, db)


@router.post("/rental-categories")
async def add_rental_category(
    request: Request,
    name: str = Form(...),
    is_capital_improvement: bool = Form(False),
    db: AsyncSession = Depends(get_db),
):
    name = " ".join(name.split())
    if not name or len(name) > 100 or len(name.casefold()) > 100:
        return await category_page(
            request, db, "Enter a category name between 1 and 100 characters.", 422
        )
    db.add(
        RentalExpenseCategory(
            name=name,
            normalized_name=name.casefold(),
            is_capital_improvement=is_capital_improvement,
        )
    )
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return await category_page(
            request, db, "A rental category with that name already exists.", 409
        )
    return RedirectResponse("/properties/rental-categories", status_code=303)


@router.post("/rental-categories/delete")
async def remove_rental_category(
    request: Request,
    name: str = Form(...),
    replacement: str = Form("Other"),
    db: AsyncSession = Depends(get_db),
):
    category = await db.get(RentalExpenseCategory, name)
    if not category:
        return await category_page(request, db, "Category not found.", 404)
    if name == "Other":
        return await category_page(
            request, db, "Other is kept as the fallback category.", 422
        )
    if replacement == name or not await db.get(RentalExpenseCategory, replacement):
        return await category_page(
            request, db, "Choose a different existing replacement category.", 422
        )
    # Reassign history and delete together; receipts remain attached to transactions.
    await db.execute(
        update(PropertyTransaction)
        .where(PropertyTransaction.expense_category == name)
        .values(expense_category=replacement)
    )
    await db.delete(category)
    await db.commit()
    return RedirectResponse("/properties/rental-categories", status_code=303)


async def allocation(db, property_id, transaction_id):
    row = await db.get(PropertyTransaction, transaction_id)
    if row is None or row.property_id != property_id:
        raise HTTPException(404, "Property transaction not found")
    return row


@router.post("/{property_id}/transactions/{transaction_id}")
async def assign(
    property_id: uuid.UUID,
    transaction_id: uuid.UUID,
    expense_category: str = Form("Other"),
    db: AsyncSession = Depends(get_db),
):
    if not await db.get(RentalExpenseCategory, expense_category):
        raise HTTPException(422, "Choose a rental expense category")
    prop = await db.get(Property, property_id)
    tx = await db.get(Transaction, transaction_id)
    if not prop or not tx:
        raise HTTPException(404, "Property or transaction not found")
    if tx.is_hidden or tx.is_transfer:
        raise HTTPException(422, "Hidden transactions and transfers cannot be assigned")
    row = await db.get(PropertyTransaction, transaction_id)
    if row and row.property_id != property_id:
        raise HTTPException(409, "Remove the existing property assignment first")
    if row:
        row.expense_category = expense_category
    else:
        db.add(
            PropertyTransaction(
                property_id=property_id,
                transaction_id=transaction_id,
                expense_category=expense_category,
            )
        )
    await db.commit()
    return RedirectResponse(
        f"/properties/{property_id}?year={tx.date.year}&month={tx.date.month}",
        status_code=303,
    )


@router.post("/{property_id}/transactions/{transaction_id}/remove")
async def unassign(
    property_id: uuid.UUID,
    transaction_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
):
    row = await allocation(db, property_id, transaction_id)
    back = await _month_url(db, property_id, transaction_id)
    await db.delete(row)
    await db.commit()
    return RedirectResponse(back, status_code=303)


async def _month_url(db, property_id, transaction_id) -> str:
    """The property page on this transaction's month, so the page (or the
    HTMX-swapped rental section, UI-42) stays where the user was."""
    tx = await db.get(Transaction, transaction_id)
    if tx is None:
        return f"/properties/{property_id}"
    return f"/properties/{property_id}?year={tx.date.year}&month={tx.date.month}"


async def read_pdf(receipt):
    content = await receipt.read(MAX_RECEIPT_BYTES + 1)
    if len(content) > MAX_RECEIPT_BYTES:
        raise HTTPException(413, "PDF receipts must be 10 MB or smaller")
    if not content.startswith(b"%PDF-") or b"%%EOF" not in content[-1024:]:
        raise HTTPException(422, "Upload a valid PDF receipt")
    return content


@router.post("/{property_id}/transactions/{transaction_id}/receipts")
async def upload_receipt(
    property_id: uuid.UUID,
    transaction_id: uuid.UUID,
    receipt: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
):
    await allocation(db, property_id, transaction_id)
    tx = await db.get(Transaction, transaction_id)
    if tx.amount >= 0:
        raise HTTPException(422, "Receipts can only be attached to expenses")
    try:
        content = await read_pdf(receipt)
        filename = (
            (receipt.filename or "receipt.pdf").replace("\\", "/").split("/")[-1][:255]
        )
        db.add(
            PropertyReceipt(
                transaction_id=transaction_id, filename=filename, content=content
            )
        )
        await db.commit()
    finally:
        await receipt.close()
    return RedirectResponse(
        f"/properties/{property_id}?year={tx.date.year}&month={tx.date.month}",
        status_code=303,
    )


@router.get("/{property_id}/receipts/{receipt_id}")
async def download_receipt(
    property_id: uuid.UUID, receipt_id: uuid.UUID, db: AsyncSession = Depends(get_db)
):
    result = await db.execute(
        select(PropertyReceipt.content, PropertyReceipt.filename)
        .join(PropertyTransaction)
        .where(
            PropertyReceipt.id == receipt_id,
            PropertyTransaction.property_id == property_id,
        )
    )
    row = result.one_or_none()
    if row is None:
        raise HTTPException(404, "Receipt not found")
    return Response(
        row.content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": "attachment; filename*=UTF-8''"
            + quote(row.filename, safe=""),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/{property_id}/receipts/{receipt_id}/delete")
async def delete_receipt(
    request: Request, property_id: uuid.UUID, receipt_id: uuid.UUID, db: AsyncSession = Depends(get_db)
):
    receipt = await db.get(PropertyReceipt, receipt_id)
    if not receipt:
        raise HTTPException(404, "Receipt not found")
    await allocation(db, property_id, receipt.transaction_id)
    back = await _month_url(db, property_id, receipt.transaction_id)
    await db.delete(receipt)
    await db.commit()
    flash(request, "Receipt deleted.")
    return RedirectResponse(back, status_code=303)
