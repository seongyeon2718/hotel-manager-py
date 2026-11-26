import html
import os
from datetime import datetime
from pathlib import Path

import pymysql
from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.sessions import SessionMiddleware

from app.auth import change_password, login
from app.board import (
    add_payment,
    assign,
    board_view,
    cancel_payment,
    cancel_reservation,
    card,
    report,
    room_action,
    save_memo,
    set_booking_auto,
    settle,
    shell_counts,
)
from app.db import AppError, connect

BASE = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE / "templates"))
templates.env.filters["won"] = lambda value: "" if value is None else f"{int(value):,}"

app = FastAPI(title="hotel-manager-py")
app.mount("/css", StaticFiles(directory=str(BASE / "static" / "css")), name="css")
app.mount("/js", StaticFiles(directory=str(BASE / "static" / "js")), name="js")

SOON = {
    "/reservations": ("reservation", "예약관리"),
    "/cleaning": ("cleaning", "청소"),
    "/price": ("price", "가격관리"),
    "/sales": ("sales", "매출통계"),
    "/messages": ("message", "문자·알림"),
    "/logs": ("log", "변경기록"),
    "/settings": ("settings", "설정"),
    "/handover": ("handover", "인수인계"),
    "/simulation": ("simulation", "시뮬레이션"),
    "/ota": ("ota", "가상 OTA"),
    "/admin": ("admin", "서비스 관리자"),
    "/cleaner": ("cleaner", "청소 직원"),
}


class Guard(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if path.startswith("/css") or path.startswith("/js"):
            return await call_next(request)
        user = request.session.get("user")
        if path == "/login":
            if user and request.method == "GET":
                return RedirectResponse("/", status_code=303)
            return await call_next(request)
        if user is None:
            return RedirectResponse("/login", status_code=303)
        if user.get("must_change_pw") and path not in ("/password", "/logout"):
            return RedirectResponse("/password", status_code=303)
        if path == "/password":
            return await call_next(request)
        role = user.get("role")
        if role == "CLEANER" and not path.startswith("/cleaner"):
            return RedirectResponse("/cleaner", status_code=303)
        if path.startswith("/cleaner") and role != "CLEANER":
            return RedirectResponse("/admin" if role == "ADMIN" else "/board", status_code=303)
        if path.startswith("/admin") and role != "ADMIN":
            return RedirectResponse("/board", status_code=303)
        if role == "ADMIN" and not path.startswith("/admin"):
            return RedirectResponse("/admin", status_code=303)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        return response


app.add_middleware(Guard)
app.add_middleware(SessionMiddleware, secret_key=os.getenv("HOTEL_SECRET", "hotel-manager-py-dev"), max_age=60 * 60 * 12)


@app.exception_handler(pymysql.MySQLError)
async def db_error(request: Request, exc: pymysql.MySQLError):
    detail = exc.args[1] if len(exc.args) > 1 else exc
    body = (
        "<!doctype html><meta charset='utf-8'><title>DB 연결</title>"
        f"<p>MySQL hotel DB에 연결하지 못했습니다.</p><pre>{html.escape(str(detail))}</pre>"
        "<p>MySQL이 켜져 있는지, hotel 계정이 있는지 확인해 주세요.</p>"
    )
    return HTMLResponse(body, status_code=500)


def _go(request: Request, url: str, msg=None, err=None):
    if msg:
        request.session["flash_ok"] = msg
    if err:
        request.session["flash_err"] = err
    return RedirectResponse(url, status_code=303)


def _ctx(request: Request, menu: str | None = None, **extra):
    user = request.session.get("user")
    data = {
        "request": request,
        "user": user,
        "msg": request.session.pop("flash_ok", None),
        "err": request.session.pop("flash_err", None),
        "now_text": datetime.now().strftime("%m/%d %H:%M"),
        "menu": menu,
        "rec_count": 0,
        "unread_count": 0,
        "handover_count": 0,
    }
    if user and user.get("role") == "HOTEL" and user.get("property_id"):
        with connect() as cur:
            data.update(shell_counts(cur, user["property_id"]))
    data.update(extra)
    return data


def _page(request: Request, name: str, menu: str | None = None, **extra):
    return templates.TemplateResponse(request, name, _ctx(request, menu, **extra))


def _act(request: Request, fn):
    try:
        with connect() as cur:
            message = fn(cur)
        return _go(request, "/board", msg=message)
    except AppError as exc:
        return _go(request, "/board", err=str(exc))
    except pymysql.MySQLError as exc:
        return _go(request, "/board", err=f"DB 오류: {exc.args[1] if len(exc.args) > 1 else exc}")


def _flag(value: str) -> bool:
    return str(value).lower() in ("1", "true", "on", "yes")


def _int(value: str | None):
    if value is None or str(value).strip() == "":
        return None
    return int(value)


@app.get("/")
def home(request: Request):
    user = request.session.get("user")
    if user and user.get("role") == "ADMIN":
        return RedirectResponse("/admin", status_code=303)
    if user and user.get("role") == "CLEANER":
        return RedirectResponse("/cleaner", status_code=303)
    return RedirectResponse("/board", status_code=303)


@app.get("/login", response_class=HTMLResponse)
def login_form(request: Request):
    return templates.TemplateResponse(
        request,
        "login.html",
        {"request": request, "err": None, "login_id": ""},
    )


@app.post("/login")
def login_submit(request: Request, loginId: str = Form(""), password: str = Form("")):
    try:
        user = login(loginId.strip(), password)
    except AppError as exc:
        return templates.TemplateResponse(
            request,
            "login.html",
            {"request": request, "err": str(exc), "login_id": loginId},
            status_code=400,
        )
    except pymysql.MySQLError as exc:
        detail = exc.args[1] if len(exc.args) > 1 else exc
        return templates.TemplateResponse(
            request,
            "login.html",
            {"request": request, "err": f"DB에 연결하지 못했습니다. {detail}", "login_id": loginId},
            status_code=500,
        )
    request.session["user"] = user
    if user["must_change_pw"]:
        return RedirectResponse("/password", status_code=303)
    return RedirectResponse("/", status_code=303)


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@app.get("/password", response_class=HTMLResponse)
def password_form(request: Request):
    return templates.TemplateResponse(request, "password.html", _ctx(request))


@app.post("/password")
def password_submit(request: Request, newPw: str = Form(""), confirm: str = Form("")):
    user = request.session.get("user")
    try:
        change_password(user, newPw, confirm)
    except AppError as exc:
        data = _ctx(request)
        data["err"] = str(exc)
        return templates.TemplateResponse(request, "password.html", data, status_code=400)
    request.session["user"] = user
    return RedirectResponse("/", status_code=303)


@app.get("/board", response_class=HTMLResponse)
def board_page(request: Request):
    user = request.session["user"]
    with connect() as cur:
        view = board_view(cur, user["property_id"])
    return _page(request, "board.html", "board", **view)


@app.get("/board/rooms", response_class=HTMLResponse)
def board_rooms(request: Request):
    user = request.session["user"]
    with connect() as cur:
        view = board_view(cur, user["property_id"])
    response = templates.TemplateResponse(request, "rooms.html", {"request": request, **view})
    response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/board/assign")
def board_assign(request: Request, reservationId: int = Form(...), roomId: int = Form(...)):
    user = request.session["user"]
    return _act(request, lambda cur: assign(cur, user, reservationId, roomId))


@app.post("/board/room/{room_id}")
def board_room_action(request: Request, room_id: int, cmd: str = Form(...), value: str = Form("")):
    user = request.session["user"]
    return _act(request, lambda cur: room_action(cur, user, room_id, cmd, value))


@app.get("/board/room/{room_id}/card", response_class=HTMLResponse)
def board_card(request: Request, room_id: int):
    user = request.session["user"]
    with connect() as cur:
        data = card(cur, user, room_id)
    return templates.TemplateResponse(request, "card.html", {"request": request, **data})


@app.post("/board/room/{room_id}/memo")
def board_memo(request: Request, room_id: int, memo: str = Form("")):
    user = request.session["user"]
    return _act(request, lambda cur: save_memo(cur, user, room_id, memo))


@app.post("/board/report")
def board_report(request: Request, memo: str = Form("")):
    user = request.session["user"]
    return _act(request, lambda cur: report(cur, user, memo))


@app.post("/board/booking-auto")
def board_booking_auto(request: Request, on: str = Form("false")):
    user = request.session["user"]
    flag = _flag(on)

    def run(cur):
        set_booking_auto(cur, user["property_id"], flag)
        if flag:
            return "예약 자동화를 켰습니다. 새로 받는 대실·숙박만 빈 객실과 마감에 맞춥니다."
        return "예약 자동화를 껐습니다."

    return _act(request, run)


@app.post("/board/settle")
def board_settle(request: Request):
    user = request.session["user"]
    return _act(request, lambda cur: settle(cur, user))


@app.post("/reservations/{reservation_id}/cancel")
def reservation_cancel(request: Request, reservation_id: int, reason: str = Form(""), returnTo: str = Form("")):
    user = request.session["user"]
    try:
        with connect() as cur:
            cancel_reservation(cur, user, reservation_id, reason)
        return _go(request, "/board" if returnTo == "board" else f"/reservations/{reservation_id}", msg="예약을 취소했습니다.")
    except AppError as exc:
        return _go(request, "/board" if returnTo == "board" else f"/reservations/{reservation_id}", err=str(exc))


@app.post("/reservations/{reservation_id}/payments")
def reservation_pay(
    request: Request,
    reservation_id: int,
    kind: str = Form("ETC"),
    method: str = Form("CARD"),
    amount: str = Form(""),
    memo: str = Form(""),
    nights: str = Form(""),
    hours: str = Form(""),
    next: str = Form(""),
):
    user = request.session["user"]
    back = "/board" if next == "board" else f"/reservations/{reservation_id}"
    try:
        with connect() as cur:
            add_payment(cur, user, reservation_id, kind, method, _int(amount), memo, _int(nights), _int(hours))
        return _go(request, back, msg="결제를 기록했습니다.")
    except AppError as exc:
        return _go(request, back, err=str(exc))
    except ValueError:
        return _go(request, back, err="금액과 연장 시간은 숫자로 입력해 주세요.")


@app.post("/reservations/{reservation_id}/payments/{payment_id}/cancel")
def reservation_pay_cancel(request: Request, reservation_id: int, payment_id: int, next: str = Form("")):
    user = request.session["user"]
    back = "/board" if next == "board" else f"/reservations/{reservation_id}"
    try:
        with connect() as cur:
            message = cancel_payment(cur, user, reservation_id, payment_id)
        return _go(request, back, msg=message)
    except AppError as exc:
        return _go(request, back, err=str(exc))


@app.post("/price/{rec_id}/apply")
def price_apply(request: Request, rec_id: int):
    return _go(request, "/board", err="가격 적용은 아직 파이썬으로 옮기지 않았습니다.")


@app.post("/simulation/auto")
def simulation_auto(request: Request):
    return _go(request, "/board", err="시뮬레이션 자동 운영은 아직 파이썬으로 옮기지 않았습니다.")


@app.get("/reservations/new", response_class=HTMLResponse)
def reservation_new(request: Request):
    return _page(request, "soon.html", "reservation", title="예약 등록", detail="예약 등록 화면은 다음 단계에서 옮깁니다.")


@app.get("/reservations/{reservation_id}", response_class=HTMLResponse)
def reservation_detail(request: Request, reservation_id: int):
    return _page(
        request,
        "soon.html",
        "reservation",
        title=f"예약 {reservation_id}",
        detail="예약 상세 화면은 다음 단계에서 옮깁니다. 현황판 더블클릭 창에서는 같은 정보를 볼 수 있습니다.",
    )


@app.api_route("/{path:path}", methods=["GET"], response_class=HTMLResponse)
def soon(request: Request, path: str):
    key = "/" + path
    menu, title = SOON.get(key, ("", "아직 옮기지 않은 화면"))
    if key not in SOON:
        title = "아직 옮기지 않은 화면"
    return _page(request, "soon.html", menu, title=title, detail="이 화면은 자바 프로젝트에 있고, 파이썬으로는 현황판 다음에 옮깁니다.")
