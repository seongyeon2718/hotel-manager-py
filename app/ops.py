"""현황판 밖 화면이 쓰는 조회·저장. SQL은 자바 MyBatis와 같은 테이블을 본다."""

from datetime import datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP

import bcrypt

from app.codes import pay_kind, room_status, stay_type
from app.db import AppError, changed, many, one, scalar

RES_BASE = """
SELECT rv.*, rm.room_no, rt.name AS room_type_name, ch.name AS channel_name, ch.channel_type, ch.fee_rate AS channel_fee,
       ch.fixed_fee,
       (SELECT COALESCE(SUM(p.amount), 0) FROM payment p
         WHERE p.reservation_id = rv.reservation_id AND p.kind = 'ROOM' AND p.canceled = 0) AS paid_amount
  FROM reservation rv
  JOIN room_type rt ON rt.room_type_id = rv.room_type_id
  JOIN channel ch ON ch.channel_id = rv.channel_id
  LEFT JOIN room rm ON rm.room_id = rv.room_id
"""


def as_time(value):
    if isinstance(value, timedelta):
        return (datetime.min + value).time()
    if isinstance(value, datetime):
        return value.time()
    return value or time(15, 0)


def current_price(cur, room_type, day, stay):
    row = one(
        cur,
        """
        SELECT price FROM daily_price
         WHERE room_type_id = %(room_type_id)s AND target_date = %(day)s AND stay_type = %(stay)s
        """,
        room_type_id=room_type["room_type_id"],
        day=day,
        stay=stay,
    )
    if row:
        return int(row["price"])
    if stay == "EXTEND":
        return int(room_type.get("extend_price") or 0)
    if stay == "RENT":
        return int(room_type.get("rent_price") or 0)
    return int(room_type.get("stay_price") or 0)


def is_stopped(cur, room_type_id, day, stay) -> bool:
    return int(scalar(
        cur,
        """
        SELECT COUNT(*) FROM sale_stop
         WHERE room_type_id = %(room_type_id)s AND stay_type = %(stay)s AND target_date = %(day)s
        """,
        room_type_id=room_type_id,
        stay=stay,
        day=day,
    ) or 0) > 0


def _overlap(cur, room_id, start_at, end_at, clean_minutes) -> int:
    return int(scalar(
        cur,
        """
        SELECT COUNT(*) FROM reservation
         WHERE room_id = %(room_id)s
           AND status IN ('RESERVED', 'CHECKED_IN')
           AND %(start_at)s < end_at + INTERVAL %(clean)s MINUTE
           AND %(end_at)s + INTERVAL %(clean)s MINUTE > start_at
        """,
        room_id=room_id,
        start_at=start_at,
        end_at=end_at,
        clean=int(clean_minutes or 0),
    ) or 0)


def search_reservations(cur, property_id, keyword=""):
    sql = RES_BASE + """
     WHERE rv.property_id = %(property_id)s
       AND rv.start_at >= CURDATE() - INTERVAL 14 DAY
    """
    params = {"property_id": property_id}
    if keyword.strip():
        sql += """
           AND (rv.guest_name LIKE %(kw)s OR rv.guest_phone LIKE %(kw)s OR rv.ota_no LIKE %(kw)s OR rm.room_no LIKE %(kw)s)
        """
        params["kw"] = f"%{keyword.strip()}%"
    sql += " ORDER BY rv.start_at DESC LIMIT 300"
    rows = many(cur, sql, **params)
    for row in rows:
        row["stay_label"] = stay_type(row.get("stay_type"))
        row["status_label"] = {
            "RESERVED": "예약",
            "CHECKED_IN": "입실",
            "CHECKED_OUT": "퇴실",
            "CANCELED": "취소",
            "NO_SHOW": "노쇼",
        }.get(row.get("status"), row.get("status"))
    return rows


def _rent_span(prop, day, clock):
    open_h = int(prop.get("rent_open_hour") or 10)
    close_h = int(prop.get("rent_close_hour") or 22)
    hours = int(prop.get("rent_hours") or 4)
    start = datetime.combine(day, clock.replace(second=0, microsecond=0))
    open_at = datetime.combine(day, time(0, 0)) + timedelta(hours=open_h)
    close_at = datetime.combine(day, time(0, 0)) + timedelta(hours=close_h)
    if start < open_at or start >= close_at:
        raise AppError(f"대실은 {open_h}시부터 {close_h}시까지 받을 수 있습니다.")
    end = start + timedelta(hours=hours)
    if end > close_at:
        end = close_at
    return start, end


def create_reservation(cur, user, form):
    prop = one(cur, "SELECT * FROM property WHERE property_id = %(property_id)s", property_id=user["property_id"])
    room_type = one(cur, "SELECT * FROM room_type WHERE room_type_id = %(id)s", id=form["room_type_id"])
    channel = one(cur, "SELECT * FROM channel WHERE channel_id = %(id)s", id=form["channel_id"])
    if room_type is None or int(room_type["property_id"]) != int(prop["property_id"]):
        raise AppError("객실 타입을 선택해 주세요.")
    if channel is None or int(channel["property_id"]) != int(prop["property_id"]):
        raise AppError("예약 채널을 선택해 주세요.")
    if not (form.get("guest_name") or "").strip() or not (form.get("guest_phone") or "").strip():
        raise AppError("예약자 이름과 연락처를 입력해 주세요.")
    stay = form["stay_type"]
    day = form["date"]
    if stay == "RENT":
        if is_stopped(cur, room_type["room_type_id"], day, "RENT"):
            raise AppError("그날 대실은 판매 마감입니다.")
        start, end = _rent_span(prop, day, form["clock"])
        price = current_price(cur, room_type, day, "RENT")
    else:
        nights = int(form.get("nights") or 1)
        if stay == "STAY" and nights > 1:
            stay = "CONSECUTIVE"
        if stay == "CONSECUTIVE" and nights < 2:
            nights = 2
        if nights < 1:
            nights = 1
        start = datetime.combine(day, as_time(prop.get("checkin_time")))
        end = datetime.combine(day + timedelta(days=nights), as_time(prop.get("checkout_time")))
        price = sum(current_price(cur, room_type, day + timedelta(days=i), "STAY") for i in range(nights))
    total = int(form["total_price"]) if form.get("total_price") else price
    if total <= 0:
        total = price
    deposit = int(form.get("deposit") or 0)
    if deposit < 0 or deposit > total:
        raise AppError("예약금은 0원 이상, 예약 금액 이하로 입력해 주세요.")
    room_id = form.get("room_id")
    if room_id:
        room = one(cur, "SELECT * FROM room WHERE room_id = %(id)s FOR UPDATE", id=room_id)
        if room is None or int(room["room_type_id"]) != int(room_type["room_type_id"]):
            raise AppError("선택한 객실이 객실 타입과 맞지 않습니다.")
        if room["status"] == "MAINTENANCE":
            raise AppError(f"{room['room_no']}호는 판매중지 상태입니다.")
        if room["status"] == "INSPECTION":
            raise AppError(f"{room['room_no']}호는 점검 중입니다.")
        if _overlap(cur, room_id, start, end, prop.get("clean_minutes")):
            raise AppError(f"{room['room_no']}호는 그 시간에 다른 예약이 있습니다.")
    fee = Decimal(str(channel.get("fee_rate") or 0))
    commission = int((Decimal(total) * fee / Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)) + int(channel.get("fixed_fee") or 0)
    cur.execute(
        """
        INSERT INTO reservation (property_id, room_type_id, room_id, channel_id, guest_name, guest_phone, guest_count,
                                 stay_type, start_at, end_at, total_price, fee_rate, commission, deposit, request_memo, is_sim)
        VALUES (%(property_id)s, %(room_type_id)s, %(room_id)s, %(channel_id)s, %(guest_name)s, %(guest_phone)s, %(guest_count)s,
                %(stay_type)s, %(start_at)s, %(end_at)s, %(total_price)s, %(fee_rate)s, %(commission)s, %(deposit)s, %(memo)s, 0)
        """,
        {
            "property_id": prop["property_id"],
            "room_type_id": room_type["room_type_id"],
            "room_id": room_id,
            "channel_id": channel["channel_id"],
            "guest_name": form["guest_name"].strip(),
            "guest_phone": form["guest_phone"].strip(),
            "guest_count": int(form.get("guest_count") or 2),
            "stay_type": stay,
            "start_at": start,
            "end_at": end,
            "total_price": total,
            "fee_rate": fee,
            "commission": commission,
            "deposit": deposit,
            "memo": (form.get("memo") or "").strip() or None,
        },
    )
    cur.execute(
        """
        INSERT INTO change_log (property_id, target_type, target_id, field_name, before_value, after_value)
        VALUES (%(property_id)s, 'RESERVATION', %(target_id)s, 'status', NULL, 'RESERVED')
        """,
        {"property_id": prop["property_id"], "target_id": cur.lastrowid},
    )
    return f"{form['guest_name'].strip()} 님 예약을 등록했습니다."


def cleaning_tasks(cur, property_id):
    rows = many(
        cur,
        """
        SELECT t.*, r.room_no, r.status AS room_status, rt.name AS room_type_name, rv.stay_type
          FROM cleaning_task t
          JOIN room r ON r.room_id = t.room_id
          JOIN room_type rt ON rt.room_type_id = r.room_type_id
          LEFT JOIN reservation rv ON rv.reservation_id = t.reservation_id
         WHERE r.property_id = %(property_id)s
           AND (t.status <> 'DONE' OR t.done_at >= CURDATE())
         ORDER BY FIELD(t.status, 'WAITING', 'CLEANING', 'DONE'), t.created_at
        """,
        property_id=property_id,
    )
    labels = {"WAITING": "대기", "CLEANING": "청소 중", "INSPECTION": "점검", "DONE": "완료", "CHECKOUT": "퇴실 청소", "MIDSTAY": "객실 청소"}
    for row in rows:
        row["status_label"] = labels.get(row.get("status"), row.get("status"))
        row["type_label"] = labels.get(row.get("task_type"), row.get("task_type"))
        row["room_status_label"] = room_status(row.get("room_status"))
    return rows


def pending_prices(cur, property_id):
    rows = many(
        cur,
        """
        SELECT pr.*, rt.name AS room_type_name
          FROM price_recommendation pr
          JOIN room_type rt ON rt.room_type_id = pr.room_type_id
         WHERE rt.property_id = %(property_id)s AND pr.status = 'PENDING' AND pr.target_date >= CURDATE()
         ORDER BY pr.target_date, rt.sort_order
        """,
        property_id=property_id,
    )
    for row in rows:
        row["stay_label"] = stay_type(row.get("stay_type"))
    return rows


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
            "before": None if before is None else str(before),
            "after": None if after is None else str(after),
        },
    )


def _change_price(cur, user, room_type, day, stay, price, source):
    before = current_price(cur, room_type, day, stay)
    cur.execute(
        """
        INSERT INTO daily_price (room_type_id, target_date, stay_type, price, source)
        VALUES (%(room_type_id)s, %(day)s, %(stay)s, %(price)s, %(source)s)
        ON DUPLICATE KEY UPDATE price = VALUES(price), source = VALUES(source), version = version + 1
        """,
        {"room_type_id": room_type["room_type_id"], "day": day, "stay": stay, "price": int(price), "source": source},
    )
    label = f"{room_type['name']} {stay_type(stay)} {day} 판매가"
    _log(cur, user["property_id"], "PRICE", room_type["room_type_id"], label, before, int(price))
    prop = one(cur, "SELECT * FROM property WHERE property_id = %(id)s", id=user["property_id"])
    rate = 0 if before == 0 else abs(int(price) - before) * 100 / before
    alert = float(prop.get("alert_rate") or 0)
    if rate >= alert:
        owner = one(cur, "SELECT * FROM member WHERE member_id = %(id)s", id=prop["member_id"])
        sign = "+" if int(price) > before else "-"
        content = f"[{prop['name']}] 가격 변동 알림\n{label}\n{before:,}원 → {int(price):,}원 ({sign}{round(rate)}%)"
        size = len(content.encode("euc-kr", errors="replace"))
        cur.execute(
            """
            INSERT INTO sms_log (property_id, sms_type, phone, content, msg_kind, result)
            VALUES (%(property_id)s, 'PRICE_ALERT', %(phone)s, %(content)s, %(kind)s, 'MOCK')
            """,
            {
                "property_id": prop["property_id"],
                "phone": owner["phone"],
                "content": content,
                "kind": "LMS" if size > 90 else "SMS",
            },
        )
    return before


def apply_price(cur, user, rec_id) -> str:
    rec = one(
        cur,
        """
        SELECT pr.*, rt.name AS room_type_name, rt.property_id
          FROM price_recommendation pr
          JOIN room_type rt ON rt.room_type_id = pr.room_type_id
         WHERE pr.rec_id = %(rec_id)s
        """,
        rec_id=rec_id,
    )
    if rec is None or int(rec["property_id"]) != int(user["property_id"]):
        raise AppError("추천을 찾을 수 없습니다.")
    cur.execute(
        "UPDATE price_recommendation SET status = 'APPLIED', decided_at = NOW() WHERE rec_id = %(rec_id)s AND status = 'PENDING'",
        {"rec_id": rec_id},
    )
    if not changed(cur):
        raise AppError("이미 처리된 추천입니다.")
    room_type = one(cur, "SELECT * FROM room_type WHERE room_type_id = %(id)s", id=rec["room_type_id"])
    _change_price(cur, user, room_type, rec["target_date"], rec["stay_type"], rec["suggested_price"], "RECOMMEND")
    return f"{rec['room_type_name']} {stay_type(rec['stay_type'])} {rec['target_date']} 판매가를 {int(rec['suggested_price']):,}원으로 바꿨습니다."


def ignore_price(cur, user, rec_id) -> str:
    rec = one(
        cur,
        """
        SELECT pr.rec_id, rt.property_id FROM price_recommendation pr
          JOIN room_type rt ON rt.room_type_id = pr.room_type_id
         WHERE pr.rec_id = %(rec_id)s
        """,
        rec_id=rec_id,
    )
    if rec is None or int(rec["property_id"]) != int(user["property_id"]):
        raise AppError("추천을 찾을 수 없습니다.")
    cur.execute(
        "UPDATE price_recommendation SET status = 'IGNORED', decided_at = NOW() WHERE rec_id = %(rec_id)s AND status = 'PENDING'",
        {"rec_id": rec_id},
    )
    if not changed(cur):
        raise AppError("이미 처리된 추천입니다.")
    return "추천을 무시했습니다."


def price_sheet(cur, property_id, stay, start, days=7):
    types = room_types(cur, property_id)
    grid = []
    for room_type in types:
        cells = []
        for offset in range(days):
            day = start + timedelta(days=offset)
            cells.append({"date": day, "price": current_price(cur, room_type, day, stay), "stopped": is_stopped(cur, room_type["room_type_id"], day, stay)})
        grid.append({"room_type": room_type, "cells": cells})
    return grid


def save_price_sheet(cur, user, stay, changes) -> str:
    if stay not in ("RENT", "STAY", "EXTEND"):
        raise AppError("요금 종류를 선택해 주세요.")
    saved = 0
    for room_type_id, day, price in changes:
        room_type = one(cur, "SELECT * FROM room_type WHERE room_type_id = %(id)s", id=room_type_id)
        if room_type is None or int(room_type["property_id"]) != int(user["property_id"]):
            raise AppError("객실 타입을 찾을 수 없습니다.")
        if int(price) <= 0:
            raise AppError("가격을 확인해 주세요.")
        before = current_price(cur, room_type, day, stay)
        if before == int(price):
            continue
        _change_price(cur, user, room_type, day, stay, int(price), "MANUAL")
        saved += 1
    if saved == 0:
        return "바뀐 가격이 없습니다."
    return f"판매가 {saved}건을 저장했습니다."


def manual_price(cur, user, room_type_id, day, stay, price) -> str:
    room_type = one(cur, "SELECT * FROM room_type WHERE room_type_id = %(id)s", id=room_type_id)
    if room_type is None or int(room_type["property_id"]) != int(user["property_id"]):
        raise AppError("객실 타입을 찾을 수 없습니다.")
    if int(price) <= 0:
        raise AppError("가격을 확인해 주세요.")
    if stay not in ("RENT", "STAY", "EXTEND"):
        raise AppError("요금 종류를 선택해 주세요.")
    _change_price(cur, user, room_type, day, stay, int(price), "MANUAL")
    return "판매가를 변경했습니다."


def sales_summary(cur, property_id, start, end, group_by):
    if group_by == "channel":
        label = "ch.name"
        order = "ORDER BY sales DESC"
    elif group_by == "type":
        label = "rt.name"
        order = "ORDER BY sales DESC"
    else:
        label = "DATE_FORMAT(COALESCE(rv.checkin_at, rv.start_at) - INTERVAL pr.biz_day_start_hour HOUR, '%%m/%%d')"
        order = "ORDER BY MIN(COALESCE(rv.checkin_at, rv.start_at))"
    return many(
        cur,
        f"""
        SELECT {label} AS label, COUNT(*) AS cnt,
               SUM(CASE WHEN rv.status = 'NO_SHOW'
                        THEN (CASE WHEN ch.channel_type = 'OTA' THEN rv.total_price ELSE rv.deposit END)
                        ELSE rv.total_price END) AS sales,
               SUM(CASE WHEN rv.status = 'NO_SHOW' AND ch.channel_type <> 'OTA' THEN 0 ELSE rv.commission END) AS commission,
               SUM(COALESCE(px.extra, 0)) AS extra
          FROM reservation rv
          JOIN property pr ON pr.property_id = rv.property_id
          JOIN channel ch ON ch.channel_id = rv.channel_id
          JOIN room_type rt ON rt.room_type_id = rv.room_type_id
          LEFT JOIN (SELECT reservation_id, SUM(amount) AS extra FROM payment
                      WHERE canceled = 0 AND kind <> 'ROOM' GROUP BY reservation_id) px
                 ON px.reservation_id = rv.reservation_id
         WHERE rv.property_id = %(property_id)s
           AND rv.status <> 'CANCELED' AND rv.is_sim = 0
           AND COALESCE(rv.checkin_at, rv.start_at) >= %(start)s + INTERVAL pr.biz_day_start_hour HOUR
           AND COALESCE(rv.checkin_at, rv.start_at) < %(end)s + INTERVAL 1 DAY + INTERVAL pr.biz_day_start_hour HOUR
         GROUP BY label
         {order}
        """,
        property_id=property_id,
        start=start,
        end=end,
    )


def messages(cur, property_id):
    sms = many(cur, "SELECT * FROM sms_log WHERE property_id = %(id)s ORDER BY sent_at DESC LIMIT 100", id=property_id)
    notes = many(cur, "SELECT * FROM notification WHERE property_id = %(id)s ORDER BY created_at DESC LIMIT 100", id=property_id)
    return sms, notes


def read_messages(cur, property_id):
    cur.execute("UPDATE notification SET read_at = NOW() WHERE property_id = %(id)s AND read_at IS NULL", {"id": property_id})
    return "알림을 모두 읽음으로 표시했습니다."


def change_logs(cur, property_id):
    return many(
        cur,
        """
        SELECT * FROM change_log WHERE property_id = %(id)s
         ORDER BY changed_at DESC, log_id DESC LIMIT 300
        """,
        id=property_id,
    )


def handovers(cur, property_id):
    return many(cur, "SELECT * FROM handover WHERE property_id = %(id)s ORDER BY created_at DESC LIMIT 50", id=property_id)


def add_handover(cur, user, content) -> str:
    text = (content or "").strip()
    if not text:
        raise AppError("인수인계 내용을 입력해 주세요.")
    cur.execute(
        """
        INSERT INTO handover (property_id, writer_name, content)
        VALUES (%(property_id)s, %(name)s, %(content)s)
        """,
        {"property_id": user["property_id"], "name": user["name"], "content": text},
    )
    return "인수인계를 남겼습니다."


def confirm_handover(cur, user, handover_id) -> str:
    cur.execute(
        """
        UPDATE handover SET confirmed_name = %(name)s, confirmed_at = NOW()
         WHERE handover_id = %(id)s AND property_id = %(property_id)s AND confirmed_at IS NULL
        """,
        {"name": user["name"], "id": handover_id, "property_id": user["property_id"]},
    )
    if not changed(cur):
        raise AppError("이미 확인했거나 찾을 수 없는 인수인계입니다.")
    return "인수인계를 확인했습니다."


def property_of(cur, property_id):
    return one(cur, "SELECT * FROM property WHERE property_id = %(id)s", id=property_id)


def save_settings(cur, user, form) -> str:
    hour = int(form["biz_day_start_hour"])
    if hour < 0 or hour > 12:
        raise AppError("영업일 마감시각은 0시부터 12시 사이로 입력해 주세요.")
    cur.execute(
        """
        UPDATE property
           SET name = %(name)s, phone = %(phone)s, rent_hours = %(rent_hours)s,
               rent_open_hour = %(rent_open_hour)s, rent_close_hour = %(rent_close_hour)s,
               biz_day_start_hour = %(biz_day_start_hour)s,
               checkin_time = %(checkin_time)s, checkout_time = %(checkout_time)s,
               extend_unit_min = %(extend_unit_min)s, clean_minutes = %(clean_minutes)s,
               noshow_hours = %(noshow_hours)s, alert_rate = %(alert_rate)s
         WHERE property_id = %(property_id)s
        """,
        {**form, "property_id": user["property_id"]},
    )
    user["property_name"] = form["name"]
    _log(cur, user["property_id"], "SETTING", user["property_id"], "property", None, "운영 설정 저장")
    return "운영 설정을 저장했습니다."


def add_room_type(cur, user, form) -> str:
    name = (form.get("name") or "").strip()
    if not name:
        raise AppError("객실 타입명을 입력해 주세요.")
    cur.execute(
        """
        INSERT INTO room_type (property_id, name, rent_price, stay_price, extend_price, capacity, min_price, max_price)
        VALUES (%(property_id)s, %(name)s, %(rent_price)s, %(stay_price)s, %(extend_price)s, %(capacity)s, %(min_price)s, %(max_price)s)
        """,
        {
            "property_id": user["property_id"],
            "name": name,
            "rent_price": int(form["rent_price"]),
            "stay_price": int(form["stay_price"]),
            "extend_price": int(form.get("extend_price") or 10000),
            "capacity": int(form.get("capacity") or 2),
            "min_price": int(form["min_price"]),
            "max_price": int(form["max_price"]),
        },
    )
    return f"{name} 타입을 등록했습니다."


def _own_type(cur, user, room_type_id):
    room_type = one(cur, "SELECT * FROM room_type WHERE room_type_id = %(id)s", id=room_type_id)
    if room_type is None or int(room_type["property_id"]) != int(user["property_id"]):
        raise AppError("객실 타입을 찾을 수 없습니다.")
    return room_type


def _own_room_row(cur, user, room_id):
    room = one(cur, "SELECT * FROM room WHERE room_id = %(id)s", id=room_id)
    if room is None or int(room["property_id"]) != int(user["property_id"]):
        raise AppError("객실을 찾을 수 없습니다.")
    return room


def add_room(cur, user, room_type_id, floor, room_no) -> str:
    number = (room_no or "").strip()
    if not number:
        raise AppError("객실 번호를 입력해 주세요.")
    if len(number) > 10:
        raise AppError("객실 번호는 10자 이내로 입력해 주세요.")
    level = int(floor)
    if level < 1:
        raise AppError("층은 1 이상으로 입력해 주세요.")
    _own_type(cur, user, room_type_id)
    taken = one(
        cur,
        "SELECT room_id FROM room WHERE property_id = %(pid)s AND room_no = %(no)s",
        pid=user["property_id"],
        no=number,
    )
    if taken:
        raise AppError("이미 등록된 객실 번호입니다.")
    cur.execute(
        """
        INSERT INTO room (property_id, room_type_id, floor, room_no)
        VALUES (%(property_id)s, %(room_type_id)s, %(floor)s, %(room_no)s)
        """,
        {"property_id": user["property_id"], "room_type_id": room_type_id, "floor": level, "room_no": number},
    )
    return f"{number}호를 등록했습니다."


def update_room(cur, user, room_id, room_type_id, floor, room_no) -> str:
    room = _own_room_row(cur, user, room_id)
    number = (room_no or "").strip()
    if not number:
        raise AppError("객실 번호를 입력해 주세요.")
    if len(number) > 10:
        raise AppError("객실 번호는 10자 이내로 입력해 주세요.")
    level = int(floor)
    if level < 1:
        raise AppError("층은 1 이상으로 입력해 주세요.")
    _own_type(cur, user, room_type_id)
    taken = one(
        cur,
        "SELECT room_id FROM room WHERE property_id = %(pid)s AND room_no = %(no)s",
        pid=user["property_id"],
        no=number,
    )
    if taken and int(taken["room_id"]) != int(room["room_id"]):
        raise AppError("이미 등록된 객실 번호입니다.")
    cur.execute(
        """
        UPDATE room
           SET room_no = %(room_no)s, floor = %(floor)s, room_type_id = %(room_type_id)s, version = version + 1
         WHERE room_id = %(room_id)s AND property_id = %(property_id)s
        """,
        {
            "room_no": number,
            "floor": level,
            "room_type_id": room_type_id,
            "room_id": room_id,
            "property_id": user["property_id"],
        },
    )
    if not changed(cur):
        raise AppError("객실 정보 수정에 실패했습니다.")
    _log(cur, user["property_id"], "SETTING", room_id, "room", None, f"객실 정보 수정: {number}")
    return f"{number}호 정보를 수정했습니다."


def delete_room(cur, user, room_id) -> str:
    room = _own_room_row(cur, user, room_id)
    refs = int(scalar(
        cur,
        """
        SELECT (SELECT COUNT(*) FROM reservation WHERE room_id = %(id)s)
             + (SELECT COUNT(*) FROM cleaning_task WHERE room_id = %(id)s)
        """,
        id=room_id,
    ) or 0)
    if refs:
        raise AppError("예약 또는 청소 기록이 있는 객실은 삭제할 수 없습니다.")
    cur.execute(
        "DELETE FROM room WHERE room_id = %(id)s AND property_id = %(pid)s",
        {"id": room_id, "pid": user["property_id"]},
    )
    if not changed(cur):
        raise AppError("객실 삭제에 실패했습니다.")
    _log(cur, user["property_id"], "SETTING", room_id, "room", None, f"객실 삭제: {room['room_no']}")
    return f"{room['room_no']}호 객실을 삭제했습니다."


def update_room_type(cur, user, room_type_id, form) -> str:
    current = _own_type(cur, user, room_type_id)
    name = (form.get("name") or "").strip()
    if not name:
        raise AppError("객실 타입명을 입력해 주세요.")
    if len(name) > 30:
        raise AppError("객실 타입명은 30자 이내로 입력해 주세요.")
    rent = int(form["rent_price"])
    stay = int(form["stay_price"])
    extend = int(form.get("extend_price") or 0)
    capacity = int(form.get("capacity") or 2)
    low = int(form["min_price"])
    high = int(form["max_price"])
    order = int(form.get("sort_order") or 0)
    if min(rent, stay, extend, low, high, order) < 0 or capacity < 1:
        raise AppError("객실 타입의 입력값을 확인해 주세요.")
    if low > high:
        raise AppError("최저가는 최고가보다 클 수 없습니다.")
    taken = one(
        cur,
        "SELECT room_type_id FROM room_type WHERE property_id = %(pid)s AND name = %(name)s",
        pid=user["property_id"],
        name=name,
    )
    if taken and int(taken["room_type_id"]) != int(current["room_type_id"]):
        raise AppError("이미 등록된 객실 타입명입니다.")
    cur.execute(
        """
        UPDATE room_type
           SET name = %(name)s, rent_price = %(rent)s, stay_price = %(stay)s, extend_price = %(extend)s,
               capacity = %(capacity)s, min_price = %(low)s, max_price = %(high)s, sort_order = %(ord)s
         WHERE room_type_id = %(id)s AND property_id = %(pid)s
        """,
        {
            "name": name, "rent": rent, "stay": stay, "extend": extend, "capacity": capacity,
            "low": low, "high": high, "ord": order, "id": room_type_id, "pid": user["property_id"],
        },
    )
    if not changed(cur):
        raise AppError("객실 타입 수정에 실패했습니다.")
    _log(cur, user["property_id"], "SETTING", room_type_id, "room_type", None, f"객실 타입 수정: {name}")
    return f"{name} 타입을 수정했습니다."


def delete_room_type(cur, user, room_type_id) -> str:
    current = _own_type(cur, user, room_type_id)
    refs = int(scalar(
        cur,
        """
        SELECT (SELECT COUNT(*) FROM room WHERE room_type_id = %(id)s)
             + (SELECT COUNT(*) FROM reservation WHERE room_type_id = %(id)s)
             + (SELECT COUNT(*) FROM daily_price WHERE room_type_id = %(id)s)
             + (SELECT COUNT(*) FROM price_recommendation WHERE room_type_id = %(id)s)
             + (SELECT COUNT(*) FROM sale_stop WHERE room_type_id = %(id)s)
             + (SELECT COUNT(*) FROM market_price WHERE room_type_id = %(id)s)
        """,
        id=room_type_id,
    ) or 0)
    if refs:
        raise AppError("객실 또는 예약·가격 등 연결 기록이 있는 객실 타입은 삭제할 수 없습니다.")
    cur.execute(
        "DELETE FROM room_type WHERE room_type_id = %(id)s AND property_id = %(pid)s",
        {"id": room_type_id, "pid": user["property_id"]},
    )
    if not changed(cur):
        raise AppError("객실 타입 삭제에 실패했습니다.")
    _log(cur, user["property_id"], "SETTING", room_type_id, "room_type", None, f"객실 타입 삭제: {current['name']}")
    return f"{current['name']} 객실 타입을 삭제했습니다."


def reservation_detail(cur, property_id, reservation_id):
    row = one(
        cur,
        RES_BASE + " WHERE rv.reservation_id = %(id)s AND rv.property_id = %(pid)s",
        id=reservation_id,
        pid=property_id,
    )
    if row is None:
        raise AppError("예약을 찾을 수 없습니다.")
    row["stay_label"] = stay_type(row.get("stay_type"))
    row["status_label"] = {
        "RESERVED": "예약",
        "CHECKED_IN": "입실",
        "CHECKED_OUT": "퇴실",
        "CANCELED": "취소",
        "NO_SHOW": "노쇼",
    }.get(row.get("status"), row.get("status"))
    paid = int(row.get("paid_amount") or 0)
    total = int(row.get("total_price") or 0)
    row["unpaid"] = 0 if row.get("channel_type") == "OTA" else max(0, total - paid)
    if row.get("start_at") and row.get("end_at"):
        row["nights"] = max((row["end_at"].date() - row["start_at"].date()).days, 1)
    payments = many(cur, "SELECT * FROM payment WHERE reservation_id = %(id)s ORDER BY paid_at", id=reservation_id)
    for pay in payments:
        pay["kind_label"] = pay_kind(pay.get("kind"))
    logs = many(
        cur,
        """
        SELECT * FROM change_log
         WHERE property_id = %(pid)s AND target_type = 'RESERVATION' AND target_id = %(id)s
         ORDER BY changed_at DESC, log_id DESC LIMIT 8
        """,
        pid=property_id,
        id=reservation_id,
    )
    return {"r": row, "payments": payments, "logs": logs}


def add_cleaner(cur, user, name, phone, password) -> str:
    nm = (name or "").strip()
    ph = (phone or "").strip()
    pw = password or ""
    if not nm or not ph or not pw.strip():
        raise AppError("이름, 연락처, 비밀번호를 모두 입력해 주세요.")
    if len(pw) < 8 or not any(c.isalpha() for c in pw) or not any(c.isdigit() for c in pw):
        raise AppError("비밀번호는 영문과 숫자를 섞어 8자 이상으로 입력해 주세요.")
    if one(cur, "SELECT member_id FROM member WHERE login_id = %(id)s", id=ph):
        raise AppError("이미 사용 중인 연락처입니다.")
    hashed = bcrypt.hashpw(pw.encode(), bcrypt.gensalt(rounds=10)).decode()
    cur.execute(
        """
        INSERT INTO member (role, property_id, login_id, password, name, phone, must_change_pw, created_by)
        VALUES ('CLEANER', %(property_id)s, %(login_id)s, %(password)s, %(name)s, %(phone)s, 0, %(created_by)s)
        """,
        {
            "property_id": user["property_id"],
            "login_id": ph,
            "password": hashed,
            "name": nm,
            "phone": ph,
            "created_by": user["member_id"],
        },
    )
    return f"{nm} 청소 직원 계정을 만들었습니다. 로그인 아이디는 연락처입니다."


def cleaners(cur, property_id):
    return many(cur, "SELECT * FROM member WHERE role = 'CLEANER' AND property_id = %(id)s ORDER BY member_id", id=property_id)


def channels(cur, property_id):
    return many(cur, "SELECT * FROM channel WHERE property_id = %(id)s ORDER BY sort_order, channel_id", id=property_id)


def room_types(cur, property_id):
    return many(
        cur,
        """
        SELECT rt.*, (SELECT COUNT(*) FROM room r WHERE r.room_type_id = rt.room_type_id) AS room_count
          FROM room_type rt
         WHERE rt.property_id = %(id)s
         ORDER BY rt.sort_order, rt.room_type_id
        """,
        id=property_id,
    )


def rooms(cur, property_id):
    return many(
        cur,
        """
        SELECT r.*, rt.name AS room_type_name FROM room r
          JOIN room_type rt ON rt.room_type_id = r.room_type_id
         WHERE r.property_id = %(id)s ORDER BY r.floor, r.room_no
        """,
        id=property_id,
    )
