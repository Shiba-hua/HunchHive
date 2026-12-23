// Treat research materials as plain text. Create only non-trusted KaTeX nodes.
(() => {
  "use strict";
  const eq = /\\\(([\s\S]+?)\\\)|\\\[([\s\S]+?)\\\]|\$\$([\s\S]+?)\$\$/g;
  function eligible(node) {
    return node.parentElement &&
      !node.parentElement.closest("script, style, textarea, pre, code, kbd, svg, math, .hh-math, .katex, [data-no-math]");
  }
  function typeset(node) {
    if (!eligible(node) || !/(?:\\[([]|\$\$)/.test(node.data)) return;
    const frag = document.createDocumentFragment();
    let start = 0;
    for (const hit of node.data.matchAll(eq)) {
      if (hit.index > start) frag.append(node.data.slice(start, hit.index));
      const expr = (hit[1] ?? hit[2] ?? hit[3]).trim();
      const block = hit[1] === undefined;
      const host = document.createElement("span");
      host.className = "hh-math " + (block ? "hh-block" : "hh-inline");
      try {
        if (!expr || expr.length > 12000 || /\\(?:href|url|includegraphics|html[a-zA-Z]+)\b/.test(expr)) {
          throw new Error("unsupported");
        }
        window.katex.render(expr, host, {
          displayMode: block, throwOnError: true, trust: false, strict: "error",
          maxSize: 20, maxExpand: 750, globalGroup: false,
          output: "htmlAndMathml", macros: Object.create(null)
        });
      } catch {
        host.classList.add("hh-error");
        host.textContent = hit[0];
        host.setAttribute("title", "公式无法排版，请核对原式");
      }
      frag.append(host);
      start = hit.index + hit[0].length;
    }
    if (start) {
      if (start < node.data.length) frag.append(node.data.slice(start));
      node.replaceWith(frag);
    }
  }
  function visit(root) {
    if (root.nodeType === Node.TEXT_NODE) {
      typeset(root);
    } else if (root.nodeType === Node.ELEMENT_NODE) {
      if (root.closest(".hh-math,.katex,script,style,math,svg")) return;
      const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
      const text = [];
      while (walk.nextNode()) text.push(walk.currentNode);
      text.forEach(typeset);
    }
  }
  function start() {
    visit(document.body);
    new MutationObserver(changes => {
      for (const change of changes) {
        if (change.type === "characterData") typeset(change.target);
        else for (const child of change.addedNodes) visit(child);
      }
    }).observe(document.body, {childList:true, subtree:true, characterData:true});
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start, {once:true});
  else start();
})();
