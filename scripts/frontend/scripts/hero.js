// 首頁的時間尺：把年度小限的扇區、年主星與游標從十二年前移到訪客今天的日期，只跑一次。
// 小限十二年回到同一個星座，所以扇區剛好繞盤一圈。
// 日期只在本頁使用，不送出、不儲存。沒有這支腳本時，頁面上是靜態的範例年份。
(() => {
  "use strict";
  const figure = document.querySelector(".hw");
  if (!figure) return;
  const find = (selector) => figure.querySelector(selector);
  const born = figure.dataset.born;
  const starts = figure.dataset.starts.split(",").map((day, age) =>
    `${Number(born.slice(0, 4)) + age}-${day.slice(0, 2)}-${day.slice(2)}`);
  const turns = figure.dataset.turns.split(",").map((turn) => turn.split(":"));
  const sector = find(".hw-sector");
  const bodies = figure.querySelectorAll(".hw-body");
  const cursor = find(".hw-cursor");
  const time = (iso) => Date.parse(`${iso}T00:00:00Z`);
  const first = time("1990-01-01");
  const span = time("2070-01-01") - first;
  const now = new Date();
  const two = (n) => String(n).padStart(2, "0");
  const today = `${now.getFullYear()}-${two(now.getMonth() + 1)}-${two(now.getDate())}`;
  const end = Math.max(time(born), time(today));
  let shown = -1;
  const ageAt = (moment) => {
    let age = 0;
    while (age + 1 < starts.length && time(starts[age + 1]) <= moment) age += 1;
    return age;
  };
  const show = (moment, label) => {
    const x = Math.min(1000, Math.max(0, (1000 * (moment - first)) / span));
    cursor.setAttribute("transform", `translate(${x.toFixed(1)} 0)`);
    find(".hw-when").textContent = label;
    const age = ageAt(moment);
    if (age === shown) return;
    shown = age;
    const turn = age % 12;
    const [sign, key, lord] = turns[turn];
    sector.setAttribute("transform", `rotate(${-30 * turn})`);
    bodies.forEach((body) => body.classList.toggle("is-lord", body.dataset.body === key));
    find(".hw-age").textContent = `${age} 歲`;
    find(".hw-signname").textContent = sign;
    find(".hw-lordname").textContent = lord;
  };

  let frame = 0;
  let done = false;
  const finish = () => {
    if (done) return;
    done = true;
    cancelAnimationFrame(frame);
    document.removeEventListener("visibilitychange", hidden);
    show(end, "今天");
    const art = find(".hw-art");
    art.setAttribute("aria-label", art.getAttribute("aria-label").replace(/：.*$/,
      `：今天 ${find(".hw-age").textContent}，小限在${find(".hw-signname").textContent}，年主星${find(".hw-lordname").textContent}。`));
  };
  function hidden() {
    if (document.hidden) finish();
  }

  // 等盤畫完（.hw-time 的淡入結束）才開始掃；沒有動畫（減少動態、不支援）或分頁在背景就直接是今天。
  const [intro] = find(".hw-time").getAnimations?.() ?? [];
  if (!intro || document.hidden) {
    finish();
    return;
  }
  document.addEventListener("visibilitychange", hidden);
  const from = time(starts[Math.max(0, ageAt(end) - 12)]);
  show(from, "");
  intro.finished.then(() => {
    let began;
    const step = (stamp) => {
      began ??= stamp;
      const k = Math.min(1, (stamp - began) / 1500);
      if (k === 1) {
        finish();
        return;
      }
      const moment = from + (end - from) * k;
      show(moment, String(new Date(moment).getUTCFullYear()));
      frame = requestAnimationFrame(step);
    };
    if (!done) frame = requestAnimationFrame(step);
  }, finish);
})();
