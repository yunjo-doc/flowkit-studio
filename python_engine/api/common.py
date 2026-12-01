from __future__ import annotations

from fastapi import HTTPException

from storage.database import db


def get_or_404(table: str, row_id: str, label: str = "항목") -> dict:
    row = db().one(f"SELECT * FROM {table} WHERE id = ?", (row_id,))
    if not row:
        raise HTTPException(404, f"{label}을(를) 찾을 수 없습니다: {row_id}")
    return row


def patch_dict(model) -> dict:
    return {k: v for k, v in model.model_dump(exclude_unset=True).items() if v is not None}
