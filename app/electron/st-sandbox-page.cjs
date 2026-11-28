'use strict';

// Static, zero-data shell served to `<iframe sandbox="allow-scripts">` in the
// SillyTavern theater reader. Because `allow-same-origin` is intentionally
// omitted on the iframe, this document executes in an opaque (`null`) origin
// and cannot read `window.host`, `localStorage`, or `HttpOnly` LAN cookies.
// Serving it from its own route lets the host document keep `script-src 'self'`
// while granting inline `<style>`/`<script>` only inside this isolated frame.

const ST_SANDBOX_FILENAME = '__st_sandbox__.html';
const ST_SANDBOX_ROUTE = '/' + ST_SANDBOX_FILENAME;

const ST_SANDBOX_CSP = [
  "default-src 'none'",
  "script-src 'unsafe-inline'",
  "style-src 'unsafe-inline'",
  'img-src data:',
  'font-src data:',
  "media-src 'none'",
  "object-src 'none'",
  "frame-src 'none'",
  "child-src 'none'",
  "connect-src 'none'",
  "form-action 'none'",
  "base-uri 'none'",
  "frame-ancestors 'self'",
].join('; ');

const ST_SANDBOX_HTML = `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<style>html,body{margin:0;padding:0;background:transparent;}</style>
</head>
<body>
<script>
(function () {
  var params = new URLSearchParams(location.search);
  var cardId = params.get('id') || '';
  if (!cardId || !window.parent || window.parent === window) return;
  var rendered = false;
  function hydrateFallback(markup) {
    var parsed = new DOMParser().parseFromString(markup, 'text/html');
    document.head.innerHTML = parsed.head ? parsed.head.innerHTML : '';
    document.body.innerHTML = parsed.body ? parsed.body.innerHTML : markup;
    if (parsed.body && parsed.body.attributes) {
      for (var i = 0; i < parsed.body.attributes.length; i++) {
        var attr = parsed.body.attributes[i];
        document.body.setAttribute(attr.name, attr.value);
      }
    }
    var scripts = Array.prototype.slice.call(document.querySelectorAll('script'));
    for (var j = 0; j < scripts.length; j++) {
      var oldScript = scripts[j];
      var fresh = document.createElement('script');
      for (var k = 0; k < oldScript.attributes.length; k++) {
        var sa = oldScript.attributes[k];
        fresh.setAttribute(sa.name, sa.value);
      }
      fresh.textContent = oldScript.textContent;
      oldScript.parentNode.replaceChild(fresh, oldScript);
    }
  }
  window.addEventListener('message', function onBootstrap(event) {
    if (rendered || event.source !== window.parent) return;
    var data = event.data;
    if (!data || data.type !== 'st-sandbox-render' || data.id !== cardId || typeof data.html !== 'string') return;
    rendered = true;
    window.removeEventListener('message', onBootstrap);
    var docOpened = false;
    try {
      document.open();
      docOpened = true;
      document.write(data.html);
      document.close();
    } catch (_err) {
      if (!docOpened) hydrateFallback(data.html);
    }
  });
  window.parent.postMessage({ type: 'st-sandbox-ready', id: cardId }, '*');
})();
</script>
</body>
</html>
`;

module.exports = {
  ST_SANDBOX_FILENAME,
  ST_SANDBOX_ROUTE,
  ST_SANDBOX_CSP,
  ST_SANDBOX_HTML,
};
