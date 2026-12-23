// Safe rendering: build DOM nodes only (never innerHTML from bot text). Supports **bold**,
// *italic*, `code`, [text](https://link), bare https links, "- " / "1. " lists and [n] citations.

const INLINE = /(\*\*[^*\n]+\*\*|`[^`\n]+`|\[[^\]\n]+\]\((https?:\/\/[^)\s]+)\)|https?:\/\/[^\s<>()]+[^\s<>().,!?;:]|\[\d{1,2}\]|\*[^*\n]+\*)/g;

function inline(parent: HTMLElement, text: string) {
  let last = 0;
  for (const m of text.matchAll(INLINE)) {
    const t = m[0];
    if (m.index! > last) parent.append(text.slice(last, m.index));
    last = m.index! + t.length;
    let el: HTMLElement;
    if (t.startsWith("**")) { el = document.createElement("strong"); el.textContent = t.slice(2, -2); }
    else if (t.startsWith("`")) { el = document.createElement("code"); el.textContent = t.slice(1, -1); }
    else if (/^\[\d{1,2}\]$/.test(t)) { el = document.createElement("sup"); el.className = "cite"; el.textContent = t.slice(1, -1); }
    else if (t.startsWith("[")) {
      const a = document.createElement("a");
      a.textContent = t.slice(1, t.indexOf("]("));
      a.href = m[2];
      a.target = "_blank";
      a.rel = "noopener noreferrer nofollow";
      el = a;
    } else if (t.startsWith("http")) {
      const a = document.createElement("a");
      a.textContent = t;
      a.href = t;
      a.target = "_blank";
      a.rel = "noopener noreferrer nofollow";
      el = a;
    } else { el = document.createElement("em"); el.textContent = t.slice(1, -1); }
    parent.append(el);
  }
  if (last < text.length) parent.append(text.slice(last));
}

export function renderMarkdown(text: string): DocumentFragment {
  const frag = document.createDocumentFragment();
  let list: HTMLElement | null = null;
  let para: HTMLElement | null = null;
  for (const raw of text.split("\n")) {
    const line = raw.trimEnd();
    const bullet = /^\s*[-*•]\s+(.*)$/.exec(line);
    const num = /^\s*\d+[.)]\s+(.*)$/.exec(line);
    if (bullet || num) {
      const tag = bullet ? "UL" : "OL";
      if (!list || list.tagName !== tag) { list = document.createElement(tag.toLowerCase()); frag.append(list); }
      const li = document.createElement("li");
      inline(li, (bullet ?? num)![1]);
      list.append(li);
      para = null;
      continue;
    }
    list = null;
    if (!line.trim()) { para = null; continue; }
    if (!para) { para = document.createElement("p"); frag.append(para); }
    else para.append(document.createElement("br"));
    inline(para, line);
  }
  return frag;
}
