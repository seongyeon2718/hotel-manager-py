import re
from datetime import datetime, timedelta

import bcrypt

from app.db import AppError, changed, connect, many, one, scalar


def _matches(password: str, hashed: str) -> bool:
    if not hashed:
        return False
    try:
        return bcrypt.checkpw(password.encode(), hashed.encode())
    except ValueError:
        return False


def login(login_id: str, password: str) -> dict:
    with connect() as cur:
        member = one(cur, "SELECT * FROM member WHERE login_id = %(login_id)s", login_id=login_id)
        if member is None:
            raise AppError("아이디 또는 비밀번호가 올바르지 않습니다.")
        locked = member.get("locked_until")
        if locked is not None and locked > datetime.now():
            raise AppError(
                "5회 연속 실패로 로그인이 제한되었습니다. "
                + locked.strftime("%H:%M")
                + " 이후에 다시 시도해 주세요."
            )
        if member.get("status") != "ACTIVE":
            raise AppError("사용이 중지된 계정입니다. 서비스 관리자에게 문의해 주세요.")
        if not _matches(password, member.get("password") or ""):
            cur.execute(
                """
                UPDATE member
                   SET fail_count = fail_count + 1,
                       locked_until = IF(fail_count >= 5, NOW() + INTERVAL 10 MINUTE, locked_until)
                 WHERE member_id = %(member_id)s
                """,
                {"member_id": member["member_id"]},
            )
            left = max(0, 4 - int(member.get("fail_count") or 0))
            raise AppError(f"아이디 또는 비밀번호가 올바르지 않습니다. ({left}번 더 틀리면 10분간 제한)")
        cur.execute(
            """
            UPDATE member
               SET fail_count = 0, locked_until = NULL, last_login_at = NOW()
             WHERE member_id = %(member_id)s
            """,
            {"member_id": member["member_id"]},
        )
        user = {
            "member_id": int(member["member_id"]),
            "role": member["role"],
            "name": member["name"],
            "must_change_pw": bool(member.get("must_change_pw")),
            "property_id": None,
            "property_name": None,
        }
        if member["role"] == "HOTEL":
            prop = one(cur, "SELECT * FROM property WHERE member_id = %(member_id)s", member_id=member["member_id"])
            if prop is None:
                raise AppError("연결된 숙소가 없습니다. 서비스 관리자에게 문의해 주세요.")
            user["property_id"] = int(prop["property_id"])
            user["property_name"] = prop["name"]
        elif member["role"] == "CLEANER":
            if member.get("property_id") is None:
                raise AppError("연결된 숙소가 없습니다. 숙소 계정에서 다시 발급해 주세요.")
            prop = one(cur, "SELECT * FROM property WHERE property_id = %(property_id)s", property_id=member["property_id"])
            if prop is None:
                raise AppError("연결된 숙소가 없습니다. 숙소 계정에서 다시 발급해 주세요.")
            user["property_id"] = int(prop["property_id"])
            user["property_name"] = prop["name"]
        return user


def change_password(user: dict, new_pw: str, confirm: str) -> None:
    if not new_pw or len(new_pw) < 8 or not re.search(r"[A-Za-z]", new_pw) or not re.search(r"[0-9]", new_pw):
        raise AppError("비밀번호는 영문과 숫자를 섞어 8자 이상으로 입력해 주세요.")
    if new_pw != confirm:
        raise AppError("비밀번호 확인이 일치하지 않습니다.")
    with connect() as cur:
        member = one(cur, "SELECT * FROM member WHERE member_id = %(member_id)s", member_id=user["member_id"])
        if member is None:
            raise AppError("계정을 찾을 수 없습니다.")
        if _matches(new_pw, member.get("password") or ""):
            raise AppError("임시 비밀번호와 다른 비밀번호를 입력해 주세요.")
        hashed = bcrypt.hashpw(new_pw.encode(), bcrypt.gensalt(rounds=10)).decode()
        cur.execute(
            "UPDATE member SET password = %(password)s, must_change_pw = 0 WHERE member_id = %(member_id)s",
            {"password": hashed, "member_id": user["member_id"]},
        )
    user["must_change_pw"] = False
