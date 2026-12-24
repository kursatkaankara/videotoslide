"use strict";

const $ = (id) => document.getElementById(id);
const RUNNING = {
  preparing: "Video bilgisi alınıyor",
  downloading: "Video indiriliyor",
  analyzing: "Slaytlar aranıyor",
  extracting: "Slaytlar temizleniyor",
  saving: "PDF hazırlanıyor",
};

let state = { jobs: [], slides: [], settings: {} };
let openId = null; // the job on the right
let viewing = null; // the slide in the viewer
let timer = null;
let drawn = {}; // what each part of the page shows now, to redraw only changes

// --- talking to the app ---

async function call(name, body = {}) {
  const res = await fetch(name, { method: "POST", body: JSON.stringify(body) });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error);
  return data;
}

/** Run an action, show what went wrong if it fails, then refresh. */
async function act(name, body) {
  try {
    return await call(name, body);
  } catch (e) {
    toast(e.message);
    return null;
  } finally {
    await refresh();
  }
}

async function refresh() {
  clearTimeout(timer);
  const asked = openId;
  try {
    const res = await fetch(`state/${asked ?? ""}`);
    const next = await res.json();
    if (asked === openId) {
      state = next;
      draw();
    }
  } finally {
    clearTimeout(timer);
    const busy = state.jobs.some((j) => j.status in RUNNING || j.status === "queued");
    timer = setTimeout(refresh, busy ? 500 : 2500);
  }
}

function toast(text) {
  // An open dialog covers the page, so the message has to be inside it.
  (document.querySelector("dialog[open]") || document.body).append($("toast"));
  $("toast").textContent = text;
  $("toast").classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => $("toast").classList.remove("show"), 4500);
}

// --- helpers ---

const job = () => state.jobs.find((j) => j.id === openId);
const percent = (p) => `%${Math.round(p * 100)}`;

function clock(s) {
  s = Math.floor(s);
  const pad = (n) => String(n).padStart(2, "0");
  return s >= 3600 ? `${Math.floor(s / 3600)}:${pad(Math.floor(s / 60) % 60)}:${pad(s % 60)}` : `${Math.floor(s / 60)}:${pad(s % 60)}`;
}

function statusText(j) {
  if (j.cancelling) return "Durduruluyor…";
  if (j.status in RUNNING) return RUNNING[j.status] + (j.progress != null ? ` ${percent(j.progress)}` : "…");
  if (j.status === "queued") return "Sırada";
  if (j.status === "cancelled") return "Durduruldu";
  if (j.status === "error") return "Tamamlanamadı";
  return j.selected ? `${j.selected} slayt` : "Slayt bulunamadı";
}

const tilde = (path) => (path.startsWith(`${state.home}/`) ? `~${path.slice(state.home.length)}` : path);

const picture = (slide, kind) => {
  const crop = kind === "raw" ? "" : (job()?.crop || []).flat().map((n) => n.toFixed(4)).join("_");
  const covered = state.settings.hide_speaker && slide.speakers.length ? "/covered" : "";
  return `picture/${openId}/${slide.id}/${kind}${covered}?v=${crop}`;
};
const videoLink = (j, time) => (j.video_id ? `https://www.youtube.com/watch?v=${encodeURIComponent(j.video_id)}&t=${Math.floor(time)}s` : null);

/** Calls `paint` only when `value` differs from what this part showed last. */
function when(part, value, paint) {
  const key = JSON.stringify(value);
  if (drawn[part] === key) return;
  drawn[part] = key;
  paint();
}

function setProgress(bar, value) {
  if (value == null) bar.removeAttribute("value");
  else bar.value = value;
}

function link(url, text) {
  const a = document.createElement("a");
  a.href = url;
  a.target = "_blank";
  a.rel = "noopener";
  a.textContent = text;
  return a;
}

// --- drawing ---

function draw() {
  if (openId != null && !job()) {
    // Removed, or a playlist that turned into its videos.
    openId = state.jobs[0]?.id ?? null;
    if (openId != null) return void refresh();
  }
  drawJobs();
  drawWork();
  when("settings", [state.settings, state.ocr], drawSettings);
  $("version").textContent = `Sürüm ${state.version}`;
  $("update").hidden = !state.update;
  if (state.update) {
    $("update").href = state.update.url;
    $("update").textContent = `Yeni sürüm hazır: ${state.update.version}. İndir`;
  }
}

function drawJobs() {
  const list = $("jobs");
  const rows = new Map([...list.children].map((row) => [Number(row.dataset.id), row]));
  state.jobs.forEach((j, n) => {
    let row = rows.get(j.id);
    if (!row) {
      row = document.createElement("li");
      row.className = "row";
      row.dataset.id = j.id;
      row.innerHTML = `<button type="button" class="job"><b></b><span></span><progress max="1"></progress></button>
        <button type="button" class="remove" title="Listeden kaldır" aria-label="Listeden kaldır">×</button>`;
      row.querySelector(".job").onclick = () => show(j.id);
      row.querySelector(".remove").onclick = () => act("remove", { job: j.id });
    }
    rows.delete(j.id);
    if (list.children[n] !== row) list.insertBefore(row, list.children[n] || null);
    const button = row.querySelector(".job");
    button.setAttribute("aria-current", j.id === openId);
    button.classList.toggle("error", j.status === "error");
    row.querySelector("b").textContent = j.title;
    row.querySelector("span").textContent = statusText(j);
    const bar = row.querySelector("progress");
    bar.hidden = !(j.status in RUNNING);
    setProgress(bar, j.progress);
  });
  rows.forEach((row) => row.remove());
}

function drawWork() {
  const j = job();
  $("welcome").hidden = !!j;
  $("work").hidden = !j;
  if (!j) return;
  const running = j.status in RUNNING;
  const reviewing = state.slides.length > 0 && (!running || j.status === "saving");

  $("title").textContent = j.title;
  when("meta", [j.duration, j.pdf_path, j.video_id, j.dirty], () => {
    const parts = [];
    if (j.duration) parts.push(`Video ${clock(j.duration)}`);
    if (j.video_id) parts.push(link(videoLink(j, 0), "YouTube'da aç"));
    if (j.pdf_path) parts.push(j.dirty ? "Değişikliklerin henüz PDF'te değil" : `Kaydedildi: ${tilde(j.pdf_path)}`);
    $("meta").replaceChildren(...parts.flatMap((p, i) => (i ? [" · ", p] : [p])));
  });
  const settled = !running && j.status !== "queued";
  $("open-pdf").hidden = $("reveal").hidden = !settled || !j.pdf_path;
  $("save").hidden = !settled || !reviewing || (!j.dirty && !!j.pdf_path);
  $("save").textContent = j.pdf_path ? "PDF'i güncelle" : "PDF kaydet";
  $("save").disabled = !j.selected;
  $("open-pdf").classList.toggle("primary", $("save").hidden);
  $("retry").hidden = !settled || !["error", "cancelled"].includes(j.status);
  $("cancel").hidden = settled;
  $("cancel").disabled = j.cancelling;

  $("error").hidden = !j.error && !(j.status === "done" && !state.slides.length);
  $("error").textContent = j.error || "Bu videoda slayt bulunamadı. Slaytlar kısa süre görünüyorsa Ayarlar'dan “Slayt ayırma: Çok” seçip yeniden dene.";
  when("slide-links", j.slide_links, () => {
    $("slide-links").hidden = !j.slide_links.length;
    $("slide-links").replaceChildren("Video açıklamasında ders dosyası bağlantısı var, slaytların aslı olabilir: ", ...j.slide_links.map((u) => link(u, u)));
  });

  $("running").hidden = settled || reviewing;
  $("stage").textContent = j.cancelling ? "Durduruluyor" : RUNNING[j.status] || "Sırada bekliyor";
  setProgress($("bar"), j.status === "queued" ? 0 : j.progress);
  $("detail").textContent = [
    j.status in RUNNING && j.progress != null ? percent(j.progress) : "",
    j.speed ? `${(j.speed / 1e6).toLocaleString("tr", { maximumFractionDigits: 1 })} MB/sn` : "",
  ].filter(Boolean).join(" · ");

  $("tools").hidden = !reviewing;
  $("tools").inert = running;
  when("grid", [openId, reviewing, j.crop, state.settings.hide_speaker, state.slides.map((s) => s.id)], drawGrid);
  drawChoice();
  if (viewing) drawViewer();
}

function drawGrid() {
  const cards = $("tools").hidden ? [] : state.slides.map((s) => {
    const li = document.createElement("li");
    li.className = "card";
    li.dataset.id = s.id;
    li.innerHTML = `<button type="button" class="open"><img loading="lazy" alt=""></button>
      <label><input type="checkbox"><span class="page"></span><span class="time"></span></label>`;
    const image = li.querySelector("img");
    image.src = picture(s, "thumb");
    li.querySelector(".open").setAttribute("aria-label", `${clock(s.time)} anındaki slaytı büyüt`);
    li.querySelector(".open").onclick = () => view(s.id);
    li.querySelector("input").onchange = (e) => choose({ [s.id]: e.target.checked });
    li.querySelector(".time").textContent = clock(s.time);
    return li;
  });
  $("grid").replaceChildren(...cards);
}

/** Page numbers follow the choice, so they change without a new grid. */
function drawChoice() {
  let page = 0;
  for (const s of state.slides) {
    const card = $("grid").querySelector(`[data-id="${s.id}"]`);
    if (!card) return;
    card.classList.toggle("off", !s.selected);
    card.querySelector("input").checked = s.selected;
    card.querySelector(".page").textContent = s.selected ? `Sayfa ${++page}` : s.is_slide ? "PDF'te yok" : "Slayt değil gibi";
  }
}

function show(id) {
  openId = id;
  state.slides = [];
  $("frame-time").value = "";
  refresh();
}

function choose(choice) {
  for (const s of state.slides) if (s.id in choice) s.selected = choice[s.id];
  drawChoice();
  if (viewing) drawViewer();
  return act("select", { job: openId, choice });
}

// --- viewer ---

function view(id) {
  viewing = id;
  drawViewer();
  if (!$("viewer").open) $("viewer").showModal();
}

function drawViewer() {
  const at = state.slides.findIndex((s) => s.id === viewing);
  if (at < 0) return $("viewer").close();
  const s = state.slides[at];
  const src = picture(s, "full");
  if ($("viewer-image").getAttribute("src") !== src) $("viewer-image").src = src;
  $("viewer-image").alt = `${clock(s.time)} anındaki slayt`;
  $("viewer-info").textContent = `${at + 1} / ${state.slides.length} · ${clock(s.time)}`;
  $("prev").disabled = at === 0;
  $("next").disabled = at === state.slides.length - 1;
  $("viewer-toggle").textContent = s.selected ? "PDF'ten çıkar" : "PDF'e ekle";
  $("viewer-toggle").disabled = job().status in RUNNING;
  const url = videoLink(job(), s.time);
  $("viewer-time").hidden = !url;
  if (url) $("viewer-time").href = url;
}

function step(by) {
  const next = state.slides[state.slides.findIndex((s) => s.id === viewing) + by];
  if (next) view(next.id);
}

function toggleViewed() {
  const s = state.slides.find((x) => x.id === viewing);
  if (s && !$("viewer-toggle").disabled) choose({ [s.id]: !s.selected });
}

// --- cropping ---

const FULL = [[0, 0], [1, 0], [1, 1], [0, 1]];
let quad = FULL;

function openCropper() {
  const slide = state.slides.find((s) => s.selected) || state.slides[0];
  $("crop-image").src = picture(slide, "raw");
  quad = (job().crop || FULL).map((p) => [...p]);
  $("crop-free").checked = !isRectangle(quad);
  drawCrop();
  $("cropper").showModal();
}

const isRectangle = ([a, b, c, d]) =>
  Math.max(Math.abs(a[1] - b[1]), Math.abs(b[0] - c[0]), Math.abs(c[1] - d[1]), Math.abs(d[0] - a[0])) < 0.002;

function drawCrop() {
  const points = quad.map((p) => p.join(",")).join(" ");
  $("crop-shape").querySelector("polygon").setAttribute("points", points);
  $("crop-shape").querySelector("path").setAttribute("d", `M0,0H1V1H0Z M${points.replaceAll(" ", " L")}Z`);
  document.querySelectorAll(".handle").forEach((h, i) => {
    h.style.left = `${quad[i][0] * 100}%`;
    h.style.top = `${quad[i][1] * 100}%`;
  });
}

const clamp = (n, lo = 0, hi = 1) => Math.min(hi, Math.max(lo, n));

function moveCorner(i, x, y) {
  x = clamp(x);
  y = clamp(y);
  if (!$("crop-free").checked) {
    // Corners run TL, TR, BR, BL: 3-i is across the side, i^1 along the edge.
    const [cx, cy] = quad[(i + 2) % 4];
    x = i === 0 || i === 3 ? Math.min(x, cx - 0.1) : Math.max(x, cx + 0.1);
    y = i < 2 ? Math.min(y, cy - 0.1) : Math.max(y, cy + 0.1);
    quad[3 - i][0] = x;
    quad[i ^ 1][1] = y;
  }
  quad[i] = [x, y];
  drawCrop();
}

function drag(target, onMove) {
  target.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    target.setPointerCapture(e.pointerId);
    const box = $("crop-image").getBoundingClientRect();
    const start = quad.map((p) => [...p]);
    const move = (m) => onMove((m.clientX - e.clientX) / box.width, (m.clientY - e.clientY) / box.height, start);
    target.addEventListener("pointermove", move);
    target.addEventListener("lostpointercapture", () => target.removeEventListener("pointermove", move), { once: true });
  });
}

document.querySelectorAll(".handle").forEach((h, i) => {
  drag(h, (dx, dy, start) => moveCorner(i, start[i][0] + dx, start[i][1] + dy));
  h.addEventListener("keydown", (e) => {
    const by = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
    if (!by) return;
    e.preventDefault();
    moveCorner(i, quad[i][0] + by[0] * 0.005, quad[i][1] + by[1] * 0.005);
  });
});
drag($("crop-shape"), (dx, dy, start) => {
  const xs = start.map((p) => p[0]), ys = start.map((p) => p[1]);
  dx = clamp(dx, -Math.min(...xs), 1 - Math.max(...xs));
  dy = clamp(dy, -Math.min(...ys), 1 - Math.max(...ys));
  quad = start.map(([x, y]) => [x + dx, y + dy]);
  drawCrop();
});
$("crop-free").onchange = (e) => {
  if (e.target.checked) return;
  const xs = quad.map((p) => p[0]), ys = quad.map((p) => p[1]);
  const [l, r, t, b] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
  quad = [[l, t], [r, t], [r, b], [l, b]];
  drawCrop();
};
$("crop-reset").onclick = () => {
  quad = FULL.map((p) => [...p]);
  $("crop-free").checked = false;
  drawCrop();
};
$("crop-apply").onclick = async () => {
  const whole = quad.flat().every((n, i) => Math.abs(n - FULL.flat()[i]) < 0.002);
  if (await act("crop", { job: openId, quad: whole ? null : quad })) $("cropper").close();
};

// --- settings ---

function drawSettings() {
  $("folder").textContent = tilde(state.settings.output_dir);
  $("searchable-field").hidden = !state.ocr;
  for (const input of document.querySelectorAll("[data-setting]")) {
    const value = state.settings[input.id];
    if (input.type === "checkbox") input.checked = value;
    else input.value = String(value);
  }
}
for (const input of document.querySelectorAll("[data-setting]")) {
  input.onchange = () => {
    const number = typeof state.settings[input.id] === "number";
    act("settings", { [input.id]: input.type === "checkbox" ? input.checked : number ? Number(input.value) : input.value });
  };
}

// --- wiring ---

$("add").onsubmit = async (e) => {
  e.preventDefault();
  const added = await act("add", { text: $("links").value });
  if (!added) return;
  $("links").value = "";
  if (openId == null) show(added.ids[0]);
};
$("links").onkeydown = (e) => {
  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) $("add").requestSubmit();
};
$("add-files").onclick = async () => {
  const added = await act("add_files");
  if (added?.ids.length && openId == null) show(added.ids[0]);
};
$("frame").onsubmit = async (e) => {
  e.preventDefault();
  const added = await act("add_frame", { job: openId, time: $("frame-time").value });
  if (!added) return;
  $("frame-time").value = "";
  $("grid").querySelector(`[data-id="${added.id}"]`)?.scrollIntoView({ block: "center" });
};
$("open-settings").onclick = () => $("settings").showModal();
$("pick-folder").onclick = () => act("pick_folder");
$("open-pdf").onclick = () => act("open", { job: openId });
$("reveal").onclick = () => act("open", { job: openId, reveal: true });
$("save").onclick = () => act("save", { job: openId });
$("retry").onclick = $("again").onclick = () => act("retry", { job: openId });
$("cancel").onclick = () => act("cancel", { job: openId });
$("crop").onclick = openCropper;
$("all").onclick = () => choose(Object.fromEntries(state.slides.map((s) => [s.id, true])));
$("none").onclick = () => choose(Object.fromEntries(state.slides.map((s) => [s.id, false])));
$("prev").onclick = () => step(-1);
$("next").onclick = () => step(1);
$("viewer-toggle").onclick = toggleViewed;
$("viewer").onclose = () => (viewing = null);
$("viewer").onkeydown = (e) => {
  if (e.key === "ArrowLeft") step(-1);
  else if (e.key === "ArrowRight") step(1);
  else if (e.key === " " && e.target.tagName !== "BUTTON") toggleViewed();
  else return;
  e.preventDefault();
};
for (const button of document.querySelectorAll("[data-close]")) button.onclick = () => button.closest("dialog").close();

refresh();
