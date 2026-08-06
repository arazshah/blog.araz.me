/* ==========================================================================
   blog.araz.me — terminal UI runtime
   - mini markdown renderer (no external deps)
   - code block toolbar + copy
   - clock, toast, share, shortcuts
   ========================================================================== */
(function () {
  "use strict";

  /* ------------------------------ helpers ------------------------------- */
  const $  = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;")
                      .replace(/>/g, "&gt;").replace(/"/g, "&quot;");

  /* ------------------------------- toast -------------------------------- */
  let toastEl = null, toastTimer = null;
  function toast(msg) {
    if (!toastEl) {
      toastEl = document.createElement("div");
      toastEl.className = "toast";
      document.body.appendChild(toastEl);
    }
    toastEl.textContent = msg;
    toastEl.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove("show"), 2200);
  }
  window.__toast = toast;

  function copyText(text, okMsg) {
    const done = () => toast(okMsg || "copied to clipboard");
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(done).catch(() => fallback());
    } else { fallback(); }
    function fallback() {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.cssText = "position:fixed;opacity:0;";
      document.body.appendChild(ta); ta.select();
      try { document.execCommand("copy"); done(); } catch (e) { toast("copy failed"); }
      document.body.removeChild(ta);
    }
  }
  window.__copy = copyText;

  /* =========================== MINI MARKDOWN ============================= */
  const KEYWORDS = /\b(def|class|return|import|from|as|if|elif|else|for|while|try|except|finally|with|async|await|lambda|yield|raise|pass|break|continue|in|not|and|or|is|None|True|False|self|const|let|var|function|new|export|default|interface|type|public|private|void|int|float|str|bool|SELECT|FROM|WHERE|INSERT|INTO|VALUES|UPDATE|SET|CREATE|TABLE|JOIN|ON|GROUP|ORDER|BY)\b/g;

  function highlight(code, lang) {
    let out = esc(code);
    const store = [];
    const keep = (html) => { store.push(html); return "\u0000" + (store.length - 1) + "\u0000"; };

    // strings
    out = out.replace(/(&quot;.*?&quot;|'[^']*'|`[^`]*`)/g,
      (m) => keep('<span class="tok-str">' + m + "</span>"));
    // comments
    out = out.replace(/(#[^\n]*|\/\/[^\n]*)/g,
      (m) => keep('<span class="tok-com">' + m + "</span>"));
    // numbers
    out = out.replace(/\b(\d+\.?\d*)\b/g, '<span class="tok-num">$1</span>');
    // keywords
    out = out.replace(KEYWORDS, '<span class="tok-key">$&</span>');
    // function calls
    out = out.replace(/\b([A-Za-z_]\w*)(?=\()/g, '<span class="tok-fn">$1</span>');

    out = out.replace(/\u0000(\d+)\u0000/g, (_, i) => store[+i]);
    return out;
  }

  function inline(t) {
    // inline code first (protect content)
    const store = [];
    t = t.replace(/`([^`]+)`/g, (_, c) => {
      store.push("<code>" + esc(c) + "</code>");
      return "\u0001" + (store.length - 1) + "\u0001";
    });
    t = esc(t);
    t = t.replace(/!\[([^\]]*)\]\(([^)\s]+)\)/g, '<img alt="$1" src="$2">');
    t = t.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g,
        '<a href="$2" target="_blank" rel="noopener">$1</a>');
    t = t.replace(/\*\*\*([^*]+)\*\*\*/g, "<strong><em>$1</em></strong>");
    t = t.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    t = t.replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
    t = t.replace(/~~([^~]+)~~/g, "<del>$1</del>");
    t = t.replace(/\u0001(\d+)\u0001/g, (_, i) => store[+i]);
    return t;
  }

  function renderMarkdown(src) {
    const lines = src.replace(/\r\n?/g, "\n").split("\n");
    let html = "", i = 0;
    let listType = null, listBuf = [];

    const flushList = () => {
      if (!listType) return;
      html += "<" + listType + ">" + listBuf.map((x) => "<li>" + inline(x) + "</li>").join("") + "</" + listType + ">";
      listType = null; listBuf = [];
    };

    while (i < lines.length) {
      const line = lines[i];

      // fenced code
      const fence = line.match(/^\s*```+\s*([\w+#-]*)\s*$/);
      if (fence) {
        flushList();
        const lang = fence[1] || "text";
        const buf = [];
        i++;
        while (i < lines.length && !/^\s*```+\s*$/.test(lines[i])) { buf.push(lines[i]); i++; }
        i++;
        const raw = buf.join("\n");
        html +=
          '<div class="codeblock" data-raw="' + esc(raw).replace(/"/g, "&quot;") + '">' +
            '<div class="codeblock__bar">' +
              '<span class="codeblock__lang">' + esc(lang) + "</span>" +
              '<button type="button" class="codeblock__copy">copy</button>' +
            "</div>" +
            "<pre><code>" + highlight(raw, lang) + "</code></pre>" +
          "</div>";
        continue;
      }

      // heading
      const h = line.match(/^(#{1,6})\s+(.*)$/);
      if (h) {
        flushList();
        const lv = Math.min(h[1].length, 4);
        html += "<h" + lv + ">" + inline(h[2].trim()) + "</h" + lv + ">";
        i++; continue;
      }

      // hr
      if (/^\s*([-*_])\1{2,}\s*$/.test(line)) { flushList(); html += "<hr>"; i++; continue; }

      // blockquote
      if (/^\s*>\s?/.test(line)) {
        flushList();
        const buf = [];
        while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
          buf.push(lines[i].replace(/^\s*>\s?/, "")); i++;
        }
        html += "<blockquote>" + renderMarkdown(buf.join("\n")) + "</blockquote>";
        continue;
      }

      // table
      if (/\|/.test(line) && i + 1 < lines.length && /^\s*\|?[\s:|-]+\|[\s:|-]*$/.test(lines[i + 1])) {
        flushList();
        const cells = (r) => r.replace(/^\s*\|/, "").replace(/\|\s*$/, "").split("|").map((c) => c.trim());
        const head = cells(line); i += 2;
        let body = "";
        while (i < lines.length && /\|/.test(lines[i]) && lines[i].trim() !== "") {
          body += "<tr>" + cells(lines[i]).map((c) => "<td>" + inline(c) + "</td>").join("") + "</tr>";
          i++;
        }
        html += "<table><thead><tr>" +
          head.map((c) => "<th>" + inline(c) + "</th>").join("") +
          "</tr></thead><tbody>" + body + "</tbody></table>";
        continue;
      }

      // lists
      const ul = line.match(/^\s*[-*+]\s+(.*)$/);
      const ol = line.match(/^\s*\d+[.)]\s+(.*)$/);
      if (ul || ol) {
        const t = ul ? "ul" : "ol";
        if (listType && listType !== t) flushList();
        listType = t;
        listBuf.push((ul || ol)[1]);
        i++; continue;
      }

      // blank
      if (line.trim() === "") { flushList(); i++; continue; }

      // paragraph
      flushList();
      const para = [];
      while (i < lines.length && lines[i].trim() !== "" &&
             !/^\s*(```|#{1,6}\s|>|[-*+]\s|\d+[.)]\s)/.test(lines[i])) {
        para.push(lines[i]); i++;
      }
      if (para.length) html += "<p>" + inline(para.join("\n")).replace(/\n/g, "<br>") + "</p>";
    }
    flushList();
    return html;
  }
  window.__md = renderMarkdown;

  /* --------------------------- DOM bootstrap ----------------------------- */
  document.addEventListener("DOMContentLoaded", function () {

    /* render markdown targets */
    $$("[data-md]").forEach((el) => {
      const src = el.textContent;
      el.innerHTML = renderMarkdown(src);
      el.classList.add("md");
      el.removeAttribute("data-md");
      el.style.whiteSpace = "normal";
    });

    /* code copy buttons */
    document.addEventListener("click", function (e) {
      const btn = e.target.closest(".codeblock__copy");
      if (!btn) return;
      const block = btn.closest(".codeblock");
      const raw = block.querySelector("pre code").innerText;
      copyText(raw, "code copied");
      btn.textContent = "copied ✓";
      btn.classList.add("done");
      setTimeout(() => { btn.textContent = "copy"; btn.classList.remove("done"); }, 1800);
    });

    /* generic copy triggers: data-copy="text" | data-copy-url */
    $$("[data-copy]").forEach((el) => {
      el.addEventListener("click", (e) => {
        e.preventDefault();
        copyText(el.getAttribute("data-copy") || window.location.href, "link copied");
      });
    });
    $$("[data-copy-url]").forEach((el) => {
      el.addEventListener("click", (e) => {
        e.preventDefault();
        copyText(window.location.href, "post link copied to clipboard");
      });
    });
    $$("[data-url-text]").forEach((el) => { el.textContent = window.location.href; });

    /* status bar clock */
    const clock = $("#clock");
    if (clock) {
      const tick = () => {
        const d = new Date();
        const p = (n) => String(n).padStart(2, "0");
        clock.textContent = p(d.getHours()) + ":" + p(d.getMinutes()) + ":" + p(d.getSeconds());
      };
      tick(); setInterval(tick, 1000);
    }

    /* reading progress in status bar */
    const pct = $("#scrollpct");
    if (pct) {
      const upd = () => {
        const h = document.documentElement;
        const max = h.scrollHeight - h.clientHeight;
        const v = max <= 0 ? 100 : Math.round((h.scrollTop / max) * 100);
        pct.textContent = (v <= 0 ? "Top" : v >= 100 ? "Bot" : v + "%");
      };
      upd();
      window.addEventListener("scroll", upd, { passive: true });
    }

    /* confirm destructive actions */
    $$("form[data-confirm]").forEach((f) => {
      f.addEventListener("submit", (e) => {
        if (!window.confirm(f.getAttribute("data-confirm"))) e.preventDefault();
      });
    });

    /* admin: LLM generation runner */
const genForm = $("#gen-form");
if (genForm) {
  const brief = $("#brief"), bc = $("#brief-count");
  if (brief && bc) {
    const upd = () => {
      bc.textContent = brief.value.length;
      bc.style.color = brief.value.length > 12000 ? "var(--red)" : "";
    };
    brief.addEventListener("input", upd); upd();
  }

  genForm.addEventListener("submit", (e) => {
    const topic = $("#topic");
    if (!topic.value.trim() || topic.value.trim().length < 6) {
      e.preventDefault();
      toast("topic required — describe the subject first");
      topic.focus();
      return;
    }
    const box = $("#runbox");
    if (box) {
      box.classList.add("on");
      const t = $("#run-topic");
      if (t) t.textContent = topic.value.trim().slice(0, 60);
      let s = 0;
      const tm = $("#run-timer");
      setInterval(() => { if (tm) tm.textContent = ++s; }, 1000);
    }
    const b = genForm.querySelector("button[type=submit]");
    if (b) { b.disabled = true; b.style.opacity = ".55"; b.textContent = "⟳ generating…"; }
  });
}

    /* keyboard shortcuts */
    document.addEventListener("keydown", (e) => {
      const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName);
      if (typing) {
        if (e.key === "Escape") document.activeElement.blur();
        return;
      }
      if (e.key === "/") { const s = $("#q"); if (s) { e.preventDefault(); s.focus(); } }
      if (e.key === "h" && !e.ctrlKey && !e.metaKey) window.location.href = "/";
      if (e.key === "g") window.scrollTo({ top: 0, behavior: "smooth" });
      if (e.key === "G") window.scrollTo({ top: document.body.scrollHeight, behavior: "smooth" });
    });

    /* subtle boot typing on prompts marked data-type */
    $$("[data-type]").forEach((el) => {
      const full = el.textContent;
      el.textContent = "";
      let n = 0;
      const step = () => {
        el.textContent = full.slice(0, ++n);
        if (n < full.length) setTimeout(step, 14);
      };
      setTimeout(step, 120);
    });
  });
})();