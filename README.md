# hotel-manager-py

숙박업소 통합 관리 시스템을 파이썬 창 프로그램으로 옮긴 것입니다. 화면은 tkinter이고, 데이터는 MySQL `hotel` DB를 씁니다.

## 실행

MySQL이 켜져 있어야 합니다. 데이터 폴더는 `C:\mysql-hotel` 입니다.

```
cd C:\Users\성연\Documents\GitHub\hotel-manager-py
.\.venv\Scripts\python.exe desktop.py
```

로그인 창이 뜨면 `hotel01` / `hotel1234` 로 들어갑니다. 브라우저 주소는 없습니다.

가상환경을 새로 만들 때는 `python -m venv .venv` 다음 `pip install -r requirements.txt` 를 합니다.

예시 계정은 자바와 같습니다. `hotel01` / `hotel1234`, `admin` / `admin1234`, `hotel02` / `temp1234`.

DB 접속을 바꾸려면 `HOTEL_DB_HOST`, `HOTEL_DB_PORT`, `HOTEL_DB_USER`, `HOTEL_DB_PASSWORD`, `HOTEL_DB_NAME` 환경 변수를 씁니다. 기본값은 `127.0.0.1:3306`, 사용자 `hotel`, 비밀번호 `hotel1234`, DB `hotel`입니다.

## 지금 동작하는 화면

- 로그인, 첫 로그인 비밀번호 변경, 로그아웃
- 현황판: 객실 칸, 미배정 끌어 놓기, 우클릭 메뉴(입실·퇴실·연장·이동·청소·판매중지·점검), 더블클릭 예약 창, 메모
- 예약 취소(현황판 메뉴), 현장 결제 추가·취소
- 사장님께 보고, 일일정산. 문자는 보내지 않고 `sms_log`에 `MOCK`으로 기록합니다.
- 예약 자동화 켜기/끄기 (`property.booking_auto`)

예약 등록, 예약 목록, 청소 직원 화면, 가격 적용, 매출, 설정, 시뮬레이션은 메뉴만 연결되어 있고 아직 비어 있습니다. 가격 추천 패널은 DB에 있는 대기 건을 보여 주며, 적용 버튼은 아직 가격을 바꾸지 않습니다.
