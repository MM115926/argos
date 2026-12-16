"use strict";
// Used by the PC page and the phone page: each defines el() before calling
// -- markdown ----------------------------------------------------------------
// Built from nodes: model text is never parsed as HTML
function inline(parent, text) {
  for (const part of text.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*)/)) {
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) parent.append(el("code", { text: part.slice(1, -1) }));
    else if (part.startsWith("**") && part.endsWith("**") && part.length > 4) parent.append(el("strong", { text: part.slice(2, -2) }));
    else parent.append(part);
  }
  return parent;
}

function codeBlock(language, code) {
  const copy = el("button", { class: "link", type: "button" }, "Copy");
  copy.addEventListener("click", async () => {
    await navigator.clipboard.writeText(code);
    copy.lastChild.textContent = "Copied";
    setTimeout(() => (copy.lastChild.textContent = "Copy"), 1500);
  });
  return el("div", { class: "code" }, el("header", {}, el("span", { text: language || "text" }), copy), el("pre", { text: code }));
}

function prose(node, text) {
  let list = null, paragraph = [];
  const flush = () => {
    if (paragraph.length) node.append(inline(el("p"), paragraph.join("\n")));
    paragraph = [];
    list = null;
  };
  for (const line of text.split("\n")) {
    const item = line.match(/^\s*(?:([-*])|\d+[.)])\s+(.*)$/);
    const heading = line.match(/^#{1,4}\s+(.*)$/);
    const quote = line.match(/^>\s?(.*)$/);
    if (item) {
      const tag = item[1] ? "UL" : "OL";
      if (!list || list.tagName !== tag) {
        flush();
        list = node.appendChild(el(tag.toLowerCase()));
      }
      list.append(inline(el("li"), item[2]));
    } else if (heading || quote) {
      flush();
      node.append(inline(el(heading ? "h3" : "blockquote"), (heading || quote)[1]));
    } else if (!line.trim()) flush();
    else {
      list = null;
      paragraph.push(line);
    }
  }
  flush();
}

function markdown(node, text) {
  node.textContent = "";
  const parts = text.split(/^\s*```([^\n]*)\n?/m);
  // [text, language, code, "", text, …]: every block opens and closes with ```
  for (let i = 0; i < parts.length; i += 4) {
    prose(node, parts[i]);
    if (i + 2 < parts.length) node.append(codeBlock(parts[i + 1].trim(), parts[i + 2].replace(/\n$/, "")));
  }
}
