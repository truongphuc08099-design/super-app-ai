import sqlite3
from datetime import date
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field


class TransactionCreate(BaseModel):
    tx_type: Literal["income", "expense"]
    amount: float = Field(..., gt=0)
    category: str = Field(..., min_length=1, max_length=60)
    note: str = Field(default="", max_length=200)
    tx_date: Optional[str] = None


def create_router(db_path: Path) -> APIRouter:
    router = APIRouter()

    def _connect() -> sqlite3.Connection:
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        return conn

    @router.get("/health")
    def health():
        return {"status": "ok", "slug": "thu-chi", "db": str(db_path.name)}

    @router.get("/summary")
    def get_summary():
        with _connect() as conn:
            row = conn.execute(
                """
                SELECT
                    COALESCE(SUM(CASE WHEN tx_type = 'income' THEN amount ELSE 0 END), 0) AS total_income,
                    COALESCE(SUM(CASE WHEN tx_type = 'expense' THEN amount ELSE 0 END), 0) AS total_expense,
                    COUNT(*) AS count
                FROM transactions
                """
            ).fetchone()
        income = float(row["total_income"])
        expense = float(row["total_expense"])
        return {
            "total_income": income,
            "total_expense": expense,
            "balance": income - expense,
            "count": int(row["count"]),
        }

    @router.get("/transactions")
    def list_transactions(tx_type: Optional[str] = Query(default=None)):
        with _connect() as conn:
            if tx_type in ("income", "expense"):
                rows = conn.execute(
                    "SELECT * FROM transactions WHERE tx_type = ? ORDER BY tx_date DESC, id DESC LIMIT 200",
                    (tx_type,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM transactions ORDER BY tx_date DESC, id DESC LIMIT 200"
                ).fetchall()
        return {"items": [dict(r) for r in rows]}

    @router.post("/transactions")
    def create_transaction(payload: TransactionCreate):
        tx_date = (payload.tx_date or "").strip() or date.today().isoformat()
        with _connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO transactions (tx_type, amount, category, note, tx_date)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    payload.tx_type,
                    payload.amount,
                    payload.category.strip(),
                    payload.note.strip(),
                    tx_date,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM transactions WHERE id = ?", (cur.lastrowid,)).fetchone()
        return dict(row)

    @router.delete("/transactions/{tx_id}")
    def delete_transaction(tx_id: int):
        with _connect() as conn:
            cur = conn.execute("DELETE FROM transactions WHERE id = ?", (tx_id,))
            conn.commit()
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Không tìm thấy giao dịch.")
        return {"ok": True, "deleted_id": tx_id}

    return router
