// Turns an RSS feed into a readable page when it is opened in a browser.
// Browsers dropped XSLT (Chrome 158+), so this runs as a plain script; feed readers ignore it.
(function () {
  var NS = "http://www.w3.org/1999/xhtml";
  function el(tag, attrs, text) {
    var e = document.createElementNS(NS, tag);
    for (var k in attrs || {}) e.setAttribute(k, attrs[k]);
    if (text != null) e.textContent = text;
    return e;
  }
  function txt(node, sel) { var n = node.getElementsByTagName(sel)[0]; return n ? n.textContent : ""; }
  function render() {
    var ch = document.getElementsByTagName("channel")[0];
    if (!ch || document.documentElement.namespaceURI === NS) return;
    var self = ch.getElementsByTagNameNS("http://www.w3.org/2005/Atom", "link")[0];
    var feedUrl = self ? self.getAttribute("href") : location.href;
    var lang = txt(ch, "language") || "en";
    var html = el("html", { lang: lang }), head = el("head"), body = el("body");
    head.appendChild(el("meta", { charset: "UTF-8" }));
    head.appendChild(el("meta", { name: "viewport", content: "width=device-width, initial-scale=1" }));
    head.appendChild(el("meta", { name: "robots", content: "noindex" }));
    head.appendChild(el("title", null, txt(ch, "title") + " · RSS"));
    head.appendChild(el("link", { rel: "icon", href: "/assets/favicon.png?v=2" }));
    head.appendChild(el("link", { rel: "stylesheet", href: "/assets/feed-page.css" }));
    var header = el("header"), hw = el("div", { "class": "wrap" });
    hw.appendChild(el("h1", null, txt(ch, "title")));
    hw.appendChild(el("p", null, txt(ch, "description")));
    header.appendChild(hw);
    var main = el("main", { "class": "wrap" }), how = el("div", { "class": "how" });
    how.appendChild(el("span", { "class": "gold" }, "RSS feed. "));
    how.appendChild(document.createTextNode("Copy this address into your feed reader to follow new articles and news:"));
    how.appendChild(el("br")); how.appendChild(el("code", null, feedUrl)); how.appendChild(el("br"));
    var back = el("a", { href: txt(ch, "link") || "/" }, "← Back to the site");
    how.appendChild(back); main.appendChild(how);
    var ol = el("ol"), items = ch.getElementsByTagName("item");
    for (var i = 0; i < items.length; i++) {
      var it = items[i], li = el("li");
      li.appendChild(el("a", { href: txt(it, "link") }, txt(it, "title")));
      li.appendChild(el("div", { "class": "meta" }, txt(it, "pubDate").slice(0, 22) + " · " + txt(it, "description")));
      ol.appendChild(li);
    }
    main.appendChild(ol);
    html.appendChild(head); body.appendChild(header); body.appendChild(main); html.appendChild(body);
    document.replaceChild(html, document.documentElement);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", render); else render();
})();
