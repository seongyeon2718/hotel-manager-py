ROOM_STATUS = {
    "AVAILABLE": "공실",
    "CHECKED_IN_RENT": "대실",
    "CHECKED_IN_STAY": "숙박",
    "CHECKED_IN_CONSECUTIVE": "연박",
    "STAY_CLEANING_PENDING": "연박 정비 대기",
    "CHECKOUT_PENDING": "청소 대기",
    "CLEANING": "청소 중",
    "INSPECTION": "점검 중",
    "MAINTENANCE": "판매중지",
}

STAY_TYPE = {
    "RENT": "대실",
    "STAY": "숙박",
    "CONSECUTIVE": "연박",
    "EXTEND": "연장",
}

PAY_KIND = {
    "ROOM": "객실 요금",
    "EXTEND": "시간연장",
    "STAY_EXTEND": "숙박연장",
    "EXTRA_PERSON": "인원 추가",
    "ETC": "기타",
}


def room_status(code):
    return ROOM_STATUS.get(code, code or "")


def stay_type(code):
    return STAY_TYPE.get(code, code or "")


def pay_kind(code):
    return PAY_KIND.get(code, code or "")
