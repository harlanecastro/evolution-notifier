/* Evolution Notifier: grava o dono de cada produção do Showrunner, para os avisos de etapa concluída.
 * O dono é a pessoa escolhida em "Este navegador" (aba Notificações WhatsApp): na criação da produção ele é gravado sempre;
 * numa produção sem dono, ao ser aberta por um navegador com uma pessoa escolhida.
 * Roda na página do WanGP e se instala em cada iframe do Showrunner (mesma origem). */
;(function () {
  "use strict";
  if (window.__evolutionOwnerOuter) return;
  window.__evolutionOwnerOuter = true;

  var INNER = String.raw`
import { api } from './assets/js/api.js';
import { state } from './assets/js/app.js';
if (!window.__evolutionOwner) {
  window.__evolutionOwner = true;
  const owner = () => { try { return localStorage.getItem('evolution-notifier:owner') || ''; } catch (e) { return ''; } };
  const send = (production, force) => {
    const who = owner();
    if (!who || !production) return Promise.resolve();
    return fetch(new URL('../evolution-notifier/showrunner-owner', location.href), { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ production, owner: who, force }) }).catch(() => {});
  };
  const create = api.create;
  api.create = async (...args) => { const doc = await create(...args); await send(doc?.id, true); return doc; };
  const claimed = new Set();
  setInterval(() => {
    const doc = state.doc;
    if (doc && !doc.notify_owner && !claimed.has(doc.id) && owner()) { claimed.add(doc.id); send(doc.id, false); }
  }, 3000);
}
`;

  function install(frame) {
    try {
      var w = frame.contentWindow, d = w && w.document;
      if (!d || w.location.href === "about:blank" || !/\/showrunner\/?$/.test(w.location.pathname)) return;
      if (w.__evolutionOwnerInjected) return;
      if (!d.querySelector('script[src*="assets/js/app.js"]')) return;
      w.__evolutionOwnerInjected = true;
      var s = d.createElement("script");
      s.type = "module";
      s.textContent = INNER;
      d.head.appendChild(s);
    } catch (e) { /* outra origem */ }
  }
  function watch(frame) {
    if (frame.__evolutionOwnerWatch) return;
    frame.__evolutionOwnerWatch = true;
    frame.addEventListener("load", function () { install(frame); scan(frame.contentDocument); });
    install(frame);
  }
  function scan(doc) { try { (doc || document).querySelectorAll("iframe").forEach(watch); } catch (e) {} }
  scan(document);
  new MutationObserver(function () { scan(document); }).observe(document.documentElement, { childList: true, subtree: true });
  install({ contentWindow: window });
})();
