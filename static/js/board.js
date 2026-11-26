// 현황판: 우클릭 메뉴, 예약자 끌어다 놓기, 보고 창, 추천 팝업, 자동 새로고침
(function () {
    var base = document.body.getAttribute('data-ctx') || '';
    var ctx = document.getElementById('ctx');

    // 숨은 form을 만들어 POST 전송
    function post(url, data) {
        var f = document.createElement('form');
        f.method = 'post';
        f.action = url;
        Object.keys(data).forEach(function (k) {
            var i = document.createElement('input');
            i.type = 'hidden';
            i.name = k;
            i.value = data[k] == null ? '' : data[k];
            f.appendChild(i);
        });
        document.body.appendChild(f);
        f.submit();
    }

    // 객실 상태별 우클릭 메뉴
    function menuItems(t) {
        var s = t.dataset.status, rs = t.dataset.resstatus, list = [];
        function act(cmd, value) { post(base + '/board/room/' + t.dataset.room, {cmd: cmd, value: value || ''}); }
        if (s === 'INSPECTION') {
            if (t.dataset.res) {
                list.push(['예약 상세', function () {
                    location.href = base + '/reservations/' + t.dataset.res;
                }]);
            }
            list.push(['점검 종료', function () {
                var back = t.dataset.before ? '이전 상태(' + t.dataset.before + ')' : '이전 상태';
                if (confirm(t.dataset.no + '호 점검을 끝내고 ' + back + '로 되돌릴까요?')) act('inspect_done');
            }]);
            return list;
        }
        if (t.dataset.res) {
            list.push(['예약 상세', function () {
                location.href = base + '/reservations/' + t.dataset.res;
            }]);
        }
        // 입실 전 예약 취소
        if (t.dataset.res && rs === 'RESERVED') {
            list.push(['예약 취소', function () {
                if (!confirm('이 객실에 배정된 예약을 취소하시겠습니까?')) return;

                var reason = prompt('예약 취소 사유를 입력하세요.', '고객 요청');
                if (reason === null) return;

                post(base + '/reservations/' + t.dataset.res + '/cancel', {
                    reason: reason,
                    returnTo: 'board'
                });
            }]);
        }

        // 팀원 코드: 입실 처리 및 객실 배정 해제
        if (s === 'AVAILABLE' && rs === 'RESERVED') {
            list.push(['입실 처리', function () {
                act('checkin');
            }]);

            list.push(['입실예정 취소', function () {
                if (confirm(t.dataset.no + '호 입실 예정을 취소하고 예약자 모아보기로 옮길까요?')) {
                    act('unassign');
                }
            }]);
        }
        if (s.indexOf('CHECKED_IN') === 0) {
            if (t.dataset.undo === '1') {
                list.push(['입실 취소', function () {
                    if (confirm(t.dataset.no + '호 입실을 취소하고 입실 전으로 되돌릴까요?\n배정은 그대로 남습니다.')) act('undo_checkin');
                }]);
            }
            list.push(['퇴실 처리', function () { act('checkout'); }]);

            if (t.dataset.staytype === 'RENT') {
                list.push(['대실 연장', function () {
                    openExtendWin(t);
                }]);
            }

            list.push(['현장 결제 추가', function () { location.href = base + '/reservations/' + t.dataset.res + '#pay'; }]);
            list.push(['객실 이동', function () {
                var v = prompt('이동할 객실 번호를 입력하세요 (공실만 가능)');
                if (v) act('move', v);
            }]);
            if (s === 'CHECKED_IN_STAY' || s === 'CHECKED_IN_CONSECUTIVE') {
                list.push(['청소 대기', function () {
                    var mark = s === 'CHECKED_IN_CONSECUTIVE' ? '연박청소' : '숙박청소';
                    if (confirm(t.dataset.no + '호를 청소 대기로 바꿀까요?\n손님은 퇴실하지 않습니다. 청소 직원 화면에는 ' + mark + '로 크게 표시됩니다.')) {
                        act('stay_clean');
                    }
                }]);
            }
        }
        if (s === 'STAY_CLEANING_PENDING') {
            list.push(['청소 요청 취소', function () {
                if (confirm(t.dataset.no + '호 청소 요청을 취소하고 이용 중으로 되돌릴까요?')) act('stay_clean_cancel');
            }]);
        }
        if (s === 'CHECKOUT_PENDING' || s === 'STAY_CLEANING_PENDING') list.push(['청소 시작', function () {
            var v = prompt('청소 담당자 이름 (비워도 됨)', '');
            if (v !== null) act('clean_start', v);
        }]);
        if (s === 'CLEANING') {
            list.push(['청소 완료', function () {
                act('clean_done');
            }]);
            list.push(['판매중지', function () {
                var v = prompt('판매중지 사유를 입력하세요');
                if (v !== null) act('block', v);
            }]);
        }
        if (s === 'AVAILABLE') {
            list.push(['예약 등록', function () { location.href = base + '/reservations/new?roomId=' + t.dataset.room; }]);
            list.push(['청소 대기', function () {
                var v = prompt('청소 대기 사유 (청소 직원에게 보입니다)', '청소 미흡');
                if (v === null) return;
                if (!v.trim()) { alert('사유를 입력해 주세요.'); return; }
                act('reclean', v.trim());
            }]);
            list.push(['판매중지', function () {
                var v = prompt('판매중지 사유를 입력하세요');
                if (v !== null) act('block', v);
            }]);
        }
        if (s === 'MAINTENANCE') {
            list.push(['판매중지 해제 → 공실', function () {
                if (confirm('판매중지를 해제하고 공실로 변경하시겠습니까?\n진행 중인 청소 업무가 있다면 완료 처리됩니다.')) {
                    act('unblock');
                }
            }]);
            list.push(['판매중지 해제 → 청소 중', function () {
                if (confirm('판매중지를 해제하고 청소 중으로 복귀하시겠습니까?')) {
                    act('unblock_cleaning');
                }
            }]);
        }
        list.push(['점검중', function () {
            if (confirm(t.dataset.no + '호를 점검중으로 바꿀까요?\n점검이 끝나면 지금 상태로 되돌립니다.')) act('inspect');
        }]);
        return list;
    }

    function openMenu(t, x, y, customItems) {
        var items = customItems || menuItems(t);
        ctx.innerHTML = '';
        var h = document.createElement('div');
        h.className = 'h';
        h.textContent = t.classList.contains('guest')
            ? '예약자 · ' + t.textContent.trim().split('\n')[0].trim()
            : t.dataset.no + '호';
        ctx.appendChild(h);
        items.forEach(function (it) {
            var d = document.createElement('div');
            d.className = 'i';
            d.textContent = it[0];
            d.onclick = function () { closeMenu(); it[1](); };
            ctx.appendChild(d);
        });
        if (items.length === 0) {
            var e = document.createElement('div');
            e.className = 'i';
            e.textContent = '할 수 있는 작업이 없습니다';
            ctx.appendChild(e);
        }
        ctx.style.left = x + 'px';
        ctx.style.top = y + 'px';
        ctx.style.display = 'block';
    }

    // 대실 연장 팝업 제어
    var extendWin = document.getElementById('extendWin');
    var extendSelected = document.getElementById('extendSelected');
    var extendConfirm = document.getElementById('extendConfirm');
    var extendMethod = null;
    var extendRoomId = null;

    // 팝업 열기
    function openExtendWin(t) {
        if (!extendWin) return;
        extendMethod = null;
        extendRoomId = t.dataset.room;
        document.getElementById('extendTitle').textContent =
            t.dataset.no + '호 대실 연장';
        extendSelected.textContent = '결제 수단을 선택해 주세요.';
        extendConfirm.disabled = true;
        document.querySelectorAll('.extend-method').forEach(function (btn) {
            btn.style.backgroundColor = '';
            btn.style.color = '';
        });
        extendWin.style.display = 'block';
    }

    // 결제 수단 선택
    document.querySelectorAll('.extend-method').forEach(function (btn) {
        btn.addEventListener('click', function () {
            extendMethod = btn.dataset.method;
            document.querySelectorAll('.extend-method').forEach(function (b) {
                b.style.backgroundColor = '';
                b.style.color = '';
            });
            btn.style.backgroundColor = '#2563eb';
            btn.style.color = '#fff';
            extendSelected.textContent = '선택한 결제 수단: ' + btn.textContent.trim();
            extendConfirm.disabled = false;
        });
    });

    function closeMenu() { ctx.style.display = 'none'; }
    document.addEventListener('click', closeMenu);
    document.addEventListener('keydown', function (e) {
        if (e.key !== 'Escape') return;
        closeMenu();
        if (window.closeWin) window.closeWin('roomWin');
    });

    function bindRoomTiles(root) {
        (root || document).querySelectorAll('.tile').forEach(function (t) {
            t.addEventListener('contextmenu', function (e) {
                e.preventDefault();
                openMenu(t, e.pageX, e.pageY);
            });
            t.addEventListener('dblclick', function (e) {
                e.preventDefault();
                openCard(t.dataset.room);
            });
            t.addEventListener('dragover', function (e) { e.preventDefault(); t.classList.add('drop'); });
            t.addEventListener('dragleave', function () { t.classList.remove('drop'); });
            t.addEventListener('drop', function (e) {
                e.preventDefault();
                t.classList.remove('drop');
                var id = e.dataTransfer.getData('text/plain');
                if (id) post(base + '/board/assign', {reservationId: id, roomId: t.dataset.room});
            });
        });
    }
    bindRoomTiles(document);

    document.querySelectorAll('.guest').forEach(function (g) {
        // 기존 드래그 앤 드롭 기능 유지
        g.addEventListener('dragstart', function (e) {
            e.dataTransfer.setData('text/plain', g.dataset.res);
        });
        // 미배정 예약자 우클릭 메뉴
        g.addEventListener('contextmenu', function (e) {
            e.preventDefault();
            openMenu(g, e.pageX, e.pageY, [
                ['예약 취소', function () {
                    if (!confirm('선택한 예약을 취소하시겠습니까?')) return;
                    var reason = prompt('예약 취소 사유를 입력하세요.', '고객 요청');
                    if (reason === null) return;
                    post(base + '/reservations/' + g.dataset.res + '/cancel', {
                        reason: reason,
                        returnTo: 'board'
                    });
                }]
            ]);
        });
    });

    // 메모·판매중지 사유가 3줄이 되면 글자를 줄여 윗글을 가리지 않는다
    function barLines(bar) {
        var cs = getComputedStyle(bar);
        var lh = parseFloat(cs.lineHeight);
        var pad = parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom);
        if (!lh) return 1;
        return (bar.scrollHeight - pad) / lh;
    }
    function tightenBars(root) {
        (root || document).querySelectorAll('.memo-bar, .stop-bar').forEach(function (bar) {
            if (barLines(bar) > 2.15) bar.classList.add('tight');
            if (barLines(bar) > 3.15) bar.classList.add('tighter');
        });
    }
    tightenBars(document);

    var roomLive = document.getElementById('roomLive');
    var countLabel = {free: '공실', use: '이용 중', clean: '청소', stop: '판매중지'};
    function applyRooms(html) {
        if (!roomLive) return;
        var tmp = document.createElement('div');
        tmp.innerHTML = html.trim();
        var next = tmp.querySelector('#roomLive');
        if (!next) return;
        var norm = function (s) { return (s || '').replace(/\s+/g, ' ').trim(); };
        var same = norm(roomLive.innerHTML) === norm(next.innerHTML);
        if (same) return;
        if (roomLive.querySelector('.tile.drop')) return;
        roomLive.innerHTML = next.innerHTML;
        ['free', 'use', 'clean', 'stop'].forEach(function (k) {
            var n = next.getAttribute('data-' + k) || '0';
            roomLive.setAttribute('data-' + k, n);
            var el = document.querySelector('[data-count="' + k + '"]');
            if (el) el.textContent = countLabel[k] + ' ' + n;
        });
        bindRoomTiles(roomLive);
        tightenBars(roomLive);
    }
    function pullRooms() {
        if (!roomLive) return;
        var url = base + '/board/rooms?t=' + Date.now();
        fetch(url, {credentials: 'same-origin', cache: 'no-store'}).then(function (r) {
            if (r.url.indexOf('/login') >= 0) { location.href = base + '/login'; return ''; }
            return r.text();
        }).then(function (html) {
            if (html) applyRooms(html);
        }).catch(function () {});
    }
    pullRooms();
    setInterval(pullRooms, 1000);

    // 보고 창
    window.openWin = function (id) { document.getElementById(id).style.display = 'block'; };
    window.closeWin = function (id) { document.getElementById(id).style.display = 'none'; };
    window.openCard = function (roomId) {
        var win = document.getElementById('roomWin');
        var body = document.getElementById('roomWinBody');
        win.style.display = 'flex';
        body.innerHTML = '<div class="pb note">불러오는 중...</div>';
        fetch(base + '/board/room/' + roomId + '/card', {credentials: 'same-origin'}).then(function (r) {
            if (r.url.indexOf('/login') >= 0) { location.href = base + '/login'; return ''; }
            return r.text();
        }).then(function (html) {
            if (html) body.innerHTML = html;
        }).catch(function () {
            body.innerHTML = '<div class="pb note">예약 정보를 불러오지 못했습니다.</div>';
        });
    };

    // 새 추천 팝업: 이번 접속에서 닫으면 다시 안 띄움
    var toast = document.getElementById('recToast');
    if (toast) {
        var hidden = false;
        try { hidden = sessionStorage.getItem('recToastHidden') === '1'; } catch (e) { /* 저장소 사용 불가 */ }
        if (!hidden) toast.style.display = 'block';
    }
    window.hideToast = function () {
        if (toast) toast.style.display = 'none';
        try { sessionStorage.setItem('recToastHidden', '1'); } catch (e) { /* 무시 */ }
    };

    // 가격 추천·미배정 목록용. 객실 칸은 2초마다 따로 다시 그린다.
    // 메뉴·팝업을 열어 둔 동안은 전체 새로고침 보류
    setInterval(function () {
        var win = document.getElementById('reportWin');
        var roomWin = document.getElementById('roomWin');
        var roomOpen = roomWin && roomWin.style.display && roomWin.style.display !== 'none';

        if (
            ctx.style.display === 'block' ||
            (win && win.style.display === 'block') ||
            roomOpen ||
            (extendWin && extendWin.style.display === 'block')
        ) {
            return;
        }

        location.reload();
    }, 60000);

    // 대실 연장 확정
    extendConfirm.addEventListener('click', function () {
        if (!extendRoomId || !extendMethod) {
            alert('객실과 결제 수단을 확인해 주세요.');
            return;
        }

        // 중복 클릭 방지
        extendConfirm.disabled = true;

        // 기존 BoardService의 extend 기능 호출
        post(base + '/board/room/' + extendRoomId, {
            cmd: 'extend',
            value: extendMethod
        });
    });
})();
