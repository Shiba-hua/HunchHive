"use strict";
const one = selector => document.querySelector(selector);
const all = selector => Array.from(document.querySelectorAll(selector));

const search = one("#search");
const input = search.querySelector("input");
const normalize = s => s.normalize("NFKC").toLowerCase();
const entries = catalogEntries.map(([id, title, chapter, label, body]) =>
  ({id, title, chapter, label, text: normalize(label + " " + body)}));

function findEntries() {
  const terms = normalize(input.value).trim().split(/\s+/);
  const matches = entries.filter(item => terms.every(term => item.text.includes(term)));
  search.querySelector("p").textContent = matches.length ? `共 ${matches.length} 项` : "没有匹配的条目";
  const list = search.querySelector("ol");
  list.replaceChildren();
  for (const {id, chapter, label, title} of matches) {
    const row = document.createElement("li");
    const link = document.createElement("a");
    const meta = document.createElement("small");
    meta.textContent = chapter + "　/　" + label;
    link.href = id + ".html";
    link.append(meta, title);
    row.append(link);
    list.append(row);
  }
  list.scrollTop = 0;
}
one(".search").onclick = () => {
  search.showModal();
  input.focus();
  input.select();
  findEntries();
};
search.querySelector("button").onclick = () => search.close();
search.onclick = e => { if (e.target === search) search.close(); };
input.oninput = findEntries;
input.onkeydown = e => {
  if (e.isComposing) return;
  if (e.key === "Enter") search.querySelector("a")?.click();
  if (e.key === "Escape") {
    e.preventDefault();
    search.close();
  }
};

const chooser = one(".chooser");
const mobile = one(".mobile");
if (mobile) {
  matchMedia("(min-width: 1024px)").addEventListener("change", e => {
    if (e.matches) mobile.open = false;
  });
}
function dismiss(panel) {
  panel.open = false;
  panel.querySelector("summary").focus();
}
document.addEventListener("keydown", e => {
  if (e.key !== "Escape" || one("dialog[open]")) return;
  if (chooser?.open) dismiss(chooser);
  if (mobile?.open) dismiss(mobile);
});
document.addEventListener("click", e => {
  if (chooser && !chooser.contains(e.target)) chooser.open = false;
});

const motion = one(".motion");
if (motion) {
  function pause(stopped) {
    motion.setAttribute("aria-label", stopped ? "播放动画" : "暂停动画");
    motion.parentElement.classList.toggle("paused", stopped);
  }
  pause(matchMedia("(prefers-reduced-motion: reduce)").matches);
  motion.onclick = () => pause(!motion.parentElement.classList.contains("paused"));
}

// Make deep links work even if their targets are inside closed disclosures.
function reveal(hash) {
  const target = document.getElementById(hash.slice(1));
  if (!target) return;
  if (mobile) mobile.open = false;
  for (let el = target; el; el = el.parentElement) {
    if (el.tagName === "DETAILS") el.open = true;
  }
  const focus = target.matches("details") ? target.querySelector("summary") : target;
  if (focus.tabIndex < 0) focus.tabIndex = -1;
  focus.focus({preventScroll: true});
  target.scrollIntoView({block: "start"});
}
window.addEventListener("hashchange", () => reveal(location.hash));
if (location.hash) reveal(location.hash);
document.addEventListener("click", e => {
  const link = e.target.closest('a[href^="#"]');
  if (!link || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  if (mobile) mobile.open = false;
  if (link.hash === location.hash) reveal(link.hash);
});

const contents = all(".toc a[href^='#']");
if (contents.length) {
  function highlight() {
    const bottom = innerHeight + scrollY >= document.documentElement.scrollHeight - 2;
    let active = contents[0];
    for (const link of contents) {
      if (bottom || one(link.hash).getBoundingClientRect().top <= 126) active = link;
    }
    for (const link of contents) {
      if (active === link) link.setAttribute("aria-current", "location");
      else link.removeAttribute("aria-current");
    }
  }
  addEventListener("scroll", highlight, {passive:true});
  addEventListener("resize", highlight);
  highlight();
}
const toggle = one(".all");
if (toggle) {
  const points = all("#evidence details.point");
  const opened = () => points.every(item => item.open);
  const sync = () => { toggle.textContent = opened() ? "全部收起" : "全部展开"; };
  for (const item of points) item.addEventListener("toggle", sync);
  toggle.onclick = () => {
    const next = !opened();
    for (const item of points) item.open = next;
    sync();
  };
}

for (const button of all(".copy")) {
  button.onclick = async () => {
    const message = button.nextElementSibling;
    const citation = button.closest(".address")?.querySelector("code").textContent ??
      `HunchHive. ${one("h1").textContent}. ${one(".notice").textContent}`;
    try {
      await navigator.clipboard.writeText(citation);
      message.textContent = "已复制";
    } catch {
      message.textContent = citation;
      const range = document.createRange();
      range.selectNodeContents(message);
      getSelection().removeAllRanges();
      getSelection().addRange(range);
    }
  };
}

for (const link of all("sup a")) {
  link.setAttribute("aria-expanded", "false");
  link.onclick = e => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || !("showPopover" in HTMLElement.prototype)) return;
    e.preventDefault();
    const note = document.createElement("div");
    note.className = "note";
    note.popover = "auto";
    const source = one(link.hash).querySelector("a").cloneNode(true);
    const jump = document.createElement("a");
    jump.href = link.hash;
    jump.textContent = "转到参考文献 " + link.textContent + " ↓";
    jump.onclick = () => note.hidePopover();
    note.append(source, jump);
    document.body.append(note);
    note.ontoggle = event => {
      if (event.newState === "closed") {
        link.setAttribute("aria-expanded", "false");
        note.remove();
      }
    };
    note.onkeydown = event => {
      if (event.key === "Escape") {
        note.hidePopover();
        link.focus();
      }
    };
    note.showPopover();
    link.setAttribute("aria-expanded", "true");
    const rect = link.getBoundingClientRect();
    note.style.left = Math.max(12, Math.min(rect.left - 28, innerWidth - note.offsetWidth - 12)) + "px";
    const top = rect.bottom + 8;
    note.style.top = (top + note.offsetHeight < innerHeight ? top : Math.max(8, rect.top - note.offsetHeight - 8)) + "px";
    source.focus({preventScroll:true});
  };
}

const zoom = one("#zoom");
if (zoom) {
  const figures = all("article figure");
  const [close, prev, next] = zoom.querySelectorAll("button");
  const view = zoom.querySelector("div");
  let index;
  function show(i) {
    index = i;
    const figure = figures[i].cloneNode(true);
    figure.querySelector("button").remove();
    // Links and citation ids belong only to the underlying article.
    for (const link of figure.querySelectorAll("sup a")) link.replaceWith(link.textContent);
    view.replaceChildren(figure);
    prev.disabled = i === 0;
    next.disabled = i === figures.length - 1;
    zoom.querySelector("nav span").textContent = `${i + 1} / ${figures.length}`;
    if (!zoom.open) zoom.showModal();
    else if (document.activeElement === document.body || document.activeElement.disabled) close.focus();
  }
  close.onclick = () => zoom.close();
  prev.onclick = () => show(index - 1);
  next.onclick = () => show(index + 1);
  zoom.onclick = e => { if (e.target === zoom) zoom.close(); };
  zoom.onkeydown = e => {
    if (e.target.closest(".numbers")) return;
    if (e.key === "ArrowLeft" && !prev.disabled) prev.click();
    if (e.key === "ArrowRight" && !next.disabled) next.click();
  };
  figures.forEach((figure, i) => {
    figure.querySelector(".enlarge").onclick = () => show(i);
    figure.querySelector(".drawing").onclick = e => {
      if (!e.target.closest("details") && !getSelection().toString()) figure.querySelector("button").click();
    };
  });
}
document.documentElement.classList.add("ready");
