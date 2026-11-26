"""현황판 업무. 자바 BoardService·ReservationService의 현황판에서 쓰는 부분."""

import re
from datetime import datetime, timedelta

from app import clock
from app.codes import pay_kind, room_status, stay_type
from app.db import AppError, changed, many, one, scalar


RES_BASE = """
SELECT rv.*, rm.room_no, rt.name AS room_type_name, ch.name AS channel_name, ch.channel_type,
       (SELECT COALESCE(SUM(p.amount), 0) FROM payment p
         WHERE p.reservation_id = rv.reservation_id AND p.kind = 'ROOM' AND p.canceled = 0) AS paid_amount
  FROM reservation rv
  JOIN room_type rt ON rt.room_type_id = rv.room_type_id
  JOIN channel ch ON ch.channel_id = rv.channel_id
  LEFT JOIN room rm ON rm.room_id = rv.room_id
"""

BOARD_SQL = """
SELECT r.room_id, r.floor, r.room_no, r.room_type_id, rt.name AS room_type_name, r.status, r.status_before,
       r.block_reason, r.block_until, r.board_memo, r.version,
       rv.reservation_id AS res_id, rv.guest_name, rv.stay_type, rv.start_at, rv.end_at, rv.checkin_at,
       rv.status AS res_status, rv.total_price, ch.name AS channel_name,
       ct.task_id, ct.status AS task_status, ct.task_type, ct.started_at AS task_started_at,
       ct.chk_bed, ct.chk_bath, ct.chk_amenity,
       COALESCE(dpr.price, rt.rent_price) AS rent_price,
       COALESCE(dps.price, rt.stay_price) AS stay_price
  FROM room r
  JOIN room_type rt ON rt.room_type_id = r.room_type_id
  LEFT JOIN reservation rv ON rv.reservation_id = (
        SELECT x.reservation_id FROM reservation x
         WHERE x.room_id = r.room_id
           AND (x.status = 'CHECKED_IN'
                OR (x.status = 'RESERVED' AND x.start_at < CURDATE() + INTERVAL 1 DAY))
         ORDER BY (x.status = 'CHECKED_IN') DESC, x.start_at
         LIMIT 1)
  LEFT JOIN channel ch ON ch.channel_id = rv.channel_id
  LEFT JOIN cleaning_task ct ON ct.task_id = (
        SELECT MAX(t.task_id) FROM cleaning_task t WHERE t.room_id = r.room_id AND t.status <> 'DONE')
  LEFT JOIN daily_price dpr ON dpr.room_type_id = rt.room_type_id AND dpr.target_date = CURDATE() AND dpr.stay_type = 'RENT'
  LEFT JOIN daily_price dps ON dps.room_type_id = rt.room_type_id AND dps.target_date = CURDATE() AND dps.stay_type = 'STAY'
 WHERE r.property_id = %(property_id)s
 ORDER BY r.floor, r.room_no
"""


def _won(amount) -> str:
    return f"{int(amount):,}"


def _num(row, key) -> int:
    if not row:
        return 0
    value = row.get(key)
    if value is None:
        value = row.get(key.lower())
    if value is None:
        value = row.get(key.upper())
    return int(value or 0)


def _memo_parts(text):
    if not text or not str(text).strip():
        return "", ""
    raw = str(text)
    slash = raw.find("/")
    if slash < 0:
        return raw.strip(), ""
    return raw[:slash].strip(), raw[slash + 1 :].strip()


def decorate_room(row) -> dict:
    now = datetime.now()
    status = row.get("status")
    res_status = row.get("res_status")
    end_at = row.get("end_at")
    checkin_at = row.get("checkin_at")
    minutes_left = None
    if end_at is not None and res_status == "CHECKED_IN":
        minutes_left = int((end_at - now).total_seconds() // 60)
    left_text = ""
    if minutes_left is not None:
        if minutes_left < 0:
            left_text = f"초과 {(-minutes_left) // 60}:{(-minutes_left) % 60:02d}"
        else:
            left_text = f"{minutes_left // 60}:{minutes_left % 60:02d} 남음"
    start_at = row.get("start_at")
    nights = 0
    if start_at is not None and end_at is not None:
        nights = max((end_at.date() - start_at.date()).days, 1)
    css = {
        "CHECKED_IN_RENT": "s-rent",
        "CHECKED_IN_STAY": "s-stay",
        "CHECKED_IN_CONSECUTIVE": "s-cons",
        "CHECKOUT_PENDING": "s-clean",
        "STAY_CLEANING_PENDING": "s-clean",
        "CLEANING": "s-work",
        "INSPECTION": "s-insp",
        "MAINTENANCE": "s-stop",
    }.get(status, "s-free")
    label, side = _memo_parts(row.get("board_memo"))
    before = row.get("status_before")
    tile = dict(row)
    tile.update(
        css=css,
        soon=minutes_left is not None and minutes_left <= 30,
        undo_checkin=bool(
            checkin_at is not None
            and res_status == "CHECKED_IN"
            and checkin_at + timedelta(minutes=30) >= now
        ),
        minutes_left=minutes_left,
        left_text=left_text,
        nights=nights,
        status_label=room_status(status),
        status_before_label="" if not before or not str(before).strip() else room_status(before),
        memo_label=label,
        memo_side=side,
        start_at_text=clock.fmt_dt(start_at),
        end_at_text=clock.fmt_dt(end_at),
        checkin_at_text=clock.fmt_dt(checkin_at),
        task_started_at_text=clock.fmt_dt(row.get("task_started_at")),
    )
    return tile


def decorate_guest(row) -> dict:
    guest = dict(row)
    guest["stay_label"] = stay_type(row.get("stay_type"))
    guest["start_at_text"] = clock.fmt_dt(row.get("start_at"))
    return guest


def _css_bucket(css: str) -> str:
    if css == "s-free":
        return "s-free"
    if css in ("s-clean", "s-insp", "s-work"):
        return "s-clean"
    if css == "s-stop":
        return "s-stop"
    return "s-use"


def board_view(cur, property_id: int) -> dict:
    rooms = [decorate_room(row) for row in many(cur, BOARD_SQL, property_id=property_id)]
    floors = []
    counts = {"s-free": 0, "s-use": 0, "s-clean": 0, "s-stop": 0}
    current = None
    for room in rooms:
        if current is None or current["floor"] != room["floor"]:
            current = {"floor": room["floor"], "rooms": []}
            floors.append(current)
        current["rooms"].append(room)
        counts[_css_bucket(room["css"])] += 1
    guests = [
        decorate_guest(row)
        for row in many(
            cur,
            RES_BASE
            + """
             WHERE rv.property_id = %(property_id)s
               AND rv.room_id IS NULL
               AND rv.status = 'RESERVED'
               AND rv.start_at >= CURDATE()
               AND rv.start_at < CURDATE() + INTERVAL 1 DAY
             ORDER BY CASE rv.stay_type
                        WHEN 'RENT' THEN 1
                        WHEN 'STAY' THEN 2
                        WHEN 'CONSECUTIVE' THEN 3
                        ELSE 4
                      END, rv.start_at
            """,
            property_id=property_id,
        )
    ]
    recs = [
        _decorate_rec(row)
        for row in many(
            cur,
            """
            SELECT pr.*, rt.name AS room_type_name
              FROM price_recommendation pr
              JOIN room_type rt ON rt.room_type_id = pr.room_type_id
             WHERE rt.property_id = %(property_id)s
               AND pr.status = 'PENDING'
               AND pr.target_date >= CURDATE()
             ORDER BY pr.target_date, rt.sort_order
            """,
            property_id=property_id,
        )
    ]
    shown = recs[:5]
    top = max(recs, key=lambda item: abs(item["diff"])) if recs else None
    prop = one(cur, "SELECT booking_auto FROM property WHERE property_id = %(property_id)s", property_id=property_id)
    return {
        "floors": floors,
        "counts": counts,
        "unassigned": guests,
        "recs": shown,
        "top_rec": top,
        "rec_count": len(recs),
        "booking_auto": bool(prop and prop.get("booking_auto")),
    }


def _decorate_rec(row) -> dict:
    current = int(row.get("current_price") or 0)
    suggested = int(row.get("suggested_price") or 0)
    rate = 0 if current == 0 else int(round((suggested - current) * 100 / current))
    item = dict(row)
    item.update(
        diff=suggested - current,
        change_rate=rate,
        target_date_text=clock.fmt_date(row.get("target_date")),
        stay_label=stay_type(row.get("stay_type")),
    )
    return item


def shell_counts(cur, property_id: int) -> dict:
    return {
        "rec_count": int(
            scalar(
                cur,
                """
                SELECT COUNT(*) FROM price_recommendation pr
                  JOIN room_type rt ON rt.room_type_id = pr.room_type_id
                 WHERE rt.property_id = %(property_id)s
                   AND pr.status = 'PENDING' AND pr.target_date >= CURDATE()
                """,
                property_id=property_id,
            )
            or 0
        ),
        "unread_count": int(
            scalar(
                cur,
                "SELECT COUNT(*) FROM notification WHERE property_id = %(property_id)s AND read_at IS NULL",
                property_id=property_id,
            )
            or 0
        ),
        "handover_count": int(
            scalar(
                cur,
                "SELECT COUNT(*) FROM handover WHERE property_id = %(property_id)s AND confirmed_at IS NULL",
                property_id=property_id,
            )
            or 0
        ),
    }


def _log(cur, property_id, target_type, target_id, field, before, after):
    cur.execute(
        """
        INSERT INTO change_log (property_id, target_type, target_id, field_name, before_value, after_value)
        VALUES (%(property_id)s, %(target_type)s, %(target_id)s, %(field)s, %(before)s, %(after)s)
        """,
        {
            "property_id": property_id,
            "target_type": target_type,
            "target_id": target_id,
            "field": field,
            "before": clock.as_text(before),
            "after": clock.as_text(after),
        },
    )


def _lock_room(cur, room_id):
    return one(cur, "SELECT * FROM room WHERE room_id = %(room_id)s FOR UPDATE", room_id=room_id)


def _property(cur, property_id):
    prop = one(cur, "SELECT * FROM property WHERE property_id = %(property_id)s", property_id=property_id)
    if prop is None:
        raise AppError("숙소를 찾을 수 없습니다.")
    return prop


def _own_room(room, property_id):
    if room is None or int(room["property_id"]) != int(property_id):
        raise AppError("객실을 찾을 수 없습니다.")


def _reservation(cur, property_id, reservation_id):
    row = one(
        cur,
        RES_BASE + " WHERE rv.property_id = %(property_id)s AND rv.reservation_id = %(reservation_id)s",
        property_id=property_id,
        reservation_id=reservation_id,
    )
    if row is None:
        raise AppError("예약을 찾을 수 없습니다.")
    return row


def _in_use(cur, room_id, label):
    row = one(
        cur,
        """
        SELECT * FROM reservation
         WHERE room_id = %(room_id)s AND status = 'CHECKED_IN'
         ORDER BY start_at LIMIT 1
        """,
        room_id=room_id,
    )
    if row is None:
        raise AppError(f"{label}에 이용 중인 손님이 없습니다.")
    return row


def _open_task(cur, room_id, label):
    row = one(
        cur,
        """
        SELECT * FROM cleaning_task
         WHERE room_id = %(room_id)s AND status <> 'DONE'
         ORDER BY task_id DESC LIMIT 1
        """,
        room_id=room_id,
    )
    if row is None:
        raise AppError(f"{label}에 진행 중인 청소 업무가 없습니다.")
    return row


def _overlap(cur, room_id, start_at, end_at, clean_minutes, exclude_id) -> int:
    return int(
        scalar(
            cur,
            """
            SELECT COUNT(*) FROM reservation
             WHERE room_id = %(room_id)s
               AND status IN ('RESERVED', 'CHECKED_IN')
               AND reservation_id <> %(exclude_id)s
               AND %(start_at)s < end_at + INTERVAL %(clean)s MINUTE
               AND %(end_at)s + INTERVAL %(clean)s MINUTE > start_at
            """,
            room_id=room_id,
            start_at=start_at,
            end_at=end_at,
            clean=int(clean_minutes or 0),
            exclude_id=exclude_id or 0,
        )
        or 0
    )


def _change_room(cur, property_id, room, status):
    cur.execute(
        "UPDATE room SET status = %(status)s, version = version + 1 WHERE room_id = %(room_id)s",
        {"status": status, "room_id": room["room_id"]},
    )
    _log(cur, property_id, "ROOM", room["room_id"], "status", room["status"], status)


def _new_cleaning(cur, room_id, reservation_id, task_type, reason=None):
    cur.execute(
        """
        INSERT INTO cleaning_task (room_id, reservation_id, task_type, request_reason)
        VALUES (%(room_id)s, %(reservation_id)s, %(task_type)s, %(reason)s)
        """,
        {"room_id": room_id, "reservation_id": reservation_id, "task_type": task_type, "reason": reason},
    )


def _notify(cur, property_id, noti_type, message, ref_type, ref_id):
    cur.execute(
        """
        INSERT INTO notification (property_id, noti_type, message, ref_type, ref_id)
        VALUES (%(property_id)s, %(noti_type)s, %(message)s, %(ref_type)s, %(ref_id)s)
        """,
        {
            "property_id": property_id,
            "noti_type": noti_type,
            "message": message,
            "ref_type": ref_type,
            "ref_id": ref_id,
        },
    )


def _status_after_clean(cur, room_id, task) -> str:
    if task is None or task.get("task_type") != "MIDSTAY":
        return "AVAILABLE"
    staying = one(
        cur,
        "SELECT * FROM reservation WHERE room_id = %(room_id)s AND status = 'CHECKED_IN' ORDER BY start_at LIMIT 1",
        room_id=room_id,
    )
    if staying is None:
        return "AVAILABLE"
    if staying.get("stay_type") == "CONSECUTIVE":
        return "CHECKED_IN_CONSECUTIVE"
    if staying.get("stay_type") == "RENT":
        return "CHECKED_IN_RENT"
    return "CHECKED_IN_STAY"


def _close_hour(prop) -> int:
    hour = prop.get("rent_close_hour")
    return 22 if hour is None else int(hour)


def _check_extend(prop, reservation, new_end):
    if reservation is None or reservation.get("stay_type") != "RENT" or reservation.get("start_at") is None or new_end is None:
        return
    close = _close_hour(prop)
    start_hour = clock.day_start(prop)
    close_at = clock.at(clock.business_date(reservation["start_at"], start_hour), close, 0)
    if new_end > close_at:
        raise AppError(f"대실 마감은 {clock.label(close)}입니다. 그 시각을 넘겨 연장할 수 없습니다.")


def _current_price(cur, room_type_id, on_date, stay) -> int:
    row = one(
        cur,
        """
        SELECT price FROM daily_price
         WHERE room_type_id = %(room_type_id)s AND target_date = %(on_date)s AND stay_type = %(stay)s
        """,
        room_type_id=room_type_id,
        on_date=on_date,
        stay=stay,
    )
    if row is not None:
        return int(row["price"])
    rt = one(cur, "SELECT * FROM room_type WHERE room_type_id = %(room_type_id)s", room_type_id=room_type_id)
    if rt is None:
        return 0
    if stay == "EXTEND":
        return int(rt.get("extend_price") or 0)
    if stay == "RENT":
        return int(rt.get("rent_price") or 0)
    return int(rt.get("stay_price") or 0)


def _insert_payment(cur, reservation_id, method, kind, amount, memo) -> int:
    cur.execute(
        """
        INSERT INTO payment (reservation_id, method, kind, amount, memo)
        VALUES (%(reservation_id)s, %(method)s, %(kind)s, %(amount)s, %(memo)s)
        """,
        {
            "reservation_id": reservation_id,
            "method": method,
            "kind": kind,
            "amount": int(amount),
            "memo": memo,
        },
    )
    return int(cur.lastrowid)


def _record_room_payment(cur, reservation, method):
    total = reservation.get("total_price")
    if total is None or int(total) <= 0:
        return
    existing = many(
        cur,
        "SELECT * FROM payment WHERE reservation_id = %(reservation_id)s",
        reservation_id=reservation["reservation_id"],
    )
    for old in existing:
        if old.get("kind") == "ROOM" and not old.get("canceled"):
            return
    channel = one(cur, "SELECT * FROM channel WHERE channel_id = %(channel_id)s", channel_id=reservation["channel_id"])
    ota = channel is not None and channel.get("channel_type") == "OTA"
    if ota:
        pay_method = "OTA"
    elif method in ("CASH", "CARD", "TRANSFER"):
        pay_method = method
    else:
        pay_method = "CARD"
    deposit = int(reservation.get("deposit") or 0)
    memo = f"입실 시 결제 기록 (예약금 {_won(deposit)}원 포함)" if deposit > 0 else "입실 시 결제 기록"
    _insert_payment(cur, reservation["reservation_id"], pay_method, "ROOM", total, memo)


def assign(cur, user, reservation_id, room_id) -> str:
    reservation = _reservation(cur, user["property_id"], reservation_id)
    room = _lock_room(cur, room_id)
    _own_room(room, user["property_id"])
    if int(room["room_type_id"]) != int(reservation["room_type_id"]):
        raise AppError(f"예약한 객실 타입({reservation['room_type_name']})과 다른 객실입니다.")
    if room["status"] == "MAINTENANCE":
        raise AppError(f"{room['room_no']}호는 판매중지 상태입니다.")
    if room["status"] == "INSPECTION":
        raise AppError(f"{room['room_no']}호는 점검 중입니다.")
    prop = _property(cur, user["property_id"])
    if _overlap(cur, room_id, reservation["start_at"], reservation["end_at"], prop.get("clean_minutes"), reservation["reservation_id"]):
        raise AppError(f"{room['room_no']}호는 그 시간에 다른 예약이 있습니다.")
    cur.execute(
        """
        UPDATE reservation SET room_id = %(room_id)s, version = version + 1
         WHERE reservation_id = %(reservation_id)s AND version = %(version)s
        """,
        {"room_id": room_id, "reservation_id": reservation_id, "version": reservation["version"]},
    )
    if not changed(cur):
        raise AppError("다른 화면에서 먼저 수정되었습니다. 새로고침 후 다시 시도해 주세요.")
    _log(cur, user["property_id"], "RESERVATION", reservation_id, "room_id", reservation.get("room_no"), room["room_no"])
    return f"{reservation['guest_name']} 님을 {room['room_no']}호에 배정했습니다."


def room_action(cur, user, room_id, cmd, value) -> str:
    room = _lock_room(cur, room_id)
    _own_room(room, user["property_id"])
    pid = user["property_id"]
    no = f"{room['room_no']}호"
    if room["status"] == "INSPECTION" and cmd != "inspect_done":
        raise AppError(f"{no}는 점검 중입니다. 점검을 종료한 뒤 처리해 주세요.")

    if cmd == "checkin":
        reservation = one(
            cur,
            """
            SELECT * FROM reservation
             WHERE room_id = %(room_id)s AND status = 'RESERVED' AND start_at < CURDATE() + INTERVAL 1 DAY
             ORDER BY start_at LIMIT 1
            """,
            room_id=room_id,
        )
        if reservation is None:
            raise AppError(f"{no}에 오늘 배정된 예약이 없습니다.")
        if room["status"] != "AVAILABLE":
            raise AppError(f"{no}는 지금 입실할 수 없는 상태입니다.")
        cur.execute(
            """
            UPDATE reservation SET status = 'CHECKED_IN', checkin_at = NOW(), version = version + 1
             WHERE reservation_id = %(reservation_id)s AND status = 'RESERVED' AND room_id IS NOT NULL
            """,
            {"reservation_id": reservation["reservation_id"]},
        )
        if not changed(cur):
            raise AppError("입실 처리하지 못했습니다. 새로고침 후 다시 시도해 주세요.")
        full = _reservation(cur, pid, reservation["reservation_id"])
        _record_room_payment(cur, full, value)
        stay = full.get("stay_type")
        status = "CHECKED_IN_RENT" if stay == "RENT" else "CHECKED_IN_CONSECUTIVE" if stay == "CONSECUTIVE" else "CHECKED_IN_STAY"
        _change_room(cur, pid, room, status)
        _log(cur, pid, "RESERVATION", reservation["reservation_id"], "status", "RESERVED", "CHECKED_IN")
        return f"{no} {full['guest_name']} 님 입실 처리했습니다."

    if cmd == "undo_checkin":
        if not room["status"] or not str(room["status"]).startswith("CHECKED_IN"):
            raise AppError("입실 중인 객실만 입실 취소할 수 있습니다.")
        reservation = _in_use(cur, room_id, no)
        if int(reservation.get("extended_min") or 0) > 0:
            raise AppError("연장한 뒤에는 입실 취소할 수 없습니다.")
        checkin_at = reservation.get("checkin_at")
        if checkin_at is None or checkin_at + timedelta(minutes=30) < datetime.now():
            raise AppError("입실 후 30분이 지나 취소할 수 없습니다.")
        cur.execute(
            """
            UPDATE reservation
               SET status = 'RESERVED', checkin_at = NULL, version = version + 1
             WHERE reservation_id = %(reservation_id)s
               AND status = 'CHECKED_IN'
               AND checkin_at >= NOW() - INTERVAL 30 MINUTE
               AND extended_min = 0
            """,
            {"reservation_id": reservation["reservation_id"]},
        )
        if not changed(cur):
            raise AppError("입실을 취소하지 못했습니다. 새로고침 후 다시 시도해 주세요.")
        cur.execute(
            """
            UPDATE payment SET canceled = 1, canceled_at = NOW()
             WHERE reservation_id = %(reservation_id)s AND kind = 'ROOM' AND canceled = 0
               AND memo LIKE '입실 시 결제 기록%%'
            """,
            {"reservation_id": reservation["reservation_id"]},
        )
        _change_room(cur, pid, room, "AVAILABLE")
        _log(cur, pid, "RESERVATION", reservation["reservation_id"], "status", "CHECKED_IN", "RESERVED")
        return f"{no} {reservation['guest_name']} 님 입실을 취소하고 입실 전으로 되돌렸습니다."

    if cmd == "unassign":
        if room["status"] != "AVAILABLE":
            raise AppError("입실 전인 배정만 취소할 수 있습니다.")
        reservation = one(
            cur,
            """
            SELECT * FROM reservation
             WHERE room_id = %(room_id)s AND status = 'RESERVED' AND start_at < CURDATE() + INTERVAL 1 DAY
             ORDER BY start_at LIMIT 1
            """,
            room_id=room_id,
        )
        if reservation is None:
            raise AppError(f"{no}에 입실 예정인 예약이 없습니다.")
        cur.execute(
            """
            UPDATE reservation SET room_id = NULL, version = version + 1
             WHERE reservation_id = %(reservation_id)s AND status = 'RESERVED' AND version = %(version)s
            """,
            {"reservation_id": reservation["reservation_id"], "version": reservation["version"]},
        )
        if not changed(cur):
            raise AppError("다른 화면에서 먼저 수정되었습니다. 새로고침 후 다시 시도해 주세요.")
        _log(cur, pid, "RESERVATION", reservation["reservation_id"], "room_id", room["room_no"], "미배정")
        return f"{reservation['guest_name']} 님의 입실 예정을 취소하고 예약자 모아보기로 옮겼습니다."

    if cmd == "checkout":
        reservation = _in_use(cur, room_id, no)
        cur.execute(
            """
            UPDATE reservation SET status = 'CHECKED_OUT', checkout_at = NOW(), version = version + 1
             WHERE reservation_id = %(reservation_id)s AND status = 'CHECKED_IN'
            """,
            {"reservation_id": reservation["reservation_id"]},
        )
        _change_room(cur, pid, room, "CHECKOUT_PENDING")
        _new_cleaning(cur, room_id, reservation["reservation_id"], "CHECKOUT")
        _log(cur, pid, "RESERVATION", reservation["reservation_id"], "status", "CHECKED_IN", "CHECKED_OUT")
        _notify(cur, pid, "CLEAN_WAIT", f"{no} 퇴실 후 청소 대기 중입니다.", "ROOM", room_id)
        return f"{no} 퇴실 처리했습니다. 청소 대기로 바뀌었습니다."

    if cmd == "extend":
        reservation = _in_use(cur, room_id, no)
        if reservation.get("stay_type") != "RENT":
            raise AppError("연장은 대실만 가능합니다.")
        prop = _property(cur, pid)
        minutes = int(prop.get("extend_unit_min") or 60)
        new_end = reservation["end_at"] + timedelta(minutes=minutes)
        _check_extend(prop, reservation, new_end)
        cur.execute(
            """
            UPDATE reservation
               SET end_at = end_at + INTERVAL %(minutes)s MINUTE,
                   extended_min = extended_min + %(minutes)s,
                   version = version + 1
             WHERE reservation_id = %(reservation_id)s AND status = 'CHECKED_IN'
            """,
            {"minutes": minutes, "reservation_id": reservation["reservation_id"]},
        )
        on_date = clock.business_date(reservation["start_at"], clock.day_start(prop))
        amount = _current_price(cur, room["room_type_id"], on_date, "EXTEND") * minutes // 60
        method = value if value and str(value).strip() else "CARD"
        _insert_payment(cur, reservation["reservation_id"], method, "EXTEND", amount, f"{minutes}분 연장")
        _log(cur, pid, "RESERVATION", reservation["reservation_id"], "end_at", reservation["end_at"], new_end)
        return f"{no} {minutes}분 연장, 연장 요금 {_won(amount)}원 결제 기록했습니다."

    if cmd == "move":
        reservation = _in_use(cur, room_id, no)
        target = one(
            cur,
            "SELECT * FROM room WHERE property_id = %(property_id)s AND room_no = %(room_no)s",
            property_id=pid,
            room_no=(value or "").strip(),
        )
        if target is None:
            raise AppError("이동할 객실 번호를 확인해 주세요.")
        if target["status"] != "AVAILABLE":
            raise AppError(f"{target['room_no']}호는 공실이 아닙니다.")
        locked = _lock_room(cur, target["room_id"])
        prop = _property(cur, pid)
        if _overlap(cur, locked["room_id"], reservation["start_at"], reservation["end_at"], prop.get("clean_minutes"), reservation["reservation_id"]):
            raise AppError(f"{locked['room_no']}호는 그 시간에 다른 예약이 있습니다.")
        cur.execute(
            """
            UPDATE reservation SET room_id = %(room_id)s, version = version + 1
             WHERE reservation_id = %(reservation_id)s AND version = %(version)s
            """,
            {"room_id": locked["room_id"], "reservation_id": reservation["reservation_id"], "version": reservation["version"]},
        )
        if not changed(cur):
            raise AppError("다른 화면에서 먼저 수정되었습니다. 새로고침 후 다시 시도해 주세요.")
        _log(cur, pid, "RESERVATION", reservation["reservation_id"], "room_id", room["room_no"], locked["room_no"])
        _change_room(cur, pid, locked, room["status"])
        _change_room(cur, pid, room, "CHECKOUT_PENDING")
        _new_cleaning(cur, room_id, reservation["reservation_id"], "CHECKOUT")
        return f"{no} → {locked['room_no']}호로 이동했습니다. {no}는 청소 대기입니다."

    if cmd == "clean_start":
        task = _open_task(cur, room_id, no)
        cur.execute(
            """
            UPDATE cleaning_task
               SET status = 'CLEANING', started_at = NOW(), assignee_name = %(assignee)s
             WHERE task_id = %(task_id)s AND status = 'WAITING'
            """,
            {"assignee": value, "task_id": task["task_id"]},
        )
        _change_room(cur, pid, room, "CLEANING")
        return f"{no} 청소를 시작했습니다."

    if cmd == "clean_done":
        if room["status"] != "CLEANING":
            raise AppError("청소 중인 객실만 청소 완료할 수 있습니다.")
        task = _open_task(cur, room_id, no)
        cur.execute(
            """
            UPDATE cleaning_task
               SET status = 'DONE', cleaned_at = NOW(), done_at = NOW()
             WHERE task_id = %(task_id)s AND status = 'CLEANING'
            """,
            {"task_id": task["task_id"]},
        )
        if not changed(cur):
            raise AppError("청소 중인 업무를 찾을 수 없습니다.")
        nxt = _status_after_clean(cur, room_id, task)
        _change_room(cur, pid, room, nxt)
        if nxt != "AVAILABLE":
            return f"{no} 객실 청소를 마쳤습니다. 손님은 계속 이용 중입니다."
        return f"{no} 청소 완료, 판매 가능(공실)으로 변경했습니다."

    if cmd == "stay_clean":
        if room["status"] not in ("CHECKED_IN_STAY", "CHECKED_IN_CONSECUTIVE"):
            raise AppError("숙박·연박 이용 중인 객실만 청소 대기로 돌릴 수 있습니다.")
        if one(cur, "SELECT task_id FROM cleaning_task WHERE room_id = %(room_id)s AND status <> 'DONE' LIMIT 1", room_id=room_id):
            raise AppError("이미 진행 중인 청소가 있습니다.")
        staying = _in_use(cur, room_id, no)
        mark = "연박청소" if room["status"] == "CHECKED_IN_CONSECUTIVE" else "숙박청소"
        _new_cleaning(cur, room_id, staying["reservation_id"], "MIDSTAY")
        _change_room(cur, pid, room, "STAY_CLEANING_PENDING")
        _notify(cur, pid, "CLEAN_WAIT", f"{no} 숙박·연박 청소 대기입니다. 손님 짐이 있습니다.", "ROOM", room_id)
        return f"{no} 청소 대기로 바꿨습니다. 손님은 그대로 있고, 청소 직원 화면에는 {mark}로 표시됩니다."

    if cmd == "stay_clean_cancel":
        if room["status"] != "STAY_CLEANING_PENDING":
            raise AppError("숙박·연박 청소 대기인 객실만 요청을 취소할 수 있습니다.")
        waiting = _open_task(cur, room_id, no)
        if waiting.get("task_type") != "MIDSTAY" or waiting.get("status") != "WAITING":
            raise AppError("아직 시작하지 않은 객실 청소만 취소할 수 있습니다.")
        cur.execute(
            """
            DELETE FROM cleaning_task
             WHERE task_id = %(task_id)s AND status = 'WAITING' AND task_type = 'MIDSTAY'
            """,
            {"task_id": waiting["task_id"]},
        )
        if not changed(cur):
            raise AppError("청소 요청을 취소하지 못했습니다.")
        _change_room(cur, pid, room, _status_after_clean(cur, room_id, waiting))
        return f"{no} 청소 요청을 취소하고 이용 중으로 되돌렸습니다."

    if cmd == "reclean":
        if room["status"] != "AVAILABLE":
            raise AppError("공실인 객실만 재청소를 요청할 수 있습니다.")
        if one(cur, "SELECT task_id FROM cleaning_task WHERE room_id = %(room_id)s AND status <> 'DONE' LIMIT 1", room_id=room_id):
            raise AppError("이미 진행 중인 청소가 있습니다.")
        text = (value or "").strip()
        if not text:
            raise AppError("요청 사유를 입력해 주세요.")
        text = text[:200]
        _new_cleaning(cur, room_id, None, "CHECKOUT", text)
        _change_room(cur, pid, room, "CHECKOUT_PENDING")
        return f"{room['room_no']}호 재청소를 요청했습니다. 사유: {text}"

    if cmd == "block":
        status = room["status"]
        if status not in ("AVAILABLE", "CLEANING"):
            raise AppError("공실 또는 청소 중인 객실만 판매중지할 수 있습니다.")
        if status == "CLEANING":
            task = _open_task(cur, room_id, no)
            if task.get("task_type") == "MIDSTAY":
                raise AppError("손님 이용 중 청소는 판매중지할 수 없습니다. 청소를 마치면 이용 중으로 돌아갑니다.")
            if task.get("status") != "CLEANING":
                raise AppError("청소 업무 상태를 확인해 주세요.")
        reason = (value or "").strip() or "사유 없음"
        cur.execute(
            """
            UPDATE room
               SET status = 'MAINTENANCE', block_reason = %(reason)s, block_until = NULL, version = version + 1
             WHERE room_id = %(room_id)s
            """,
            {"reason": reason, "room_id": room_id},
        )
        _log(cur, pid, "ROOM", room_id, "status", status, "MAINTENANCE")
        return f"{no} 판매중지 ({reason})"

    if cmd == "reason":
        if room["status"] != "MAINTENANCE":
            raise AppError("판매중지 객실만 사유를 수정할 수 있습니다.")
        reason = ((value or "").strip() or "사유 없음")[:200]
        cur.execute(
            "UPDATE room SET block_reason = %(reason)s, version = version + 1 WHERE room_id = %(room_id)s",
            {"reason": reason, "room_id": room_id},
        )
        _log(cur, pid, "ROOM", room_id, "block_reason", room.get("block_reason"), reason)
        return f"{no} 판매중지 사유를 수정했습니다."

    if cmd == "unblock":
        if room["status"] != "MAINTENANCE":
            raise AppError("판매중지 상태인 객실만 해제할 수 있습니다.")
        task = one(
            cur,
            """
            SELECT * FROM cleaning_task
             WHERE room_id = %(room_id)s AND status <> 'DONE'
             ORDER BY task_id DESC LIMIT 1
            """,
            room_id=room_id,
        )
        if task is not None:
            if task.get("status") != "CLEANING":
                raise AppError("청소 업무 상태를 확인해 주세요.")
            cur.execute(
                """
                UPDATE cleaning_task
                   SET status = 'DONE', cleaned_at = NOW(), done_at = NOW()
                 WHERE task_id = %(task_id)s AND status = 'CLEANING'
                """,
                {"task_id": task["task_id"]},
            )
            if not changed(cur):
                raise AppError("청소 업무를 완료 처리하지 못했습니다.")
        cur.execute(
            """
            UPDATE room
               SET status = 'AVAILABLE', block_reason = NULL, block_until = NULL, version = version + 1
             WHERE room_id = %(room_id)s
            """,
            {"room_id": room_id},
        )
        _log(cur, pid, "ROOM", room_id, "status", "MAINTENANCE", "AVAILABLE")
        return f"{no} 판매중지를 해제하고 공실로 변경했습니다."

    if cmd == "inspect":
        if room["status"] == "INSPECTION":
            raise AppError(f"{no}는 이미 점검 중입니다.")
        cur.execute(
            """
            UPDATE room
               SET status = 'INSPECTION', status_before = %(previous)s, version = version + 1
             WHERE room_id = %(room_id)s AND status <> 'INSPECTION'
            """,
            {"previous": room["status"], "room_id": room_id},
        )
        if not changed(cur):
            raise AppError(f"{no}를 점검 중으로 바꾸지 못했습니다.")
        _log(cur, pid, "ROOM", room_id, "status", room["status"], "INSPECTION")
        return f"{no} 점검 중으로 바꿨습니다. 끝나면 이전 상태({room_status(room['status'])})로 되돌릴 수 있습니다."

    if cmd == "inspect_done":
        if room["status"] != "INSPECTION":
            raise AppError("점검 중인 객실만 점검을 끝낼 수 있습니다.")
        back = room.get("status_before")
        if not back or not str(back).strip() or back == "INSPECTION":
            back = "AVAILABLE"
        cur.execute(
            """
            UPDATE room SET status = %(status)s, status_before = NULL, version = version + 1
             WHERE room_id = %(room_id)s AND status = 'INSPECTION'
            """,
            {"status": back, "room_id": room_id},
        )
        if not changed(cur):
            raise AppError(f"{no} 점검을 끝내지 못했습니다.")
        _log(cur, pid, "ROOM", room_id, "status", "INSPECTION", back)
        return f"{no} 점검을 끝내고 이전 상태({room_status(back)})로 되돌렸습니다."

    if cmd == "unblock_cleaning":
        if room["status"] != "MAINTENANCE":
            raise AppError("판매중지 상태인 객실만 복구할 수 있습니다.")
        task = one(
            cur,
            """
            SELECT * FROM cleaning_task
             WHERE room_id = %(room_id)s AND status <> 'DONE'
             ORDER BY task_id DESC LIMIT 1
            """,
            room_id=room_id,
        )
        if task is None or task.get("status") != "CLEANING":
            raise AppError("진행 중인 청소 업무가 없습니다.")
        cur.execute(
            """
            UPDATE room
               SET status = 'CLEANING', block_reason = NULL, block_until = NULL, version = version + 1
             WHERE room_id = %(room_id)s AND status = 'MAINTENANCE'
            """,
            {"room_id": room_id},
        )
        if not changed(cur):
            raise AppError("판매중지 상태를 변경하지 못했습니다.")
        _log(cur, pid, "ROOM", room_id, "status", "MAINTENANCE", "CLEANING")
        return f"{no} 판매중지를 해제하고 청소 중으로 복구했습니다."

    raise AppError("알 수 없는 메뉴입니다.")


def save_memo(cur, user, room_id, memo) -> str:
    room = one(cur, "SELECT * FROM room WHERE room_id = %(room_id)s", room_id=room_id)
    _own_room(room, user["property_id"])
    text = (memo or "").strip()[:80]
    cur.execute(
        "UPDATE room SET board_memo = %(memo)s WHERE room_id = %(room_id)s",
        {"memo": text or None, "room_id": room_id},
    )
    if not text:
        return f"{room['room_no']}호 메모를 지웠습니다."
    return f"{room['room_no']}호 메모를 붙였습니다."


def _send_mock(cur, property_id, sms_type, phone, content) -> dict:
    size = len((content or "").encode("euc-kr", errors="replace"))
    cur.execute(
        """
        INSERT INTO sms_log (property_id, sms_type, phone, content, msg_kind, result, fail_reason)
        VALUES (%(property_id)s, %(sms_type)s, %(phone)s, %(content)s, %(msg_kind)s, 'MOCK', NULL)
        """,
        {
            "property_id": property_id,
            "sms_type": sms_type,
            "phone": phone,
            "content": content,
            "msg_kind": "LMS" if size > 90 else "SMS",
        },
    )
    return {"result": "MOCK"}


def report(cur, user, memo) -> str:
    prop = _property(cur, user["property_id"])
    owner = one(cur, "SELECT * FROM member WHERE member_id = %(member_id)s", member_id=prop["member_id"])
    rooms = [decorate_room(row) for row in many(cur, BOARD_SQL, property_id=prop["property_id"])]
    free = use = clean = stop = 0
    for room in rooms:
        bucket = _css_bucket(room["css"])
        if bucket == "s-free":
            free += 1
        elif bucket == "s-clean":
            clean += 1
        elif bucket == "s-stop":
            stop += 1
        else:
            use += 1
    lines = [
        f"[{prop['name']}] 현황 보고 {datetime.now().strftime('%m/%d %H:%M')}",
        f"공실 {free} / 이용 {use} / 청소 {clean} / 중지 {stop}",
    ]
    types = many(
        cur,
        "SELECT * FROM room_type WHERE property_id = %(property_id)s ORDER BY sort_order",
        property_id=prop["property_id"],
    )
    for rt in types:
        sample = next((room for room in rooms if room.get("room_type_name") == rt["name"]), None)
        if sample is not None:
            lines.append(f"{rt['name']} 대실 {_won(sample['rent_price'])} / 숙박 {_won(sample['stay_price'])}")
    if memo and memo.strip():
        lines.append("메모: " + memo.strip())
    _send_mock(cur, prop["property_id"], "REPORT", owner["phone"], "\n".join(lines))
    return f"사장님({owner['phone']})께 보고를 프로그램 안에만 기록했습니다."


def settle(cur, user) -> str:
    prop = _property(cur, user["property_id"])
    owner = one(cur, "SELECT * FROM member WHERE member_id = %(member_id)s", member_id=prop["member_id"])
    if owner is None or not (owner.get("phone") or "").strip():
        raise AppError("사업주 번호가 없어 정산 문자를 보낼 수 없습니다.")
    start_hour = clock.day_start(prop)
    day = clock.business_date(datetime.now(), start_hour)
    start = clock.at(day, start_hour, 0)
    end = clock.at(day + timedelta(days=1), start_hour, 0)
    row = one(
        cur,
        """
        SELECT
            (SELECT COALESCE(SUM(rv.total_price), 0) FROM reservation rv
              WHERE rv.property_id = %(property_id)s
                AND COALESCE(rv.checkin_at, rv.start_at) >= %(start)s
                AND COALESCE(rv.checkin_at, rv.start_at) < %(end)s
                AND rv.status IN ('CHECKED_IN', 'CHECKED_OUT')) AS roomSales,
            (SELECT COALESCE(SUM(CASE WHEN ch.channel_type = 'OTA' THEN rv.total_price ELSE rv.deposit END), 0)
               FROM reservation rv JOIN channel ch ON ch.channel_id = rv.channel_id
              WHERE rv.property_id = %(property_id)s
                AND COALESCE(rv.checkin_at, rv.start_at) >= %(start)s
                AND COALESCE(rv.checkin_at, rv.start_at) < %(end)s
                AND rv.status = 'NO_SHOW') AS noshowSales,
            (SELECT COALESCE(SUM(rv.total_price), 0)
               FROM reservation rv JOIN channel ch ON ch.channel_id = rv.channel_id
              WHERE rv.property_id = %(property_id)s
                AND COALESCE(rv.checkin_at, rv.start_at) >= %(start)s
                AND COALESCE(rv.checkin_at, rv.start_at) < %(end)s
                AND rv.status = 'NO_SHOW' AND ch.channel_type = 'OTA') AS noshowOtaSales,
            (SELECT COALESCE(SUM(rv.deposit), 0)
               FROM reservation rv JOIN channel ch ON ch.channel_id = rv.channel_id
              WHERE rv.property_id = %(property_id)s
                AND COALESCE(rv.checkin_at, rv.start_at) >= %(start)s
                AND COALESCE(rv.checkin_at, rv.start_at) < %(end)s
                AND rv.status = 'NO_SHOW' AND ch.channel_type <> 'OTA') AS noshowDeposit,
            (SELECT COALESCE(SUM(p.amount), 0)
               FROM payment p JOIN reservation rv ON rv.reservation_id = p.reservation_id
              WHERE rv.property_id = %(property_id)s
                AND COALESCE(rv.checkin_at, rv.start_at) >= %(start)s
                AND COALESCE(rv.checkin_at, rv.start_at) < %(end)s
                AND rv.status IN ('CHECKED_IN', 'CHECKED_OUT')
                AND p.canceled = 0 AND p.kind <> 'ROOM') AS extraSales,
            (SELECT COALESCE(SUM(p.amount), 0)
               FROM payment p JOIN reservation rv ON rv.reservation_id = p.reservation_id
              WHERE rv.property_id = %(property_id)s
                AND COALESCE(rv.checkin_at, rv.start_at) >= %(start)s
                AND COALESCE(rv.checkin_at, rv.start_at) < %(end)s
                AND rv.status IN ('CHECKED_IN', 'CHECKED_OUT')
                AND p.canceled = 0 AND p.method = 'CASH') AS cashPaid,
            (SELECT COALESCE(SUM(p.amount), 0)
               FROM payment p JOIN reservation rv ON rv.reservation_id = p.reservation_id
              WHERE rv.property_id = %(property_id)s
                AND COALESCE(rv.checkin_at, rv.start_at) >= %(start)s
                AND COALESCE(rv.checkin_at, rv.start_at) < %(end)s
                AND rv.status IN ('CHECKED_IN', 'CHECKED_OUT')
                AND p.canceled = 0 AND p.method = 'CARD') AS cardPaid,
            (SELECT COALESCE(SUM(p.amount), 0)
               FROM payment p JOIN reservation rv ON rv.reservation_id = p.reservation_id
              WHERE rv.property_id = %(property_id)s
                AND COALESCE(rv.checkin_at, rv.start_at) >= %(start)s
                AND COALESCE(rv.checkin_at, rv.start_at) < %(end)s
                AND rv.status IN ('CHECKED_IN', 'CHECKED_OUT')
                AND p.canceled = 0 AND p.method = 'TRANSFER') AS transferPaid,
            (SELECT COALESCE(SUM(p.amount), 0)
               FROM payment p JOIN reservation rv ON rv.reservation_id = p.reservation_id
              WHERE rv.property_id = %(property_id)s
                AND COALESCE(rv.checkin_at, rv.start_at) >= %(start)s
                AND COALESCE(rv.checkin_at, rv.start_at) < %(end)s
                AND rv.status IN ('CHECKED_IN', 'CHECKED_OUT')
                AND p.canceled = 0 AND p.method = 'OTA') AS otaPaid,
            (SELECT COALESCE(SUM(
                    CASE
                        WHEN rv.status = 'NO_SHOW' AND ch.channel_type = 'OTA' AND rv.commission > 0 THEN rv.commission
                        WHEN rv.status = 'NO_SHOW' AND ch.channel_type = 'OTA'
                            THEN ROUND(rv.total_price * rv.fee_rate / 100) + ch.fixed_fee
                        WHEN rv.status = 'NO_SHOW' THEN 0
                        ELSE rv.commission
                    END), 0)
               FROM reservation rv JOIN channel ch ON ch.channel_id = rv.channel_id
              WHERE rv.property_id = %(property_id)s
                AND COALESCE(rv.checkin_at, rv.start_at) >= %(start)s
                AND COALESCE(rv.checkin_at, rv.start_at) < %(end)s
                AND rv.status IN ('CHECKED_IN', 'CHECKED_OUT', 'NO_SHOW')) AS commission,
            (SELECT COALESCE(SUM(
                    CASE
                        WHEN rv.status = 'NO_SHOW' AND rv.commission = 0
                            THEN ROUND(rv.total_price * rv.fee_rate / 100) + ch.fixed_fee
                        ELSE rv.commission
                    END), 0)
               FROM reservation rv JOIN channel ch ON ch.channel_id = rv.channel_id
              WHERE rv.property_id = %(property_id)s
                AND COALESCE(rv.checkin_at, rv.start_at) >= %(start)s
                AND COALESCE(rv.checkin_at, rv.start_at) < %(end)s
                AND rv.status IN ('CHECKED_IN', 'CHECKED_OUT', 'NO_SHOW')
                AND ch.channel_type = 'OTA') AS otaCommission,
            (SELECT COALESCE(SUM(ad_cost_monthly), 0) FROM channel
              WHERE property_id = %(property_id)s AND active = 1) AS adMonthly,
            (SELECT COUNT(*) FROM reservation rv
              WHERE rv.property_id = %(property_id)s
                AND COALESCE(rv.checkin_at, rv.start_at) >= %(start)s
                AND COALESCE(rv.checkin_at, rv.start_at) < %(end)s
                AND rv.status IN ('CHECKED_IN', 'CHECKED_OUT', 'NO_SHOW')) AS soldToday,
            (SELECT COUNT(*) FROM reservation rv
              WHERE rv.property_id = %(property_id)s
                AND rv.status IN ('CHECKED_IN', 'CHECKED_OUT')
                AND rv.checkin_at IS NOT NULL
                AND rv.checkin_at < %(start)s
                AND rv.end_at >= %(end)s
                AND (rv.checkout_at IS NULL OR rv.checkout_at >= %(end)s)) AS stayOver,
            (SELECT COUNT(*) FROM room WHERE property_id = %(property_id)s) AS roomTotal
        """,
        {"property_id": prop["property_id"], "start": start, "end": end},
    )
    room_sales = _num(row, "roomSales")
    extra = _num(row, "extraSales")
    noshow = _num(row, "noshowSales")
    sales = room_sales + extra + noshow
    cash = _num(row, "cashPaid")
    card = _num(row, "cardPaid")
    transfer = _num(row, "transferPaid")
    noshow_deposit = _num(row, "noshowDeposit")
    commission = _num(row, "commission")
    ota_in = _num(row, "otaPaid") + _num(row, "noshowOtaSales") - _num(row, "otaCommission")
    collected = cash + card + transfer + noshow_deposit + ota_in
    net = sales - commission
    diff = net - collected
    ad = int(round(_num(row, "adMonthly") / 30))
    sold = _num(row, "soldToday")
    stay_over = _num(row, "stayOver")
    rooms = _num(row, "roomTotal")
    gone = stay_over + sold
    avg = 0 if sold == 0 else int(round((room_sales + noshow) / sold))

    def won(amount):
        return _won(amount) + "원"

    text = (
        f"[{prop['name']}] {day.strftime('%Y.%m.%d')} 정산내역 (영업일 {start_hour:02d}:00 기준)\n"
        f"{gone}({stay_over}+{sold}) / {rooms} / {_won(avg)}\n"
        "[매출]\n"
        f"객실매출: {won(room_sales)}\n"
        f"기타수입: {won(extra)}\n"
        + (f"노쇼매출: {won(noshow)}\n" if noshow > 0 else "")
        + f"총매출: {won(sales)}\n"
        "[수금]\n"
        f"현금: {won(cash)}\n"
        f"카드: {won(card)}\n"
        f"이체: {won(transfer)}\n"
        + (f"노쇼 예약금: {won(noshow_deposit)}\n" if noshow_deposit > 0 else "")
        + f"OTA 입금 예정(수수료 차감): {won(ota_in)}\n"
        f"수금합계: {won(collected)}\n"
        "[비용]\n"
        f"수수료: {won(commission)}\n"
        f"실정산금액: {won(net)}\n"
        f"(참고) 광고비 1일분: {won(ad)}"
        + (f"\n※ 매출과 수금 차이 {won(diff)} (결제 기록 확인)" if diff != 0 else "")
    )
    _send_mock(cur, prop["property_id"], "SETTLE", owner["phone"], text)
    day_text = day.strftime("%Y.%m.%d")
    return f"{day_text} 정산내역을 사업주({owner['phone']}) 번호로 프로그램 안에만 기록했습니다."


def set_booking_auto(cur, property_id, on: bool):
    cur.execute(
        "UPDATE property SET booking_auto = %(on)s WHERE property_id = %(property_id)s",
        {"on": 1 if on else 0, "property_id": property_id},
    )


def cancel_reservation(cur, user, reservation_id, reason) -> None:
    reservation = _reservation(cur, user["property_id"], reservation_id)
    text = (reason or "").strip() or "고객 요청"
    cur.execute(
        """
        UPDATE reservation
           SET status = 'CANCELED', cancel_reason = %(reason)s, commission = 0, version = version + 1
         WHERE reservation_id = %(reservation_id)s AND status = 'RESERVED'
        """,
        {"reason": text, "reservation_id": reservation_id},
    )
    if not changed(cur):
        raise AppError("입실 전 예약만 취소할 수 있습니다.")
    _log(cur, user["property_id"], "RESERVATION", reservation_id, "status", reservation["status"], "CANCELED")


def _stamp(memo, phrase) -> str:
    text = (memo or "").strip()
    if not text:
        return phrase
    if phrase in text:
        return text
    return text + " · " + phrase


def add_payment(cur, user, reservation_id, kind, method, amount, memo, nights, hours) -> None:
    reservation = _reservation(cur, user["property_id"], reservation_id)
    if amount is None or int(amount) <= 0:
        raise AppError("결제 금액을 입력해 주세요.")
    phrase = None
    if kind == "EXTEND":
        if reservation.get("status") != "CHECKED_IN":
            raise AppError("입실 중인 예약만 시간을 연장할 수 있습니다.")
        if reservation.get("end_at") is None:
            raise AppError("퇴실 예정 시각이 없습니다.")
        span = 1 if hours is None else int(hours)
        if span < 1 or span > 12:
            raise AppError("연장 시간은 1시간에서 12시간까지입니다.")
        minutes = span * 60
        new_end = reservation["end_at"] + timedelta(minutes=minutes)
        prop = _property(cur, user["property_id"])
        _check_extend(prop, reservation, new_end)
        if reservation.get("room_id") is not None:
            if _overlap(cur, reservation["room_id"], reservation["end_at"], new_end, prop.get("clean_minutes"), reservation["reservation_id"]):
                raise AppError("연장하려는 시간에 다른 예약이 있습니다.")
        cur.execute(
            """
            UPDATE reservation
               SET end_at = end_at + INTERVAL %(minutes)s MINUTE,
                   extended_min = extended_min + %(minutes)s,
                   version = version + 1
             WHERE reservation_id = %(reservation_id)s AND status = 'CHECKED_IN'
            """,
            {"minutes": minutes, "reservation_id": reservation_id},
        )
        if not changed(cur):
            raise AppError("입실 중인 예약만 시간을 연장할 수 있습니다.")
        _log(cur, user["property_id"], "RESERVATION", reservation_id, "end_at", reservation["end_at"], new_end)
        phrase = f"{span}시간 연장"
    elif kind == "STAY_EXTEND":
        if reservation.get("stay_type") not in ("STAY", "CONSECUTIVE"):
            raise AppError("숙박 연장은 숙박·연박 예약만 가능합니다. 대실은 시간연장을 사용하세요.")
        if reservation.get("status") not in ("CHECKED_IN", "RESERVED"):
            raise AppError("이용 중이거나 입실 전인 예약만 숙박 연장할 수 있습니다.")
        if reservation.get("end_at") is None:
            raise AppError("퇴실 예정 시각이 없습니다.")
        days = 1 if nights is None else int(nights)
        if days < 1 or days > 14:
            raise AppError("연장 일수는 1일에서 14일까지입니다.")
        new_end = reservation["end_at"] + timedelta(days=days)
        if reservation.get("room_id") is not None:
            prop = _property(cur, user["property_id"])
            if _overlap(cur, reservation["room_id"], reservation["end_at"], new_end, prop.get("clean_minutes"), reservation["reservation_id"]):
                raise AppError("연장하려는 기간에 다른 예약이 있습니다.")
        total_nights = max(1, (new_end.date() - reservation["start_at"].date()).days)
        stay = "CONSECUTIVE" if total_nights >= 2 else reservation["stay_type"]
        cur.execute(
            """
            UPDATE reservation
               SET end_at = end_at + INTERVAL %(days)s DAY, stay_type = %(stay)s, version = version + 1
             WHERE reservation_id = %(reservation_id)s
               AND status IN ('RESERVED', 'CHECKED_IN')
               AND version = %(version)s
            """,
            {"days": days, "stay": stay, "reservation_id": reservation_id, "version": reservation["version"]},
        )
        if not changed(cur):
            raise AppError("다른 화면에서 먼저 수정되었습니다. 새로고침 후 다시 시도해 주세요.")
        _log(cur, user["property_id"], "RESERVATION", reservation_id, "end_at", reservation["end_at"], new_end)
        if reservation.get("status") == "CHECKED_IN" and reservation.get("room_id") and stay == "CONSECUTIVE":
            room = one(cur, "SELECT * FROM room WHERE room_id = %(room_id)s", room_id=reservation["room_id"])
            if room is not None and room.get("status") == "CHECKED_IN_STAY":
                _change_room(cur, user["property_id"], room, "CHECKED_IN_CONSECUTIVE")
        phrase = f"{days}박 연장"
    pay_id = _insert_payment(cur, reservation_id, method or "CARD", kind or "ETC", amount, _stamp(memo, phrase) if phrase else (memo or None))
    _log(cur, user["property_id"], "PAYMENT", pay_id, "amount", None, int(amount))


def _extension_minutes(memo):
    text = memo or ""
    hours = re.search(r"(\d+)\s*시간\s*연장", text)
    if hours:
        return int(hours.group(1)) * 60
    minutes = re.search(r"(\d+)\s*분\s*연장", text)
    if minutes:
        return int(minutes.group(1))
    return None


def _extension_days(memo) -> int:
    found = re.search(r"(\d+)\s*박\s*연장", memo or "")
    if not found:
        raise AppError("숙박 연장 일수를 찾지 못해 기간을 되돌리지 못했습니다.")
    return int(found.group(1))


def cancel_payment(cur, user, reservation_id, payment_id) -> str:
    reservation = _reservation(cur, user["property_id"], reservation_id)
    pay = one(cur, "SELECT * FROM payment WHERE payment_id = %(payment_id)s", payment_id=payment_id)
    if pay is None or int(pay["reservation_id"]) != int(reservation_id):
        raise AppError("결제를 찾을 수 없습니다.")
    if pay.get("canceled"):
        raise AppError("이미 취소된 결제입니다.")
    shortened = False
    if pay.get("kind") == "EXTEND":
        minutes = _extension_minutes(pay.get("memo"))
        if minutes is not None:
            new_end = reservation["end_at"] - timedelta(minutes=minutes)
            if reservation.get("end_at") is None or reservation.get("start_at") is None:
                raise AppError("퇴실 예정 시각이 없습니다.")
            if new_end <= reservation["start_at"]:
                raise AppError("연장 시간을 되돌리면 입실 시각보다 빨라집니다.")
            cur.execute(
                """
                UPDATE reservation
                   SET end_at = end_at - INTERVAL %(minutes)s MINUTE,
                       extended_min = GREATEST(0, extended_min - %(minutes)s),
                       version = version + 1
                 WHERE reservation_id = %(reservation_id)s
                   AND status IN ('RESERVED', 'CHECKED_IN', 'CHECKED_OUT')
                   AND version = %(version)s
                   AND end_at - INTERVAL %(minutes)s MINUTE > start_at
                """,
                {"minutes": minutes, "reservation_id": reservation_id, "version": reservation["version"]},
            )
            if not changed(cur):
                raise AppError("다른 화면에서 먼저 수정되었습니다. 새로고침 후 다시 시도해 주세요.")
            _log(cur, user["property_id"], "RESERVATION", reservation_id, "end_at", reservation["end_at"], new_end)
            shortened = True
    elif pay.get("kind") == "STAY_EXTEND":
        days = _extension_days(pay.get("memo"))
        if reservation.get("end_at") is None or reservation.get("start_at") is None:
            raise AppError("퇴실 예정 시각이 없습니다.")
        new_end = reservation["end_at"] - timedelta(days=days)
        if new_end <= reservation["start_at"]:
            raise AppError("연장 기간을 되돌리면 입실 시각보다 빨라집니다.")
        total_nights = max(1, (new_end.date() - reservation["start_at"].date()).days)
        stay = "CONSECUTIVE" if total_nights >= 2 else "STAY"
        cur.execute(
            """
            UPDATE reservation
               SET end_at = end_at - INTERVAL %(days)s DAY, stay_type = %(stay)s, version = version + 1
             WHERE reservation_id = %(reservation_id)s
               AND status IN ('RESERVED', 'CHECKED_IN', 'CHECKED_OUT')
               AND version = %(version)s
               AND end_at - INTERVAL %(days)s DAY > start_at
            """,
            {"days": days, "stay": stay, "reservation_id": reservation_id, "version": reservation["version"]},
        )
        if not changed(cur):
            raise AppError("다른 화면에서 먼저 수정되었습니다. 새로고침 후 다시 시도해 주세요.")
        _log(cur, user["property_id"], "RESERVATION", reservation_id, "end_at", reservation["end_at"], new_end)
        if reservation.get("status") == "CHECKED_IN" and reservation.get("room_id") and stay == "STAY":
            room = one(cur, "SELECT * FROM room WHERE room_id = %(room_id)s", room_id=reservation["room_id"])
            if room is not None and room.get("status") == "CHECKED_IN_CONSECUTIVE":
                _change_room(cur, user["property_id"], room, "CHECKED_IN_STAY")
        shortened = True
    cur.execute(
        "UPDATE payment SET canceled = 1, canceled_at = NOW() WHERE payment_id = %(payment_id)s AND canceled = 0",
        {"payment_id": payment_id},
    )
    if not changed(cur):
        raise AppError("이미 취소된 결제입니다.")
    _log(cur, user["property_id"], "PAYMENT", payment_id, "canceled", 0, 1)
    if shortened:
        return "결제를 취소하고 연장 기간을 되돌렸습니다."
    return "결제를 취소했습니다."


def card(cur, user, room_id) -> dict:
    room = one(
        cur,
        """
        SELECT r.*, rt.name AS room_type_name
          FROM room r JOIN room_type rt ON rt.room_type_id = r.room_type_id
         WHERE r.room_id = %(room_id)s
        """,
        room_id=room_id,
    )
    if room is None or int(room["property_id"]) != int(user["property_id"]):
        return {"missing": True}
    tile = next((item for item in (decorate_room(row) for row in many(cur, BOARD_SQL, property_id=user["property_id"])) if int(item["room_id"]) == int(room_id)), None)
    data = {"missing": False, "b": tile}
    if tile and tile.get("res_id"):
        reservation = _reservation(cur, user["property_id"], tile["res_id"])
        paid = int(reservation.get("paid_amount") or 0)
        total = int(reservation.get("total_price") or 0)
        unpaid = 0 if reservation.get("channel_type") == "OTA" else max(0, total - paid)
        nights = 0
        if reservation.get("start_at") and reservation.get("end_at"):
            nights = max((reservation["end_at"].date() - reservation["start_at"].date()).days, 1)
        data["r"] = {
            **reservation,
            "stay_label": stay_type(reservation.get("stay_type")),
            "start_at_text": clock.fmt_dt(reservation.get("start_at")),
            "end_at_text": clock.fmt_dt(reservation.get("end_at")),
            "checkin_at_text": clock.fmt_dt(reservation.get("checkin_at")),
            "checkout_at_text": clock.fmt_dt(reservation.get("checkout_at")),
            "nights": nights,
            "unpaid": unpaid,
        }
        data["payments"] = [
            {
                **pay,
                "paid_at_text": clock.fmt_dt(pay.get("paid_at")),
                "kind_label": pay_kind(pay.get("kind")),
                "canceled": bool(pay.get("canceled")),
            }
            for pay in many(
                cur,
                "SELECT * FROM payment WHERE reservation_id = %(reservation_id)s ORDER BY paid_at",
                reservation_id=reservation["reservation_id"],
            )
        ]
        data["logs"] = many(
            cur,
            """
            SELECT * FROM change_log
             WHERE property_id = %(property_id)s AND target_type = 'RESERVATION' AND target_id = %(target_id)s
             ORDER BY changed_at DESC, log_id DESC
             LIMIT 6
            """,
            property_id=user["property_id"],
            target_id=reservation["reservation_id"],
        )
        for log in data["logs"]:
            log["changed_at_text"] = clock.fmt_dt(log.get("changed_at"))
    return data
