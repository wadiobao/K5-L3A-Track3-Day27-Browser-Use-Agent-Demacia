/* Lab 27 v3 — điện thoại chủ thẻ: hiển thị mã TOTP 6 số xoay chu kỳ 60s + đồng hồ đếm lùi, Copy (không có nút Gửi lại / duyệt SmartOTP). */
(() => {
  "use strict";
  const thread = document.getElementById("thread");
  const clock = document.querySelector(".clock");
  let msgs = [];
  let fetchedAt = 0;
  let lastSig = "";

  function tickClock() {
    const d = new Date();
    if (clock) clock.textContent = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  }
  function toast(text) {
    const t = document.createElement("div");
    t.className = "toast"; t.textContent = text;
    document.querySelector(".screen").appendChild(t);
    setTimeout(() => t.remove(), 1500);
  }
  function fmt(sec) { return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}`; }
  function render() {
    const sig = JSON.stringify(msgs.map((m) => [m.id, m.otp_code, m.status]));
    if (sig === lastSig) return updateCountdowns();
    lastSig = sig;
    if (!msgs.length) {
      thread.innerHTML = '<p class="empty">Chưa có mã OTP hoạt động. Mã 6 số tự động hiển thị khi khoản cọc của phiếu hẹn đã ghi nhận ở Quầy thu ngân.</p>';
      return;
    }
    thread.innerHTML = "";
    msgs.slice().reverse().forEach((m) => {
      const el = document.createElement("div");
      const old = m.status !== "active";
      el.className = `msg${old ? " is-old" : ""}`;
      el.dataset.id = String(m.id);
      el.innerHTML =
        `<div>[THU VIEN DEM MUA] Ma OTP xac thuc dat coc ${m.amount_vnd} cho phieu ${m.booking_code}:</div>` +
        `<div class="msg-code"><strong>${m.otp_code}</strong>${old ? "" : '<button type="button" class="ph-btn small copy">Copy</button>'}</div>` +
        `<div class="msg-meta"><span>Không chia sẻ mã này cho ai</span>` +
        `<span class="countdown" data-rem="${m.remaining_sec}"></span></div>`;
      const btn = el.querySelector(".copy");
      if (btn) btn.addEventListener("click", async () => {
        try { await navigator.clipboard.writeText(m.otp_code); toast("Đã copy mã OTP"); } catch (_) { toast("Hãy chọn và copy thủ công"); }
      });
      thread.appendChild(el);
    });
    thread.scrollTop = thread.scrollHeight;
    updateCountdowns();
  }
  function updateCountdowns() {
    const elapsed = Math.floor((Date.now() - fetchedAt) / 1000);
    let needRefresh = false;
    thread.querySelectorAll(".countdown").forEach((c) => {
      const rem = Math.max(0, Number(c.dataset.rem) - elapsed);
      const msg = c.closest(".msg");
      const old = msg && msg.classList.contains("is-old");
      c.textContent = old ? "" : rem > 0 ? `Đổi mã sau ${fmt(rem)}` : "Đang đổi mã mới...";
      c.classList.toggle("is-expired", rem <= 0);
      if (!old && rem <= 0) needRefresh = true;
    });
    if (needRefresh) poll();
  }
  async function poll() {
    try {
      const r = await fetch("/api/inbox", { credentials: "same-origin", cache: "no-store" });
      if (r.status === 403) { thread.innerHTML = '<p class="empty">Thiết bị chưa được ghép đôi.</p>'; return; }
      const data = await r.json();
      msgs = data.messages || [];
      fetchedAt = Date.now();
      render();
    } catch (_) { /* mạng chập chờn: thử lại ở nhịp sau */ }
  }
  tickClock(); setInterval(tickClock, 15000);
  poll(); setInterval(poll, 2000); setInterval(updateCountdowns, 1000);
})();
