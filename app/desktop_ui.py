"""브라우저 없이 뜨는 현황판. 업무 처리는 app.board 를 그대로 쓴다."""

import tkinter as tk
from datetime import date, datetime, time, timedelta
from tkinter import messagebox, simpledialog, ttk

import pymysql

from app import ops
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
)
from app.codes import room_status
from app.db import AppError, connect

FONT = ("Malgun Gothic", 10)
FONT_SM = ("Malgun Gothic", 9)
FONT_B = ("Malgun Gothic", 12, "bold")
COLORS = {
    "s-free": ("#ffffff", "#1c1c1c"),
    "s-rent": ("#cfe3f7", "#0c2a4a"),
    "s-stay": ("#1f4e8c", "#ffffff"),
    "s-cons": ("#0f2747", "#ffffff"),
    "s-clean": ("#ffe9a8", "#3d2a00"),
    "s-work": ("#0f6b3c", "#ffffff"),
    "s-insp": ("#ffc98a", "#3d2200"),
    "s-stop": ("#c5c9ce", "#222222"),
}


def won(value):
    if value is None:
        return ""
    return f"{int(value):,}"


def tile_lines(room):
    lines = [f"{room['room_no']}   {room['room_type_name']}"]
    status = room.get("status")
    res_status = room.get("res_status")
    if status == "INSPECTION":
        lines.append("점검 중")
        if room.get("status_before_label"):
            lines.append("이전 " + room["status_before_label"])
    elif res_status == "CHECKED_IN":
        if status == "STAY_CLEANING_PENDING":
            head = "청소 대기"
        elif status == "CLEANING" and room.get("task_type") == "MIDSTAY":
            head = "청소 중"
        else:
            head = room.get("status_label") or ""
        lines.append(f"{head}  {room.get('guest_name') or ''}")
        extra = f"~{room.get('end_at_text') or ''}"
        if room.get("stay_type") == "RENT":
            extra += f"  {room.get('left_text') or ''}"
        elif room.get("stay_type") in ("STAY", "CONSECUTIVE"):
            extra += f"  {room.get('nights')}박"
            if room.get("minutes_left") is not None and room["minutes_left"] < 0:
                extra += " " + (room.get("left_text") or "")
        lines.append(extra)
        lines.append(f"{room.get('channel_name') or ''}  {won(room.get('total_price'))}")
    elif status == "MAINTENANCE":
        lines.append("판매중지")
        lines.append(room.get("block_reason") or "")
    elif room.get("task_id"):
        lines.append(room.get("status_label") or "")
        if room.get("task_status") == "CLEANING":
            lines.append((room.get("task_started_at_text") or "") + " 시작")
    elif res_status == "RESERVED":
        lines.append("공실 · 배정됨")
        lines.append(f"{room.get('guest_name') or ''} {room.get('start_at_text') or ''}")
        lines.append(f"대 {won(room.get('rent_price'))} / 숙 {won(room.get('stay_price'))}")
    else:
        lines.append(room.get("status_label") or "공실")
        lines.append(f"대 {won(room.get('rent_price'))} / 숙 {won(room.get('stay_price'))}")
    if status != "MAINTENANCE" and room.get("memo_label"):
        lines.append(room["memo_label"])
        if room.get("memo_side"):
            lines.append(room["memo_side"])
    return "\n".join(line for line in lines if line is not None)


class HotelApp:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("숙박업소 통합 관리")
        self.root.geometry("1200x780")
        self.root.minsize(980, 640)
        self.root.configure(bg="#e7e9ee")
        self.user = None
        self.view = None
        self.selected_res = None
        self.selected_room = None
        self.tile_labels = {}
        style = ttk.Style(self.root)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure("Treeview", font=FONT, rowheight=26)
        style.configure("Treeview.Heading", font=FONT_SM)
        style.configure("TNotebook.Tab", font=FONT, padding=(12, 6))
        self.show_login()

    def clear(self):
        for child in self.root.winfo_children():
            child.destroy()

    def show_login(self):
        self.clear()
        self.root.title("로그인 · 숙박업소 통합 관리")
        box = tk.Frame(self.root, bg="white", highlightbackground="#c5c9ce", highlightthickness=1)
        box.place(relx=0.5, rely=0.42, anchor="center")
        head = tk.Frame(box, bg="#eef1f4")
        head.pack(fill="x")
        tk.Label(head, text="숙박업소 통합 관리 시스템", bg="#eef1f4", font=FONT_B, anchor="w").pack(side="left", padx=12, pady=8)
        tk.Label(head, text="숙소 계정 로그인", bg="#eef1f4", fg="#667", font=FONT_SM).pack(side="right", padx=12)
        form = tk.Frame(box, bg="white")
        form.pack(padx=16, pady=14)
        tk.Label(form, text="아이디", bg="white", font=FONT).grid(row=0, column=0, sticky="w", pady=4)
        self.login_id = tk.Entry(form, font=FONT, width=24)
        self.login_id.grid(row=0, column=1, padx=(8, 0), pady=4)
        tk.Label(form, text="비밀번호", bg="white", font=FONT).grid(row=1, column=0, sticky="w", pady=4)
        self.login_pw = tk.Entry(form, font=FONT, width=24, show="*")
        self.login_pw.grid(row=1, column=1, padx=(8, 0), pady=4)
        tk.Button(form, text="로그인", font=FONT, bg="#1f4e8c", fg="white", activebackground="#163a68",
                  command=self.on_login, width=20).grid(row=2, column=0, columnspan=2, pady=(12, 4))
        tk.Label(form, text="예시 계정  hotel01 / hotel1234", bg="white", fg="#667", font=FONT_SM).grid(
            row=3, column=0, columnspan=2, sticky="w")
        self.login_id.focus_set()
        self.root.bind("<Return>", lambda _e: self.on_login())

    def on_login(self):
        try:
            user = login(self.login_id.get().strip(), self.login_pw.get())
        except AppError as exc:
            messagebox.showerror("로그인", str(exc), parent=self.root)
            return
        except pymysql.MySQLError as exc:
            detail = exc.args[1] if len(exc.args) > 1 else exc
            messagebox.showerror("데이터베이스", f"MySQL에 연결하지 못했습니다.\n{detail}", parent=self.root)
            return
        if user.get("role") != "HOTEL":
            messagebox.showinfo("로그인", "이 창은 숙소 계정용입니다. hotel01 로 로그인해 주세요.", parent=self.root)
            return
        self.user = user
        self.root.unbind("<Return>")
        if user.get("must_change_pw"):
            self.show_password()
            return
        self.show_board()

    def show_password(self):
        self.clear()
        self.root.title("비밀번호 변경")
        box = tk.Frame(self.root, bg="white", highlightbackground="#c5c9ce", highlightthickness=1)
        box.place(relx=0.5, rely=0.42, anchor="center")
        tk.Label(box, text="임시 비밀번호를 바꾸면 현황판으로 들어갑니다.", bg="white", font=FONT).pack(padx=16, pady=(14, 4), anchor="w")
        form = tk.Frame(box, bg="white")
        form.pack(padx=16, pady=8)
        tk.Label(form, text="새 비밀번호", bg="white", font=FONT).grid(row=0, column=0, sticky="w", pady=4)
        new_pw = tk.Entry(form, font=FONT, width=24, show="*")
        new_pw.grid(row=0, column=1, padx=8)
        tk.Label(form, text="비밀번호 확인", bg="white", font=FONT).grid(row=1, column=0, sticky="w", pady=4)
        confirm = tk.Entry(form, font=FONT, width=24, show="*")
        confirm.grid(row=1, column=1, padx=8)
        tk.Label(box, text="영문과 숫자를 섞어 8자 이상", bg="white", fg="#667", font=FONT_SM).pack(anchor="w", padx=16)

        def submit():
            try:
                change_password(self.user, new_pw.get(), confirm.get())
            except AppError as exc:
                messagebox.showerror("비밀번호", str(exc), parent=self.root)
                return
            self.show_board()

        tk.Button(box, text="변경하고 시작하기", font=FONT, bg="#1f4e8c", fg="white", command=submit).pack(pady=12)

    PAGES = (
        ("board", "현황판"),
        ("reservations", "예약"),
        ("cleaning", "청소"),
        ("price", "가격"),
        ("sales", "매출"),
        ("messages", "문자·알림"),
        ("logs", "변경기록"),
        ("handover", "인수인계"),
        ("settings", "설정"),
    )

    def show_board(self):
        self.clear()
        name = self.user.get("property_name") or "숙소"
        self.root.title(f"{name} 객실관리")
        header = tk.Frame(self.root, bg="#1f4e8c")
        header.pack(fill="x")
        tk.Label(header, text=f"{name} 객실관리", bg="#1f4e8c", fg="white", font=FONT_B).pack(side="left", padx=12, pady=8)
        self.count_label = tk.Label(header, text="", bg="#1f4e8c", fg="#d6e4f5", font=FONT_SM)
        self.count_label.pack(side="left", padx=8)
        tk.Button(header, text="로그아웃", font=FONT_SM, command=self.show_login).pack(side="right", padx=10, pady=6)
        nav = tk.Frame(self.root, bg="#163a68")
        nav.pack(fill="x")
        for key, label in self.PAGES:
            tk.Button(nav, text=label, font=FONT_SM, command=lambda key=key: self.open_page(key)).pack(side="left", padx=2, pady=4)
        self.content = tk.Frame(self.root, bg="#e7e9ee")
        self.content.pack(fill="both", expand=True)
        self.open_page("board")

    def open_page(self, name):
        canvas = getattr(self, "canvas", None)
        if canvas is not None:
            try:
                if canvas.winfo_exists():
                    canvas.unbind_all("<MouseWheel>")
            except tk.TclError:
                pass
        for child in self.content.winfo_children():
            child.destroy()
        self.page = name
        getattr(self, f"page_{name}")()

    def page_board(self):
        tools = tk.Frame(self.content, bg="#f4f6f8")
        tools.pack(fill="x")
        tk.Button(tools, text="새로고침", font=FONT_SM, command=self.reload).pack(side="left", padx=(10, 4), pady=6)
        tk.Button(tools, text="사장님께 보고", font=FONT_SM, command=self.on_report).pack(side="left", padx=4, pady=6)
        tk.Button(tools, text="일일정산", font=FONT_SM, command=self.on_settle).pack(side="left", padx=4, pady=6)
        self.auto_button = tk.Button(tools, text="예약 자동화", font=FONT_SM, command=self.on_auto)
        self.auto_button.pack(side="left", padx=4, pady=6)
        tk.Label(tools, text="객실을 클릭한 뒤 우클릭하면 메뉴가 나옵니다. 더블클릭은 예약 정보입니다.",
                 bg="#f4f6f8", fg="#556", font=FONT_SM).pack(side="left", padx=10)

        body = tk.PanedWindow(self.content, orient="horizontal", sashwidth=6, bg="#d5d8de")
        body.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        left = tk.Frame(body, bg="#e7e9ee")
        body.add(left, stretch="always")
        self.canvas = tk.Canvas(left, bg="#e7e9ee", highlightthickness=0)
        scroll = tk.Scrollbar(left, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.tiles = tk.Frame(self.canvas, bg="#e7e9ee")
        self.canvas_window = self.canvas.create_window((0, 0), window=self.tiles, anchor="nw")
        self.tiles.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.canvas_window, width=e.width))
        self.canvas.bind("<MouseWheel>", self.on_wheel)
        self.tiles.bind("<MouseWheel>", self.on_wheel)

        right = tk.Frame(body, bg="white", width=300)
        body.add(right, minsize=280)
        tk.Label(right, text="예약자 모아보기", bg="white", font=FONT_B, anchor="w").pack(fill="x", padx=10, pady=(10, 0))
        tk.Label(right, text="예약을 고르고, 객실을 고른 다음 배정합니다.", bg="white", fg="#667", font=FONT_SM, anchor="w").pack(fill="x", padx=10)
        self.guest_list = tk.Listbox(right, font=FONT, activestyle="dotbox", exportselection=False)
        self.guest_list.pack(fill="both", expand=True, padx=10, pady=8)
        self.guest_list.bind("<<ListboxSelect>>", self.on_guest_select)
        self.assign_button = tk.Button(right, text="선택한 객실에 배정", font=FONT, bg="#1f4e8c", fg="white", command=self.on_assign)
        self.assign_button.pack(fill="x", padx=10, pady=(0, 8))
        self.price_box = tk.Label(right, text="", bg="#eef3f9", fg="#163a68", font=FONT_SM, justify="left", anchor="nw", wraplength=250)
        self.price_box.pack(fill="x", padx=10, pady=(0, 10))
        self.reload()

    def on_wheel(self, event):
        if self.canvas.winfo_exists():
            self.canvas.yview_scroll(int(-event.delta / 120), "units")

    def reload(self):
        try:
            with connect() as cur:
                self.view = board_view(cur, self.user["property_id"])
        except pymysql.MySQLError as exc:
            detail = exc.args[1] if len(exc.args) > 1 else exc
            messagebox.showerror("데이터베이스", f"현황판을 읽지 못했습니다.\n{detail}", parent=self.root)
            return
        counts = self.view["counts"]
        self.count_label.configure(
            text=f"공실 {counts['s-free']}   이용 {counts['s-use']}   청소 {counts['s-clean']}   중지 {counts['s-stop']}   미배정 {len(self.view['unassigned'])}"
        )
        on = self.view["booking_auto"]
        self.auto_button.configure(text="예약 자동화 켜짐" if on else "예약 자동화 꺼짐", bg="#1f4e8c" if on else "#f4f6f8", fg="white" if on else "black")
        self.draw_rooms()
        self.draw_guests()
        self.draw_price()

    def draw_rooms(self):
        for child in self.tiles.winfo_children():
            child.destroy()
        self.tile_labels = {}
        for floor in self.view["floors"]:
            block = tk.Frame(self.tiles, bg="#e7e9ee")
            block.pack(fill="x", anchor="nw", pady=(8, 0))
            tk.Label(block, text=f"{floor['floor']}F", bg="#e7e9ee", font=FONT_B).pack(anchor="w", padx=6)
            grid = tk.Frame(block, bg="#e7e9ee")
            grid.pack(fill="x", padx=4, pady=4)
            for index, room in enumerate(floor["rooms"]):
                bg, fg = COLORS.get(room["css"], COLORS["s-free"])
                border = "#d92d20" if room.get("soon") else ("#1f4e8c" if room["room_id"] == self.selected_room else "#7d858f")
                label = tk.Label(
                    grid, text=tile_lines(room), bg=bg, fg=fg, font=FONT_SM, justify="left", anchor="nw",
                    width=22, height=8, padx=6, pady=4, highlightthickness=2, highlightbackground=border,
                )
                label.grid(row=index // 5, column=index % 5, padx=4, pady=4, sticky="nsew")
                label.bind("<Button-1>", lambda _e, room=room: self.select_room(room))
                label.bind("<Button-3>", lambda e, room=room: self.popup(e, room))
                label.bind("<Double-Button-1>", lambda _e, room=room: self.open_card(room))
                self.tile_labels[room["room_id"]] = label

    def draw_guests(self):
        self.guest_list.delete(0, "end")
        self.guests = self.view["unassigned"]
        for guest in self.guests:
            self.guest_list.insert("end", f"{guest['stay_label']}  {guest['start_at_text']}  {guest['guest_name']}  {guest['room_type_name']}")
        if self.selected_res is not None:
            for index, guest in enumerate(self.guests):
                if guest["reservation_id"] == self.selected_res:
                    self.guest_list.selection_set(index)
                    break
            else:
                self.selected_res = None

    def draw_price(self):
        top = self.view.get("top_rec")
        if not top:
            self.price_box.configure(text="대기 중인 가격 추천이 없습니다.")
            return
        arrow = "▲" if top["diff"] > 0 else "▼"
        rate = top["change_rate"] if top["change_rate"] > 0 else -top["change_rate"]
        self.price_box.configure(
            text=f"가격 추천  {top['target_date_text']} {top['room_type_name']} {top['stay_label']}\n"
                 f"{won(top['current_price'])}원 → {won(top['suggested_price'])}원  {arrow} {rate}%\n"
                 f"{top.get('ai_summary') or ''}"
        )

    def select_room(self, room):
        self.selected_room = room["room_id"]
        for room_id, label in self.tile_labels.items():
            current = "#d92d20"
            room_obj = self.room_by_id(room_id)
            if not (room_obj and room_obj.get("soon")):
                current = "#1f4e8c" if room_id == self.selected_room else "#7d858f"
            label.configure(highlightbackground=current)

    def room_by_id(self, room_id):
        for floor in self.view["floors"]:
            for room in floor["rooms"]:
                if room["room_id"] == room_id:
                    return room
        return None

    def on_guest_select(self, _event):
        picked = self.guest_list.curselection()
        if not picked:
            self.selected_res = None
            return
        self.selected_res = self.guests[picked[0]]["reservation_id"]

    def on_assign(self):
        room = self.room_by_id(self.selected_room) if self.selected_room else None
        if self.selected_res is None or room is None:
            messagebox.showinfo("배정", "미배정 예약과 객실을 각각 선택해 주세요.", parent=self.root)
            return
        self.run(lambda cur: assign(cur, self.user, self.selected_res, room["room_id"]))

    def popup(self, event, room):
        self.select_room(room)
        menu = tk.Menu(self.root, tearoff=0, font=FONT)
        status = room.get("status") or ""
        res_status = room.get("res_status") or ""
        if self.selected_res is not None and status == "AVAILABLE":
            menu.add_command(label="선택한 예약 배정", command=lambda: self.on_assign())
        if status == "INSPECTION":
            menu.add_command(label="점검 종료", command=lambda: self.confirm_action(room, "inspect_done", "", f"{room['room_no']}호 점검을 끝낼까요?"))
            menu.tk_popup(event.x_root, event.y_root)
            return
        if status == "AVAILABLE" and res_status == "RESERVED":
            menu.add_command(label="입실 처리", command=lambda: self.run(lambda cur: room_action(cur, self.user, room["room_id"], "checkin", "")))
            menu.add_command(label="입실예정 취소", command=lambda: self.confirm_action(room, "unassign", "", f"{room['room_no']}호 입실 예정을 취소할까요?"))
        if status.startswith("CHECKED_IN"):
            if room.get("undo_checkin"):
                menu.add_command(label="입실 취소", command=lambda: self.confirm_action(room, "undo_checkin", "", f"{room['room_no']}호 입실을 취소할까요?"))
            menu.add_command(label="퇴실 처리", command=lambda: self.run(lambda cur: room_action(cur, self.user, room["room_id"], "checkout", "")))
            if room.get("stay_type") == "RENT":
                menu.add_command(label="대실 연장", command=lambda: self.extend_room(room))
            menu.add_command(label="객실 이동", command=lambda: self.move_room(room))
            if status in ("CHECKED_IN_STAY", "CHECKED_IN_CONSECUTIVE"):
                menu.add_command(label="청소 대기", command=lambda: self.confirm_action(room, "stay_clean", "", f"{room['room_no']}호를 청소 대기로 바꿀까요?"))
        if status == "STAY_CLEANING_PENDING":
            menu.add_command(label="청소 요청 취소", command=lambda: self.confirm_action(room, "stay_clean_cancel", "", f"{room['room_no']}호 청소 요청을 취소할까요?"))
        if status in ("CHECKOUT_PENDING", "STAY_CLEANING_PENDING"):
            menu.add_command(label="청소 시작", command=lambda: self.ask_action(room, "clean_start", "청소 담당자 이름 (비워도 됩니다)"))
        if status == "CLEANING":
            menu.add_command(label="청소 완료", command=lambda: self.run(lambda cur: room_action(cur, self.user, room["room_id"], "clean_done", "")))
            menu.add_command(label="판매중지", command=lambda: self.ask_action(room, "block", "판매중지 사유"))
        if status == "AVAILABLE":
            menu.add_command(label="재청소 요청", command=lambda: self.ask_action(room, "reclean", "재청소 사유"))
            menu.add_command(label="판매중지", command=lambda: self.ask_action(room, "block", "판매중지 사유"))
        if status == "MAINTENANCE":
            menu.add_command(label="판매중지 해제 → 공실", command=lambda: self.confirm_action(room, "unblock", "", "판매중지를 해제하고 공실로 바꿀까요?"))
            menu.add_command(label="판매중지 해제 → 청소 중", command=lambda: self.confirm_action(room, "unblock_cleaning", "", "판매중지를 해제하고 청소 중으로 되돌릴까요?"))
        if res_status == "RESERVED" and room.get("res_id"):
            menu.add_command(label="예약 취소", command=lambda: self.cancel_res(room))
        menu.add_command(label="점검중", command=lambda: self.confirm_action(room, "inspect", "", f"{room['room_no']}호를 점검 중으로 바꿀까요?"))
        menu.tk_popup(event.x_root, event.y_root)

    def confirm_action(self, room, cmd, value, question):
        if messagebox.askyesno("현황판", question, parent=self.root):
            self.run(lambda cur: room_action(cur, self.user, room["room_id"], cmd, value))

    def ask_action(self, room, cmd, prompt):
        value = simpledialog.askstring("현황판", prompt, parent=self.root)
        if value is None:
            return
        self.run(lambda cur: room_action(cur, self.user, room["room_id"], cmd, value))

    def extend_room(self, room):
        method = self.ask_choice("대실 연장", f"{room['room_no']}호 결제 수단", [("카드", "CARD"), ("현금", "CASH"), ("계좌이체", "TRANSFER")])
        if method:
            self.run(lambda cur: room_action(cur, self.user, room["room_id"], "extend", method))

    def move_room(self, room):
        value = simpledialog.askstring("객실 이동", "이동할 객실 번호 (공실만 가능)", parent=self.root)
        if value:
            self.run(lambda cur: room_action(cur, self.user, room["room_id"], "move", value))

    def cancel_res(self, room):
        if not messagebox.askyesno("예약 취소", "이 객실에 배정된 예약을 취소할까요?", parent=self.root):
            return
        reason = simpledialog.askstring("예약 취소", "취소 사유", initialvalue="고객 요청", parent=self.root)
        if reason is None:
            return
        self.run(lambda cur: cancel_reservation(cur, self.user, room["res_id"], reason) or "예약을 취소했습니다.")

    def ask_choice(self, title, prompt, options):
        result = {"value": None}
        win = tk.Toplevel(self.root)
        win.title(title)
        win.transient(self.root)
        win.grab_set()
        tk.Label(win, text=prompt, font=FONT).pack(padx=16, pady=(14, 8))
        row = tk.Frame(win)
        row.pack(padx=12, pady=(0, 14))

        def pick(value):
            result["value"] = value
            win.destroy()

        for label, value in options:
            tk.Button(row, text=label, font=FONT, width=10, command=lambda value=value: pick(value)).pack(side="left", padx=4)
        win.wait_window()
        return result["value"]

    def run(self, fn):
        try:
            with connect() as cur:
                message = fn(cur)
        except AppError as exc:
            messagebox.showerror("현황판", str(exc), parent=self.root)
            self.reload()
            return
        except pymysql.MySQLError as exc:
            detail = exc.args[1] if len(exc.args) > 1 else exc
            messagebox.showerror("데이터베이스", str(detail), parent=self.root)
            return
        if message:
            messagebox.showinfo("현황판", message, parent=self.root)
        self.reload()

    def on_report(self):
        memo = simpledialog.askstring("사장님께 보고", "전달할 메모 (비워도 됩니다)", parent=self.root)
        if memo is None:
            return
        self.run(lambda cur: report(cur, self.user, memo))

    def on_settle(self):
        if messagebox.askyesno("일일정산", "정산 내용을 사업주 번호로 기록할까요?\n실제 문자는 보내지 않고 기록만 남깁니다.", parent=self.root):
            self.run(lambda cur: settle(cur, self.user))

    def on_auto(self):
        turn_on = not self.view["booking_auto"]

        def flip(cur):
            set_booking_auto(cur, self.user["property_id"], turn_on)
            if turn_on:
                return "예약 자동화를 켰습니다. 새로 받는 대실·숙박만 빈 객실과 마감에 맞춥니다."
            return "예약 자동화를 껐습니다."

        self.run(flip)

    def open_card(self, room):
        win = tk.Toplevel(self.root)
        win.transient(self.root)
        win.configure(bg="white")
        body = tk.Frame(win, bg="white")
        body.pack(fill="both", expand=True)

        def paint():
            for child in body.winfo_children():
                child.destroy()
            try:
                with connect() as cur:
                    data = card(cur, self.user, room["room_id"])
            except pymysql.MySQLError as exc:
                messagebox.showerror("데이터베이스", str(exc.args[-1]), parent=win)
                win.destroy()
                return
            if data.get("missing"):
                tk.Label(body, text="객실을 찾을 수 없습니다.", font=FONT, bg="white").pack(padx=16, pady=16)
                return
            tile = data.get("b") or room
            guest = data.get("r")
            win.title(f"{tile.get('room_no')}호")
            head = tk.Frame(body, bg="#1f4e8c")
            head.pack(fill="x")
            tk.Label(head, text=f"{tile.get('room_no')}호  {tile.get('room_type_name') or ''}", bg="#1f4e8c", fg="white", font=FONT_B).pack(side="left", padx=12, pady=8)
            tk.Label(head, text=tile.get("status_label") or "", bg="#1f4e8c", fg="#d6e4f5", font=FONT).pack(side="right", padx=12)
            memo_row = tk.Frame(body, bg="#f4f6f8")
            memo_row.pack(fill="x", side="bottom")
            tk.Label(memo_row, text="현황판 메모", bg="#f4f6f8", font=FONT_SM).pack(anchor="w", padx=12, pady=(8, 0))
            line = tk.Frame(memo_row, bg="#f4f6f8")
            line.pack(fill="x", padx=12, pady=(2, 4))
            memo = tk.Entry(line, font=FONT)
            memo.insert(0, tile.get("board_memo") or "")
            memo.pack(side="left", fill="x", expand=True)
            tk.Label(memo_row, text="/ 뒤에 적으면 칸 오른쪽에 짧게 나옵니다. 비우면 지웁니다.", bg="#f4f6f8", fg="#667", font=FONT_SM).pack(anchor="w", padx=12, pady=(0, 8))

            def save():
                self.run(lambda cur: save_memo(cur, self.user, room["room_id"], memo.get()))
                paint()

            tk.Button(line, text="메모 저장", font=FONT_SM, command=save).pack(side="left", padx=(6, 0))
            if guest:
                win.geometry("860x700")
                self._guest_block(body, guest)
                self._payment_block(body, guest, data.get("payments") or [], paint)
                self._log_block(body, data.get("logs") or [])
            else:
                win.geometry("480x280")
                note = tk.Frame(body, bg="white")
                note.pack(fill="x", padx=16, pady=12)
                tk.Label(note, text="배정된 예약이 없습니다.", bg="white", font=FONT).pack(anchor="w")
                tk.Label(
                    note,
                    text=f"대실 {won(tile.get('rent_price'))}원    숙박 {won(tile.get('stay_price'))}원",
                    bg="white", fg="#334", font=FONT,
                ).pack(anchor="w", pady=(6, 0))
            if tile.get("status") == "MAINTENANCE":
                reason = tk.Frame(body, bg="white")
                reason.pack(fill="x", padx=12, pady=(4, 0))
                tk.Label(reason, text="판매중지 사유", bg="white", font=FONT_SM).pack(anchor="w")
                reason_entry = tk.Entry(reason, font=FONT)
                reason_entry.insert(0, tile.get("block_reason") or "")
                reason_entry.pack(side="left", fill="x", expand=True, pady=4)

                def save_reason():
                    self.run(lambda cur: room_action(cur, self.user, room["room_id"], "reason", reason_entry.get()))
                    paint()

                tk.Button(reason, text="사유 저장", font=FONT_SM, command=save_reason).pack(side="left", padx=(6, 0))

        paint()

    def _guest_block(self, parent, guest):
        box = tk.LabelFrame(parent, text="예약", font=FONT, bg="white")
        box.pack(fill="x", padx=12, pady=8)
        nights = ""
        if guest.get("stay_type") != "RENT":
            nights = f"  ({guest.get('nights') or ''}박)"
        pairs = [
            ("예약자", f"{guest.get('guest_name') or ''} ({guest.get('guest_count') or ''}명)"),
            ("연락처", guest.get("guest_phone") or "-"),
            ("채널", f"{guest.get('channel_name') or ''} {guest.get('ota_no') or ''}".strip()),
            ("유형 · 타입", f"{guest.get('stay_label') or ''} · {guest.get('room_type_name') or ''}"),
            ("상태", guest.get("status_label") or {"RESERVED": "예약", "CHECKED_IN": "입실", "CHECKED_OUT": "퇴실", "CANCELED": "취소", "NO_SHOW": "노쇼"}.get(guest.get("status"), guest.get("status") or "")),
            ("이용 예정", f"{self.cell(guest.get('start_at_text') or guest.get('start_at'))} ~ {self.cell(guest.get('end_at_text') or guest.get('end_at'))}{nights}"),
            ("실제 입실", self.cell(guest.get("checkin_at_text") or guest.get("checkin_at")) or "-"),
            ("실제 퇴실", self.cell(guest.get("checkout_at_text") or guest.get("checkout_at")) or "-"),
            ("연장", f"{guest.get('extended_min') or 0}분"),
            ("예약 금액", f"{won(guest.get('total_price'))}원"),
            ("수수료", f"{won(guest.get('commission'))}원"),
            ("미결제", f"{won(guest.get('unpaid'))}원"),
            ("요청 사항", guest.get("request_memo") or "-"),
        ]
        if guest.get("cancel_reason"):
            pairs.append(("취소 사유", guest.get("cancel_reason")))
        for index, (label, value) in enumerate(pairs):
            tk.Label(box, text=label, bg="white", fg="#556", font=FONT_SM, width=12, anchor="e").grid(row=index // 2, column=(index % 2) * 2, sticky="e", padx=(8, 4), pady=2)
            tk.Label(box, text=value, bg="white", font=FONT, anchor="w", wraplength=250, justify="left").grid(row=index // 2, column=(index % 2) * 2 + 1, sticky="w", padx=(0, 8), pady=2)

    def _payment_block(self, parent, guest, payments, refresh):
        box = tk.LabelFrame(parent, text="현장 결제", font=FONT, bg="white")
        box.pack(fill="both", expand=True, padx=12, pady=4)
        table = tk.Frame(box, bg="white")
        table.pack(fill="both", expand=True, padx=6, pady=4)
        for index, pay in enumerate(payments):
            pay["_id"] = pay["payment_id"]
            pay["state"] = "취소됨" if pay.get("canceled") else ""
        tree = self.fill_tree(table, [
            ("paid_at", "시각", 110),
            ("kind_label", "구분", 80),
            ("method", "수단", 80),
            ("amount", "금액", 80),
            ("memo", "메모", 160),
            ("state", "상태", 70),
        ], payments, height=5)

        def cancel_selected():
            if not tree.selection():
                messagebox.showinfo("결제", "취소할 결제를 선택해 주세요.", parent=parent.winfo_toplevel())
                return
            payment_id = int(tree.selection()[0])
            picked = next(item for item in payments if int(item["payment_id"]) == payment_id)
            if picked.get("canceled"):
                messagebox.showinfo("결제", "이미 취소된 결제입니다.", parent=parent.winfo_toplevel())
                return
            if not messagebox.askyesno("결제", "이 결제를 취소할까요?", parent=parent.winfo_toplevel()):
                return
            self.call(lambda cur: cancel_payment(cur, self.user, guest["reservation_id"], payment_id), refresh)

        tk.Button(box, text="선택 결제 취소", font=FONT_SM, command=cancel_selected).pack(anchor="w", padx=8, pady=(0, 4))
        if guest.get("status") == "CANCELED":
            return
        form = tk.Frame(box, bg="white")
        form.pack(fill="x", padx=6, pady=(0, 8))
        kinds = [("객실 요금", "ROOM"), ("시간연장", "EXTEND"), ("숙박연장", "STAY_EXTEND"), ("인원 추가", "EXTRA_PERSON"), ("기타", "ETC")]
        methods = [("카드", "CARD"), ("현금", "CASH"), ("계좌이체", "TRANSFER")]
        kind = ttk.Combobox(form, values=[label for label, _code in kinds], state="readonly", width=10)
        kind.set("객실 요금")
        kind.pack(side="left", padx=2)
        method = ttk.Combobox(form, values=[label for label, _code in methods], state="readonly", width=8)
        method.set("카드")
        method.pack(side="left", padx=2)
        hours = tk.Entry(form, font=FONT, width=4)
        hours.insert(0, "1")
        hours.pack(side="left", padx=2)
        tk.Label(form, text="시간", bg="white", font=FONT_SM).pack(side="left")
        nights = tk.Entry(form, font=FONT, width=4)
        nights.insert(0, "1")
        nights.pack(side="left", padx=2)
        tk.Label(form, text="일", bg="white", font=FONT_SM).pack(side="left")
        amount = tk.Entry(form, font=FONT, width=10)
        if int(guest.get("unpaid") or 0) > 0:
            amount.insert(0, str(int(guest["unpaid"])))
        amount.pack(side="left", padx=2)
        memo = tk.Entry(form, font=FONT, width=14)
        memo.pack(side="left", padx=2)

        def add():
            try:
                kind_code = dict(kinds)[kind.get()]
                method_code = dict(methods)[method.get()]
                money = int(amount.get().strip())
                span = int(hours.get() or "1")
                days = int(nights.get() or "1")
            except (KeyError, ValueError):
                messagebox.showerror("결제", "금액과 연장 시간을 확인해 주세요.", parent=parent.winfo_toplevel())
                return

            def write(cur):
                add_payment(cur, self.user, guest["reservation_id"], kind_code, method_code, money, memo.get(), days, span)
                return "결제를 추가했습니다."

            self.call(write, refresh)

        tk.Button(form, text="결제 추가", font=FONT_SM, command=add).pack(side="left", padx=4)

    def _log_block(self, parent, logs):
        box = tk.LabelFrame(parent, text="변경 기록", font=FONT, bg="white")
        box.pack(fill="x", padx=12, pady=4)
        table = tk.Frame(box)
        table.pack(fill="x", padx=6, pady=4)
        for log in logs:
            log["_id"] = log["log_id"]
        self.fill_tree(table, [
            ("changed_at", "시각", 120),
            ("field_name", "항목", 140),
            ("before_value", "이전", 180),
            ("after_value", "이후", 180),
        ], logs, height=4)

    def call(self, fn, refresh):
        try:
            with connect() as cur:
                message = fn(cur)
        except AppError as exc:
            messagebox.showerror("알림", str(exc), parent=self.root)
            return
        except ValueError:
            messagebox.showerror("알림", "숫자 입력을 확인해 주세요.", parent=self.root)
            return
        except pymysql.MySQLError as exc:
            detail = exc.args[1] if len(exc.args) > 1 else exc
            messagebox.showerror("데이터베이스", str(detail), parent=self.root)
            return
        if message:
            messagebox.showinfo("알림", message, parent=self.root)
        refresh()

    def fill_tree(self, parent, columns, rows, height=16):
        tree = ttk.Treeview(parent, columns=[key for key, _title, _width in columns], show="headings", height=height)
        for key, title, width in columns:
            tree.heading(key, text=title)
            tree.column(key, width=width, minwidth=48, anchor="w", stretch=(key == columns[-1][0]))
        for row in rows:
            tree.insert("", "end", iid=str(row.get("_id", "")), values=[self.cell(row.get(key)) for key, _title, _width in columns])
        scroll = ttk.Scrollbar(parent, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        return tree

    def cell(self, value):
        if isinstance(value, datetime):
            return value.strftime("%m/%d %H:%M")
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, timedelta):
            return str((datetime.min + value).time())[:5]
        if value is None:
            return ""
        return str(value)

    def page_reservations(self):
        bar = tk.Frame(self.content, bg="#f4f6f8")
        bar.pack(fill="x")
        keyword = tk.Entry(bar, font=FONT, width=24)
        keyword.pack(side="left", padx=8, pady=6)
        box = tk.Frame(self.content)
        box.pack(fill="both", expand=True, padx=8, pady=8)
        holder = {"tree": None}

        def load():
            for child in box.winfo_children():
                child.destroy()
            with connect() as cur:
                rows = ops.search_reservations(cur, self.user["property_id"], keyword.get())
            for row in rows:
                row["_id"] = row["reservation_id"]
            holder["tree"] = self.fill_tree(box, [
                ("start_at", "시작", 120),
                ("guest_name", "예약자", 100),
                ("stay_label", "유형", 60),
                ("room_no", "객실", 70),
                ("room_type_name", "타입", 90),
                ("channel_name", "채널", 80),
                ("status_label", "상태", 60),
                ("total_price", "금액", 90),
            ], rows)
            holder["tree"].bind("<Double-1>", lambda _event: open_selected())

        def selected_id():
            tree = holder["tree"]
            if tree is None or not tree.selection():
                messagebox.showinfo("예약", "예약을 선택해 주세요.", parent=self.root)
                return None
            return int(tree.selection()[0])

        def open_selected():
            reservation_id = selected_id()
            if reservation_id is None:
                return
            self.open_reservation(reservation_id, load)

        def cancel_selected():
            reservation_id = selected_id()
            if reservation_id is None:
                return
            reason = simpledialog.askstring("예약 취소", "취소 사유", parent=self.root)
            if reason is None:
                return

            def write(cur):
                cancel_reservation(cur, self.user, reservation_id, reason)
                return "예약을 취소했습니다."

            self.call(write, load)

        tk.Button(bar, text="검색", font=FONT_SM, command=load).pack(side="left", padx=4)
        tk.Button(bar, text="예약 등록", font=FONT_SM, command=lambda: self.reservation_form(load)).pack(side="left", padx=4)
        tk.Button(bar, text="상세", font=FONT_SM, command=open_selected).pack(side="left", padx=4)
        tk.Button(bar, text="예약 취소", font=FONT_SM, command=cancel_selected).pack(side="left", padx=4)
        load()

    def open_reservation(self, reservation_id, done):
        try:
            with connect() as cur:
                data = ops.reservation_detail(cur, self.user["property_id"], reservation_id)
        except AppError as exc:
            messagebox.showerror("예약", str(exc), parent=self.root)
            return
        except pymysql.MySQLError as exc:
            messagebox.showerror("데이터베이스", str(exc.args[-1]), parent=self.root)
            return
        win = tk.Toplevel(self.root)
        win.title(f"예약 {data['r'].get('guest_name') or ''}")
        win.geometry("860x640")
        win.transient(self.root)
        win.configure(bg="white")
        body = tk.Frame(win, bg="white")
        body.pack(fill="both", expand=True)

        def paint():
            for child in body.winfo_children():
                child.destroy()
            try:
                with connect() as cur:
                    fresh = ops.reservation_detail(cur, self.user["property_id"], reservation_id)
            except (AppError, pymysql.MySQLError) as exc:
                messagebox.showerror("예약", str(exc), parent=win)
                return
            self._guest_block(body, fresh["r"])
            self._payment_block(body, fresh["r"], fresh["payments"], lambda: (paint(), done()))
            self._log_block(body, fresh["logs"])

        paint()

    def reservation_form(self, done):
        with connect() as cur:
            types = ops.room_types(cur, self.user["property_id"])
            channel_rows = ops.channels(cur, self.user["property_id"])
            room_rows = ops.rooms(cur, self.user["property_id"])
        win = tk.Toplevel(self.root)
        win.title("예약 등록")
        win.transient(self.root)
        form = tk.Frame(win)
        form.pack(padx=12, pady=12)
        fields = {}

        def add_entry(row, label):
            tk.Label(form, text=label, font=FONT).grid(row=row, column=0, sticky="w", pady=3)
            entry = tk.Entry(form, font=FONT, width=24)
            entry.grid(row=row, column=1, pady=3)
            return entry

        stay = ttk.Combobox(form, values=["RENT", "STAY", "CONSECUTIVE"], state="readonly", width=22)
        stay.set("STAY")
        tk.Label(form, text="유형", font=FONT).grid(row=0, column=0, sticky="w")
        stay.grid(row=0, column=1, sticky="w")
        type_box = ttk.Combobox(form, values=[item["name"] for item in types], state="readonly", width=22)
        if types:
            type_box.set(types[0]["name"])
        tk.Label(form, text="객실 타입", font=FONT).grid(row=1, column=0, sticky="w")
        type_box.grid(row=1, column=1, sticky="w")
        channel_box = ttk.Combobox(form, values=[item["name"] for item in channel_rows], state="readonly", width=22)
        if channel_rows:
            channel_box.set(channel_rows[0]["name"])
        tk.Label(form, text="채널", font=FONT).grid(row=2, column=0, sticky="w")
        channel_box.grid(row=2, column=1, sticky="w")
        room_box = ttk.Combobox(form, values=["미배정"] + [item["room_no"] for item in room_rows], state="readonly", width=22)
        room_box.set("미배정")
        tk.Label(form, text="객실", font=FONT).grid(row=3, column=0, sticky="w")
        room_box.grid(row=3, column=1, sticky="w")
        fields["name"] = add_entry(4, "예약자")
        fields["phone"] = add_entry(5, "연락처")
        fields["date"] = add_entry(6, "날짜 YYYY-MM-DD")
        fields["date"].insert(0, date.today().isoformat())
        fields["time"] = add_entry(7, "대실 시작 HH:MM")
        fields["time"].insert(0, "15:00")
        fields["nights"] = add_entry(8, "숙박 일수")
        fields["nights"].insert(0, "1")
        fields["price"] = add_entry(9, "금액 (비우면 판매가)")
        fields["memo"] = add_entry(10, "요청")

        def save():
            try:
                picked_type = next(item for item in types if item["name"] == type_box.get())
                picked_channel = next(item for item in channel_rows if item["name"] == channel_box.get())
                picked_room = next((item for item in room_rows if item["room_no"] == room_box.get()), None)
                hour, minute = fields["time"].get().split(":")
                payload = {
                    "stay_type": stay.get(),
                    "room_type_id": picked_type["room_type_id"],
                    "channel_id": picked_channel["channel_id"],
                    "room_id": None if picked_room is None else picked_room["room_id"],
                    "guest_name": fields["name"].get(),
                    "guest_phone": fields["phone"].get(),
                    "date": date.fromisoformat(fields["date"].get().strip()),
                    "clock": time(int(hour), int(minute)),
                    "nights": int(fields["nights"].get() or "1"),
                    "total_price": int(fields["price"].get()) if fields["price"].get().strip() else None,
                    "memo": fields["memo"].get(),
                }
            except (StopIteration, ValueError):
                messagebox.showerror("예약", "날짜, 시간, 숫자 입력을 확인해 주세요.", parent=win)
                return
            self.call(lambda cur: ops.create_reservation(cur, self.user, payload), lambda: (win.destroy(), done()))

        tk.Button(form, text="등록", font=FONT, bg="#1f4e8c", fg="white", command=save).grid(row=11, column=0, columnspan=2, pady=10)

    def page_cleaning(self):
        box = tk.Frame(self.content)
        box.pack(fill="both", expand=True, padx=8, pady=8)
        bar = tk.Frame(self.content, bg="#f4f6f8")
        bar.pack(fill="x", before=box)
        holder = {"tree": None}

        def load():
            for child in box.winfo_children():
                child.destroy()
            with connect() as cur:
                rows = ops.cleaning_tasks(cur, self.user["property_id"])
            for row in rows:
                row["_id"] = row["task_id"]
            holder["tree"] = self.fill_tree(box, [
                ("room_no", "객실", 70),
                ("type_label", "종류", 90),
                ("status_label", "업무", 80),
                ("room_status_label", "객실 상태", 100),
                ("assignee_name", "담당", 80),
                ("request_reason", "사유", 180),
            ], rows)

        def selected():
            tree = holder["tree"]
            if tree is None or not tree.selection():
                messagebox.showinfo("청소", "업무를 선택해 주세요.", parent=self.root)
                return None
            return int(tree.selection()[0])

        def act(cmd):
            task_id = selected()
            if task_id is None:
                return
            value = ""
            if cmd == "clean_start":
                value = simpledialog.askstring("청소", "담당자 이름 (비워도 됩니다)", parent=self.root)
                if value is None:
                    return
            with connect() as cur:
                task = next(row for row in ops.cleaning_tasks(cur, self.user["property_id"]) if int(row["task_id"]) == task_id)
            self.call(lambda cur: room_action(cur, self.user, task["room_id"], cmd, value), load)

        tk.Button(bar, text="새로고침", font=FONT_SM, command=load).pack(side="left", padx=8, pady=6)
        tk.Button(bar, text="청소 시작", font=FONT_SM, command=lambda: act("clean_start")).pack(side="left", padx=4)
        tk.Button(bar, text="청소 완료", font=FONT_SM, command=lambda: act("clean_done")).pack(side="left", padx=4)
        load()

    def popup(self, title, width, height):
        win = tk.Toplevel(self.root)
        win.title(title)
        win.configure(bg="white")
        self.root.update_idletasks()
        x = self.root.winfo_rootx() + max(12, (self.root.winfo_width() - width) // 2)
        y = self.root.winfo_rooty() + max(12, (self.root.winfo_height() - height) // 2)
        win.geometry(f"{width}x{height}+{x}+{y}")
        win.transient(self.root)
        win.lift()
        win.focus_force()
        win.grab_set()
        return win

    def page_price(self):
        bar = tk.Frame(self.content, bg="#f4f6f8")
        bar.pack(fill="x")
        box = tk.Frame(self.content, bg="#e7e9ee")
        box.pack(fill="both", expand=True, padx=8, pady=8)
        holder = {"tree": None}

        def load():
            for child in box.winfo_children():
                child.destroy()
            with connect() as cur:
                rows = ops.pending_prices(cur, self.user["property_id"])
            if not rows:
                tk.Label(box, text="대기 중인 가격 추천이 없습니다.", bg="#e7e9ee", font=FONT_B).pack(anchor="w", padx=16, pady=(16, 4))
                tk.Label(box, text="숙박 가격 설정, 대실 가격 설정에서 날짜별 판매가를 바꿉니다.", bg="#e7e9ee", fg="#445", font=FONT).pack(anchor="w", padx=16)
                holder["tree"] = None
                return
            for row in rows:
                row["_id"] = row["rec_id"]
                row["diff"] = int(row["suggested_price"]) - int(row["current_price"])
            holder["tree"] = self.fill_tree(box, [
                ("target_date", "날짜", 100),
                ("room_type_name", "타입", 100),
                ("stay_label", "종류", 60),
                ("current_price", "현재", 90),
                ("suggested_price", "추천", 90),
                ("diff", "차이", 70),
                ("ai_summary", "근거", 420),
            ], rows, height=14)

        def selected():
            tree = holder["tree"]
            if tree is None or not tree.selection():
                messagebox.showinfo("가격", "추천을 선택해 주세요.", parent=self.root)
                return None
            return int(tree.selection()[0])

        tk.Button(bar, text="새로고침", font=FONT_SM, command=load).pack(side="left", padx=8, pady=6)
        tk.Button(bar, text="적용", font=FONT_SM, command=lambda: self._price_act(selected, ops.apply_price, load)).pack(side="left", padx=4)
        tk.Button(bar, text="무시", font=FONT_SM, command=lambda: self._price_act(selected, ops.ignore_price, load)).pack(side="left", padx=4)
        tk.Button(bar, text="숙박 가격 설정", font=FONT_SM, command=lambda: self.price_sheet_window("STAY", load)).pack(side="left", padx=(12, 4))
        tk.Button(bar, text="대실 가격 설정", font=FONT_SM, command=lambda: self.price_sheet_window("RENT", load)).pack(side="left", padx=4)
        load()

    def _price_act(self, selected, fn, load):
        rec_id = selected()
        if rec_id is None:
            return
        self.call(lambda cur: fn(cur, self.user, rec_id), load)

    def price_sheet_window(self, stay, done):
        title = "숙박 가격 설정" if stay == "STAY" else "대실 가격 설정"
        start = date.today()
        try:
            with connect() as cur:
                grid = ops.price_sheet(cur, self.user["property_id"], stay, start, 7)
        except pymysql.MySQLError as exc:
            messagebox.showerror("가격", str(exc.args[-1]), parent=self.root)
            return
        win = self.popup(title, 980, 420)
        head = tk.Frame(win, bg="#1f4e8c")
        head.pack(fill="x")
        tk.Label(head, text=title, bg="#1f4e8c", fg="white", font=FONT_B).pack(side="left", padx=12, pady=8)
        tk.Label(head, text=f"{start.isoformat()} 부터 7일", bg="#1f4e8c", fg="#d6e4f5", font=FONT_SM).pack(side="right", padx=12)
        table = tk.Frame(win, bg="white")
        table.pack(fill="both", expand=True, padx=12, pady=10)
        tk.Label(table, text="객실 타입", bg="white", font=FONT_SM, width=12, anchor="w").grid(row=0, column=0, padx=4, pady=4, sticky="w")
        days = [start + timedelta(days=offset) for offset in range(7)]
        week = "월화수목금토일"
        for index, day in enumerate(days):
            tk.Label(table, text=f"{day.month}/{day.day} {week[day.weekday()]}", bg="white", font=FONT_SM).grid(row=0, column=index + 1, padx=3)
        fields = []
        for row_index, item in enumerate(grid, start=1):
            room_type = item["room_type"]
            tk.Label(table, text=room_type["name"], bg="white", font=FONT, anchor="w").grid(row=row_index, column=0, sticky="w", padx=4, pady=3)
            for col, cell in enumerate(item["cells"], start=1):
                entry = tk.Entry(table, font=FONT, width=9, justify="right")
                entry.insert(0, str(cell["price"]))
                entry.grid(row=row_index, column=col, padx=3, pady=3)
                fields.append((room_type["room_type_id"], cell["date"], cell["price"], entry))
        if not grid:
            tk.Label(table, text="등록된 객실 타입이 없습니다. 설정에서 타입을 먼저 추가해 주세요.", bg="white", font=FONT).grid(row=1, column=0, columnspan=4, sticky="w")
        foot = tk.Frame(win, bg="#f4f6f8")
        foot.pack(fill="x", side="bottom")
        tk.Label(foot, text="칸의 금액을 고치고 저장합니다. 그대로인 칸은 바꾸지 않습니다.", bg="#f4f6f8", fg="#556", font=FONT_SM).pack(side="left", padx=12, pady=8)

        def save():
            changes = []
            try:
                for room_type_id, day, before, entry in fields:
                    price = int(entry.get().replace(",", "").strip())
                    if price != int(before):
                        changes.append((room_type_id, day, price))
            except ValueError:
                messagebox.showerror("가격", "금액은 숫자로 입력해 주세요.", parent=win)
                return
            self.call(lambda cur: ops.save_price_sheet(cur, self.user, stay, changes), lambda: (win.destroy(), done()))

        tk.Button(foot, text="저장", font=FONT, bg="#1f4e8c", fg="white", command=save).pack(side="right", padx=12, pady=8)
        tk.Button(foot, text="닫기", font=FONT_SM, command=win.destroy).pack(side="right", padx=4)

    def page_sales(self):
        bar = tk.Frame(self.content, bg="#f4f6f8")
        bar.pack(fill="x")
        start = tk.Entry(bar, font=FONT, width=12)
        end = tk.Entry(bar, font=FONT, width=12)
        start.insert(0, (date.today() - timedelta(days=29)).isoformat())
        end.insert(0, date.today().isoformat())
        start.pack(side="left", padx=(8, 4), pady=6)
        end.pack(side="left", padx=4)
        group = ttk.Combobox(bar, values=["date", "channel", "type"], state="readonly", width=10)
        group.set("date")
        group.pack(side="left", padx=4)
        box = tk.Frame(self.content)
        box.pack(fill="both", expand=True, padx=8, pady=8)
        summary = tk.Label(self.content, text="", font=FONT, anchor="w", bg="#e7e9ee")
        summary.pack(fill="x", padx=8, pady=(0, 8))

        def load():
            for child in box.winfo_children():
                child.destroy()
            try:
                f = date.fromisoformat(start.get().strip())
                t = date.fromisoformat(end.get().strip())
            except ValueError:
                messagebox.showerror("매출", "날짜는 YYYY-MM-DD 입니다.", parent=self.root)
                return
            with connect() as cur:
                rows = ops.sales_summary(cur, self.user["property_id"], f, t, group.get())
            total_sales = sum(int(row.get("sales") or 0) for row in rows)
            total_extra = sum(int(row.get("extra") or 0) for row in rows)
            summary.configure(text=f"객실매출 합계 {total_sales:,}원    추가매출 {total_extra:,}원")
            for index, row in enumerate(rows):
                row["_id"] = index
            self.fill_tree(box, [
                ("label", "구분", 140),
                ("cnt", "건수", 70),
                ("sales", "객실매출", 120),
                ("commission", "수수료", 100),
                ("extra", "추가매출", 100),
            ], rows)

        tk.Button(bar, text="조회", font=FONT_SM, command=load).pack(side="left", padx=6)
        load()

    def page_messages(self):
        pane = tk.PanedWindow(self.content, orient="vertical", sashwidth=6, bg="#d5d8de")
        pane.pack(fill="both", expand=True, padx=8, pady=8)
        lists = tk.Frame(pane, bg="#e7e9ee")
        detail = tk.Text(pane, font=FONT, wrap="word", height=8, padx=8, pady=8)
        pane.add(lists, stretch="always")
        pane.add(detail, minsize=140)

        def show(_event=None):
            widget = _event.widget if _event is not None else None
            if widget is None or not widget.selection():
                return
            values = widget.item(widget.selection()[0], "values")
            detail.configure(state="normal")
            detail.delete("1.0", "end")
            detail.insert("1.0", "\n".join(str(item) for item in values))
            detail.configure(state="disabled")

        def load():
            for child in lists.winfo_children():
                child.destroy()
            with connect() as cur:
                sms, notes = ops.messages(cur, self.user["property_id"])
            left = tk.Frame(lists)
            right = tk.Frame(lists)
            left.pack(side="left", fill="both", expand=True)
            right.pack(side="left", fill="both", expand=True, padx=(8, 0))
            tk.Label(left, text="문자 기록", font=FONT_B, bg="#e7e9ee").pack(anchor="w")
            tk.Label(right, text="화면 알림", font=FONT_B, bg="#e7e9ee").pack(anchor="w")
            for index, row in enumerate(sms):
                row["_id"] = f"s{index}"
            for index, row in enumerate(notes):
                row["_id"] = f"n{index}"
            sms_tree = self.fill_tree(left, [("sent_at", "시각", 120), ("sms_type", "종류", 110), ("result", "결과", 70), ("content", "내용", 360)], sms, height=12)
            note_tree = self.fill_tree(right, [("created_at", "시각", 120), ("noti_type", "종류", 120), ("message", "내용", 360)], notes, height=12)
            sms_tree.bind("<<TreeviewSelect>>", show)
            note_tree.bind("<<TreeviewSelect>>", show)

        bar = tk.Frame(self.content, bg="#f4f6f8")
        bar.pack(fill="x", before=pane)
        tk.Button(bar, text="새로고침", font=FONT_SM, command=load).pack(side="left", padx=8, pady=6)
        tk.Button(bar, text="알림 모두 읽음", font=FONT_SM, command=lambda: self.call(lambda cur: ops.read_messages(cur, self.user["property_id"]), load)).pack(side="left")
        tk.Label(bar, text="줄을 누르면 아래에 내용 전체가 나옵니다.", bg="#f4f6f8", fg="#667", font=FONT_SM).pack(side="left", padx=8)
        load()

    def page_logs(self):
        box = tk.Frame(self.content)
        box.pack(fill="both", expand=True, padx=8, pady=8)
        with connect() as cur:
            rows = ops.change_logs(cur, self.user["property_id"])
        for index, row in enumerate(rows):
            row["_id"] = row["log_id"]
        self.fill_tree(box, [
            ("changed_at", "시각", 120),
            ("target_type", "대상", 110),
            ("field_name", "항목", 180),
            ("before_value", "이전", 160),
            ("after_value", "이후", 160),
        ], rows, height=22)

    def page_handover(self):
        bar = tk.Frame(self.content, bg="#f4f6f8")
        bar.pack(fill="x")
        text = tk.Text(bar, font=FONT, height=3, width=50)
        text.pack(side="left", padx=8, pady=6)
        box = tk.Frame(self.content)
        box.pack(fill="both", expand=True, padx=8, pady=8)
        holder = {"tree": None}

        def load():
            for child in box.winfo_children():
                child.destroy()
            with connect() as cur:
                rows = ops.handovers(cur, self.user["property_id"])
            for row in rows:
                row["_id"] = row["handover_id"]
                row["state"] = "확인" if row.get("confirmed_at") else "미확인"
            holder["tree"] = self.fill_tree(box, [
                ("created_at", "작성", 120),
                ("writer_name", "작성자", 80),
                ("state", "상태", 70),
                ("content", "내용", 420),
            ], rows)

        def confirm():
            tree = holder["tree"]
            if tree is None or not tree.selection():
                messagebox.showinfo("인수인계", "항목을 선택해 주세요.", parent=self.root)
                return
            handover_id = int(tree.selection()[0])
            self.call(lambda cur: ops.confirm_handover(cur, self.user, handover_id), load)

        tk.Button(bar, text="남기기", font=FONT_SM, command=lambda: self.call(lambda cur: ops.add_handover(cur, self.user, text.get("1.0", "end")), load)).pack(side="left", padx=4)
        tk.Button(bar, text="선택 확인", font=FONT_SM, command=confirm).pack(side="left", padx=4)
        load()

    def page_settings(self):
        book = ttk.Notebook(self.content)
        book.pack(fill="both", expand=True, padx=8, pady=8)
        operate = tk.Frame(book, bg="#e7e9ee")
        types_tab = tk.Frame(book, bg="#e7e9ee")
        rooms_tab = tk.Frame(book, bg="#e7e9ee")
        clean_tab = tk.Frame(book, bg="#e7e9ee")
        book.add(operate, text="운영")
        book.add(types_tab, text="객실 타입")
        book.add(rooms_tab, text="객실")
        book.add(clean_tab, text="청소 직원")
        self._settings_operate(operate)
        self._settings_types(types_tab)
        self._settings_rooms(rooms_tab)
        self._settings_cleaners(clean_tab)

    def _settings_operate(self, parent):
        with connect() as cur:
            prop = ops.property_of(cur, self.user["property_id"])
        form = tk.Frame(parent, bg="white", highlightbackground="#c5c9ce", highlightthickness=1)
        form.pack(fill="x", padx=12, pady=12)
        tk.Label(form, text="운영 설정", bg="white", font=FONT_B).grid(row=0, column=0, columnspan=2, sticky="w", padx=12, pady=(10, 6))
        labels = [
            ("name", "숙소 이름"), ("phone", "대표 전화"),
            ("biz_day_start_hour", "영업일 마감(시)"), ("rent_hours", "대실 시간"),
            ("rent_open_hour", "대실 시작(시)"), ("rent_close_hour", "대실 마감(시)"),
            ("checkin_time", "숙박 입실"), ("checkout_time", "숙박 퇴실"),
            ("extend_unit_min", "연장 단위(분)"), ("clean_minutes", "청소 간격(분)"),
            ("noshow_hours", "노쇼(시간)"), ("alert_rate", "가격 경고(%)"),
        ]
        entries = {}
        for index, (key, title) in enumerate(labels):
            row = 1 + index // 2
            col = (index % 2) * 2
            tk.Label(form, text=title, bg="white", font=FONT, width=16, anchor="e").grid(row=row, column=col, sticky="e", padx=(12, 6), pady=4)
            entry = tk.Entry(form, font=FONT, width=24)
            entry.grid(row=row, column=col + 1, sticky="w", pady=4)
            entry.insert(0, self.cell(prop.get(key)))
            entries[key] = entry
        tk.Label(form, text="대실 시작·마감은 영업시입니다. 24는 자정, 25는 다음날 1시입니다.", bg="white", fg="#667", font=FONT_SM).grid(row=8, column=0, columnspan=4, sticky="w", padx=12, pady=(4, 0))

        def save():
            try:
                payload = {key: entries[key].get().strip() for key, _title in labels}
                for key in ("biz_day_start_hour", "rent_open_hour", "rent_close_hour", "rent_hours", "extend_unit_min", "clean_minutes", "noshow_hours"):
                    payload[key] = int(payload[key])
            except ValueError:
                messagebox.showerror("설정", "숫자 항목을 확인해 주세요.", parent=self.root)
                return
            self.call(lambda cur: ops.save_settings(cur, self.user, payload), lambda: self.open_page("settings"))

        tk.Button(form, text="운영 설정 저장", font=FONT, bg="#1f4e8c", fg="white", command=save).grid(row=9, column=0, columnspan=2, sticky="w", padx=12, pady=12)

    def _settings_types(self, parent):
        bar = tk.Frame(parent, bg="#f4f6f8")
        bar.pack(fill="x")
        box = tk.Frame(parent)
        box.pack(fill="both", expand=True, padx=8, pady=8)
        holder = {"tree": None, "rows": []}

        def load():
            for child in box.winfo_children():
                child.destroy()
            with connect() as cur:
                rows = ops.room_types(cur, self.user["property_id"])
            holder["rows"] = rows
            for row in rows:
                row["_id"] = row["room_type_id"]
            holder["tree"] = self.fill_tree(box, [
                ("name", "타입", 120),
                ("rent_price", "대실", 90),
                ("stay_price", "숙박", 90),
                ("extend_price", "연장", 90),
                ("capacity", "인원", 60),
                ("min_price", "최저", 90),
                ("max_price", "최고", 90),
                ("room_count", "객실 수", 70),
            ], rows, height=16)

        def current():
            tree = holder["tree"]
            if tree is None or not tree.selection():
                messagebox.showinfo("객실 타입", "타입을 선택해 주세요.", parent=self.root)
                return None
            picked = int(tree.selection()[0])
            return next(row for row in holder["rows"] if int(row["room_type_id"]) == picked)

        def edit():
            row = current()
            if row is not None:
                self.type_form(row, load)

        tk.Button(bar, text="추가", font=FONT_SM, command=lambda: self.type_form(None, load)).pack(side="left", padx=8, pady=6)
        tk.Button(bar, text="수정", font=FONT_SM, command=edit).pack(side="left", padx=4)
        tk.Button(bar, text="삭제", font=FONT_SM, command=lambda: self._delete_type(current(), load)).pack(side="left", padx=4)
        load()

    def _delete_type(self, row, done):
        if row is None:
            return
        if not messagebox.askyesno("객실 타입", f"{row['name']} 타입을 삭제할까요?", parent=self.root):
            return
        self.call(lambda cur: ops.delete_room_type(cur, self.user, row["room_type_id"]), done)

    def type_form(self, row, done):
        win = tk.Toplevel(self.root)
        win.title("객실 타입 수정" if row else "객실 타입 추가")
        win.transient(self.root)
        names = [
            ("name", "이름"), ("rent_price", "대실"), ("stay_price", "숙박"), ("extend_price", "연장"),
            ("capacity", "기준 인원"), ("min_price", "최저가"), ("max_price", "최고가"), ("sort_order", "표시 순서"),
        ]
        entries = {}
        for index, (key, label) in enumerate(names):
            tk.Label(win, text=label, font=FONT).grid(row=index, column=0, sticky="e", padx=8, pady=3)
            entry = tk.Entry(win, font=FONT, width=22)
            entry.grid(row=index, column=1, padx=8, pady=3)
            if row and row.get(key) is not None:
                entry.insert(0, self.cell(row.get(key)))
            entries[key] = entry
        if not row:
            entries["extend_price"].insert(0, "10000")
            entries["capacity"].insert(0, "2")
            entries["sort_order"].insert(0, "0")

        def save():
            payload = {key: entries[key].get().strip() for key, _label in names}
            if row:
                self.call(lambda cur: ops.update_room_type(cur, self.user, row["room_type_id"], payload), lambda: (win.destroy(), done()))
            else:
                self.call(lambda cur: ops.add_room_type(cur, self.user, payload), lambda: (win.destroy(), done()))

        tk.Button(win, text="저장", font=FONT, bg="#1f4e8c", fg="white", command=save).grid(row=len(names), column=0, columnspan=2, pady=10)

    def _settings_rooms(self, parent):
        bar = tk.Frame(parent, bg="#f4f6f8")
        bar.pack(fill="x")
        box = tk.Frame(parent)
        box.pack(fill="both", expand=True, padx=8, pady=8)
        holder = {"tree": None, "rows": []}

        def load():
            for child in box.winfo_children():
                child.destroy()
            with connect() as cur:
                rows = ops.rooms(cur, self.user["property_id"])
            holder["rows"] = rows
            for row in rows:
                row["_id"] = row["room_id"]
                row["status_label"] = room_status(row.get("status"))
            holder["tree"] = self.fill_tree(box, [
                ("floor", "층", 50),
                ("room_no", "객실", 80),
                ("room_type_name", "타입", 120),
                ("status_label", "상태", 120),
                ("block_reason", "판매중지 사유", 280),
            ], rows, height=16)

        def current():
            tree = holder["tree"]
            if tree is None or not tree.selection():
                messagebox.showinfo("객실", "객실을 선택해 주세요.", parent=self.root)
                return None
            picked = int(tree.selection()[0])
            return next(row for row in holder["rows"] if int(row["room_id"]) == picked)

        def edit():
            row = current()
            if row is not None:
                self.room_form(row, load)

        tk.Button(bar, text="추가", font=FONT_SM, command=lambda: self.room_form(None, load)).pack(side="left", padx=8, pady=6)
        tk.Button(bar, text="수정", font=FONT_SM, command=edit).pack(side="left", padx=4)
        tk.Button(bar, text="삭제", font=FONT_SM, command=lambda: self._delete_room(current(), load)).pack(side="left", padx=4)
        tk.Label(bar, text="예약이나 청소 기록이 있는 객실은 삭제되지 않습니다.", bg="#f4f6f8", fg="#667", font=FONT_SM).pack(side="left", padx=8)
        load()

    def _delete_room(self, row, done):
        if row is None:
            return
        if not messagebox.askyesno("객실", f"{row['room_no']}호를 삭제할까요?", parent=self.root):
            return
        self.call(lambda cur: ops.delete_room(cur, self.user, row["room_id"]), done)

    def room_form(self, row, done):
        with connect() as cur:
            types = ops.room_types(cur, self.user["property_id"])
        win = tk.Toplevel(self.root)
        win.title("객실 수정" if row else "객실 추가")
        win.transient(self.root)
        tk.Label(win, text="객실 타입", font=FONT).grid(row=0, column=0, sticky="e", padx=8, pady=4)
        box = ttk.Combobox(win, values=[item["name"] for item in types], state="readonly", width=20)
        box.grid(row=0, column=1, padx=8, pady=4)
        if row:
            box.set(row.get("room_type_name") or "")
        elif types:
            box.set(types[0]["name"])
        tk.Label(win, text="층", font=FONT).grid(row=1, column=0, sticky="e", padx=8, pady=4)
        floor = tk.Entry(win, font=FONT, width=22)
        floor.grid(row=1, column=1, padx=8, pady=4)
        floor.insert(0, self.cell(row.get("floor")) if row else "1")
        tk.Label(win, text="객실 번호", font=FONT).grid(row=2, column=0, sticky="e", padx=8, pady=4)
        number = tk.Entry(win, font=FONT, width=22)
        number.grid(row=2, column=1, padx=8, pady=4)
        if row:
            number.insert(0, row.get("room_no") or "")

        def save():
            try:
                picked = next(item for item in types if item["name"] == box.get())
            except StopIteration:
                messagebox.showerror("객실", "객실 타입을 선택해 주세요.", parent=win)
                return
            if row:
                self.call(
                    lambda cur: ops.update_room(cur, self.user, row["room_id"], picked["room_type_id"], floor.get(), number.get()),
                    lambda: (win.destroy(), done()),
                )
            else:
                self.call(
                    lambda cur: ops.add_room(cur, self.user, picked["room_type_id"], floor.get(), number.get()),
                    lambda: (win.destroy(), done()),
                )

        tk.Button(win, text="저장", font=FONT, bg="#1f4e8c", fg="white", command=save).grid(row=3, column=0, columnspan=2, pady=10)

    def _settings_cleaners(self, parent):
        bar = tk.Frame(parent, bg="#f4f6f8")
        bar.pack(fill="x")
        box = tk.Frame(parent)
        box.pack(fill="both", expand=True, padx=8, pady=8)

        def load():
            for child in box.winfo_children():
                child.destroy()
            with connect() as cur:
                rows = ops.cleaners(cur, self.user["property_id"])
            for row in rows:
                row["_id"] = row["member_id"]
            self.fill_tree(box, [
                ("name", "이름", 120),
                ("login_id", "아이디(연락처)", 160),
                ("phone", "전화", 140),
            ], rows, height=16)

        tk.Button(bar, text="계정 발급", font=FONT_SM, command=lambda: self.add_cleaner_form(load)).pack(side="left", padx=8, pady=6)
        load()

    def add_cleaner_form(self, done=None):
        win = tk.Toplevel(self.root)
        win.title("청소 직원")
        win.transient(self.root)
        name = tk.Entry(win, font=FONT, width=24)
        phone = tk.Entry(win, font=FONT, width=24)
        password = tk.Entry(win, font=FONT, width=24, show="*")
        for label, entry in (("이름", name), ("연락처(아이디)", phone), ("비밀번호", password)):
            tk.Label(win, text=label, font=FONT).pack(anchor="w", padx=12, pady=(8, 0))
            entry.pack(padx=12, pady=3)

        def save():
            refresh = done or (lambda: self.open_page("settings"))
            self.call(lambda cur: ops.add_cleaner(cur, self.user, name.get(), phone.get(), password.get()), lambda: (win.destroy(), refresh()))

        tk.Button(win, text="발급", font=FONT, bg="#1f4e8c", fg="white", command=save).pack(pady=10)

    def mainloop(self):
        self.root.mainloop()


def main():
    HotelApp().mainloop()
