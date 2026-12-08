// Small Markdown renderer for MR descriptions (GitLab-flavoured basics). Safe by construction: every piece of the
// source text is HTML-escaped before any tag is added, and links keep only http(s), mailto and site-relative URLs.
// Images become links: GitLab uploads need a login, and loading them would ping GitLab from this page.
const md = (() => {
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  // raw (unescaped) URL -> safe absolute href, or "" to drop the link
  function href(url, base) {
    url = url.trim().replace(/^<|>$/g, "");
    if (/^(https?:|mailto:)/i.test(url)) return url;
    if (/^[a-z][a-z0-9+.-]*:/i.test(url)) return ""; // javascript:, data:, ...
    if (url.startsWith("#")) return "";
    if (!base) return "";
    return url.startsWith("/") ? new URL(base).origin + (url.startsWith("/uploads/") ? new URL(base).pathname + url : url)
      : base.replace(/\/?$/, "/") + url;
  }

  // Code spans and links are held as \u0000N\u0000 placeholders while the rest is escaped. Nested calls (link text)
  // share the outer `keep`, and only the outermost call puts the pieces back, nested ones included.
  function inline(raw, base, keep = null) {
    const top = !keep;
    keep = keep || [];
    const hold = (html) => `\u0000${keep.push(html) - 1}\u0000`;
    let s = raw
      .replace(/`([^`\n]+)`/g, (_, c) => hold(`<code>${esc(c)}</code>`))
      .replace(/!\[([^\]\n]*)\]\(([^)\s\u0000]+)(?:\s+"[^"]*")?\)/g, (m, alt, u) => {
        const h = href(u, base);
        return h ? hold(`<a href="${esc(h)}" target="_blank" rel="noopener">🖼 ${esc(alt || "image")}</a>`) : m;
      })
      .replace(/\[([^\]\n]+)\]\(([^)\s\u0000]+)(?:\s+"[^"]*")?\)/g, (m, text, u) => {
        const h = href(u, base);
        return h ? hold(`<a href="${esc(h)}" target="_blank" rel="noopener">${inline(text, base, keep)}</a>`) : m;
      })
      .replace(/https?:\/\/[^\s<>()\u0000]+[^\s<>().,;:!?'"\u0000]/g, (u) => hold(`<a href="${esc(u)}" target="_blank" rel="noopener">${esc(u)}</a>`));
    s = esc(s)
      .replace(/\*\*(?=\S)(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[^\w])__(?=\S)(.+?)__(?![\w])/g, "$1<strong>$2</strong>")
      .replace(/~~(?=\S)(.+?)~~/g, "<del>$1</del>")
      .replace(/(^|[^\w*])\*(?=[^\s*])(.+?)\*(?![\w*])/g, "$1<em>$2</em>")
      .replace(/(^|[^\w])_(?=\S)(.+?)_(?![\w])/g, "$1<em>$2</em>");
    if (!top) return s;
    while (/\u0000\d+\u0000/.test(s)) s = s.replace(/\u0000(\d+)\u0000/g, (_, i) => keep[+i] ?? "");
    return s;
  }

  const LIST = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;
  const cells = (line) => line.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());

  function blocks(lines, base) {
    let out = "", para = [];
    const flush = () => { if (para.length) out += `<p>${para.map((l) => inline(l, base)).join("<br>")}</p>`; para = []; };
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];
      let m;
      if ((m = line.match(/^\s*(```|~~~)/))) {
        flush();
        const fence = m[1], code = [];
        while (++i < lines.length && !lines[i].trim().startsWith(fence)) code.push(lines[i]);
        out += `<pre><code>${esc(code.join("\n"))}</code></pre>`;
      } else if ((m = line.match(/^(#{1,6})\s+(.*?)\s*#*\s*$/))) {
        flush();
        const n = Math.min(m[1].length + 2, 6); // h3..h6: the panel already has bigger headings
        out += `<h${n}>${inline(m[2], base)}</h${n}>`;
      } else if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) {
        flush();
        out += "<hr>";
      } else if (/^\s*>/.test(line)) {
        flush();
        const quote = [];
        for (; i < lines.length && /^\s*>/.test(lines[i]); i++) quote.push(lines[i].replace(/^\s*>\s?/, ""));
        i--;
        out += `<blockquote>${blocks(quote, base)}</blockquote>`;
      } else if (line.includes("|") && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(lines[i + 1])) {
        flush();
        const head = cells(line);
        let html = `<table><thead><tr>${head.map((c) => `<th>${inline(c, base)}</th>`).join("")}</tr></thead><tbody>`;
        for (i += 2; i < lines.length && lines[i].includes("|") && lines[i].trim(); i++)
          html += `<tr>${cells(lines[i]).map((c) => `<td>${inline(c, base)}</td>`).join("")}</tr>`;
        i--;
        out += html + "</tbody></table>";
      } else if (LIST.test(line)) {
        flush();
        const ordered = /\d/.test(line.match(LIST)[2]);
        let html = "";
        for (; i < lines.length; i++) {
          const li = lines[i].match(LIST);
          if (!li) {
            if (lines[i].trim() && /^\s{2,}/.test(lines[i]) && html) { html = html.replace(/<\/li>$/, `<br>${inline(lines[i].trim(), base)}</li>`); continue; }
            break;
          }
          const depth = Math.min(Math.floor(li[1].replace(/\t/g, "  ").length / 2), 4);
          let text = li[3], box = "";
          const task = text.match(/^\[([ xX])\]\s+(.*)$/);
          if (task) { box = task[1] === " " ? "☐ " : "☑ "; text = task[2]; }
          html += `<li${depth ? ` style="margin-left:${depth * 1.2}em"` : ""}${task ? ' class="task"' : ""}>${box}${inline(text, base)}</li>`;
        }
        i--;
        out += ordered ? `<ol>${html}</ol>` : `<ul>${html}</ul>`;
      } else if (!line.trim()) {
        flush();
      } else {
        para.push(line.trim());
      }
    }
    flush();
    return out;
  }

  // text: the description; base: the GitLab project URL, for relative links and uploads
  // NUL is stripped first: it marks the placeholders
  return (text, base = "") => blocks(String(text ?? "").replace(/\u0000/g, "").replace(/\r\n?/g, "\n").split("\n"), base);
})();
if (typeof module !== "undefined") module.exports = md;
