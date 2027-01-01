"""Reminders REST API: list/create/edit/complete/snooze/cancel/delete."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.reminders.service import ReminderService

router = APIRouter(prefix="/api", tags=["reminders"])


class CreateReminderRequest(BaseModel):
    title: str = ""
    due_date: str = ""
    due_time: str = ""
    location: str = ""
    notes: str = ""
    importance: str = "normal"


class UpdateReminderRequest(BaseModel):
    title: str | None = None
    due_date: str | None = None
    due_time: str | None = None
    location: str | None = None
    notes: str | None = None
    importance: str | None = None
    status: str | None = None


class SnoozeReminderRequest(BaseModel):
    until: str = ""
    snooze_until: str = ""


def _service(request: Request) -> ReminderService:
    rt = request.app.state.runtime
    return ReminderService(rt.repo, rt.config)


def _group_reminders(items: list[dict[str, Any]], today: str) -> dict[str, list[dict[str, Any]]]:
    groups: dict[str, list[dict[str, Any]]] = {
        "today": [],
        "upcoming": [],
        "overdue": [],
        "completed": [],
        "cancelled": [],
    }
    for item in items:
        status = str(item.get("status") or "")
        if status == "completed":
            groups["completed"].append(item)
            continue
        if status == "cancelled":
            groups["cancelled"].append(item)
            continue
        due_date = str(item.get("due_date") or "")
        if due_date < today:
            groups["overdue"].append(item)
        elif due_date == today:
            groups["today"].append(item)
        else:
            groups["upcoming"].append(item)
    return groups


def _raise_for_result(result: dict[str, Any]) -> None:
    if result.get("ok"):
        return
    message = str(result.get("message") or "提醒操作失败")
    if result.get("error") == "not_found":
        raise HTTPException(status_code=404, detail=message)
    raise HTTPException(status_code=400, detail=message)


@router.get("/reminders")
async def list_reminders(
    request: Request,
    status: str | None = None,
    date: str | None = None,
) -> dict[str, Any]:
    service = _service(request)
    status_filter = (status or "").strip() or None
    date_filter = (date or "").strip() or None
    items = await service.list_reminders(status=status_filter, date_filter=date_filter)
    today = service.now().strftime("%Y-%m-%d")
    return {
        "reminders": items,
        "count": len(items),
        "today": today,
        "groups": _group_reminders(items, today),
    }


@router.post("/reminders")
async def create_reminder(
    request: Request,
    body: CreateReminderRequest | None = None,
) -> dict[str, Any]:
    service = _service(request)
    req = body or CreateReminderRequest()
    result = await service.create_reminder(
        title=req.title,
        due_date=req.due_date,
        due_time=req.due_time,
        location=req.location,
        notes=req.notes,
        importance=req.importance,
        source="web",
        activate=True,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=str(result.get("message") or "提醒信息不完整"))
    detail = await service.get_reminder_detail(result["reminder_id"])
    return {"ok": True, "reminder": detail}


@router.patch("/reminders/{reminder_id}")
async def update_reminder(
    reminder_id: int,
    body: UpdateReminderRequest,
    request: Request,
) -> dict[str, Any]:
    service = _service(request)
    fields = body.model_dump(exclude_unset=True)
    result = await service.update_reminder(reminder_id, **fields)
    _raise_for_result(result)
    detail = await service.get_reminder_detail(reminder_id)
    return {"ok": True, "reminder": detail}


@router.delete("/reminders/{reminder_id}")
async def delete_reminder(reminder_id: int, request: Request) -> dict[str, Any]:
    service = _service(request)
    result = await service.delete_reminder(reminder_id)
    _raise_for_result(result)
    return {"deleted": True, "id": reminder_id}


@router.post("/reminders/{reminder_id}/complete")
async def complete_reminder(reminder_id: int, request: Request) -> dict[str, Any]:
    service = _service(request)
    result = await service.complete_reminder(reminder_id)
    _raise_for_result(result)
    detail = await service.get_reminder_detail(reminder_id)
    return {"ok": True, "reminder": detail}


@router.post("/reminders/{reminder_id}/snooze")
async def snooze_reminder(
    reminder_id: int,
    request: Request,
    body: SnoozeReminderRequest | None = None,
) -> dict[str, Any]:
    service = _service(request)
    req = body or SnoozeReminderRequest()
    until = req.until or req.snooze_until
    if not until:
        raise HTTPException(status_code=400, detail="请提供推迟到的时间，例如 2027-01-15 09:00")
    result = await service.snooze_reminder(reminder_id, until)
    _raise_for_result(result)
    detail = await service.get_reminder_detail(reminder_id)
    return {"ok": True, "reminder": detail}
