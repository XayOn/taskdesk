(() => {
  if (window !== window.top) {
    localStorage.setItem("provider-onboarding-shown-v2", "1");
    const style = document.createElement("style");
    const card = "#main-content .rounded-xl.bg-surface-1";
    style.textContent = `
      div:has(> #main-content) > :not(#main-content), #main-content header,
      ${card} > .border-b:first-child, ${card} > .border-t[class*="text-[11px]"] { display: none !important; }
      #main-content { margin-left: 0 !important; width: 100% !important; min-height: 0 !important; }
      #main-content > div { padding: 0 !important; }
      #main-content [class*="h-[calc(100vh"] { height: 100vh !important; gap: 0 !important; }
      ${card} { border: 0 !important; border-radius: 0 !important; }`;
    document.head.appendChild(style);
    return;
  }
  const button = document.createElement("a");
  button.textContent = "Espacio de trabajo";
  Object.assign(button.style, {
    position: "fixed", right: "16px", bottom: "16px", zIndex: 99999, padding: "8px 14px",
    borderRadius: "8px", background: "#2563eb", color: "white", font: "600 13px system-ui",
    textDecoration: "none", boxShadow: "0 2px 8px #0005",
  });
  document.body.appendChild(button);
  let registered = new Set(), live = new Set();
  const refresh = () => Promise.all([fetch("/_taskdesk/sessions").then((r) => r.json()), fetch("/api/run").then((r) => r.json())])
    .then(([desk, runs]) => {
      registered = new Set(desk.sessions.map((s) => s.session_id));
      live = new Set(runs.items.filter((r) => r.status === "running").map((r) => r.sessionId));
    });
  const master = button.cloneNode();
  master.textContent = "Llamada maestra";
  master.href = "/_taskdesk/master?call=1";
  Object.assign(master.style, { bottom: "56px", background: "#7c3aed" });
  document.body.appendChild(master);
  const phones = () => {
    for (const card of document.querySelectorAll("#main-content div:not([data-taskdesk])")) {
      const fiber = card[Object.keys(card).find((k) => k.startsWith("__reactFiber$"))];
      const props = fiber?.return?.child === fiber ? fiber.return.memoizedProps : null;
      const id = props?.agent?.session_id || props?.session?.id;
      if (!live.has(id)) continue;
      card.dataset.taskdesk = id;
      card.style.position = "relative";
      const phone = document.createElement("a");
      phone.textContent = "📞";
      phone.title = "Llamar a esta sesión";
      phone.href = `/_taskdesk/desk.html?session=${id}&call=1`;
      phone.onclick = (event) => event.stopPropagation();
      Object.assign(phone.style, {
        position: "absolute", left: "50%", bottom: "8px", transform: "translateX(-50%)", padding: "1px 7px", borderRadius: "999px",
        background: "#2563eb", textDecoration: "none", fontSize: "12px", boxShadow: "0 1px 4px #0006" });
      card.appendChild(phone);
    }
  };
  const follow = () => {
    const id = (location.pathname.match(/\/sessions\/([0-9a-f-]{36})/) || [])[1];
    button.href = id ? `/_taskdesk/desk.html?session=${id}` : "/_taskdesk/desk.html";
    button.style.opacity = id && registered.has(id) ? "1" : "0.75";
    master.style.display = location.pathname.startsWith("/kanban") ? "" : "none";
    if (location.pathname.startsWith("/kanban")) phones();
  };
  refresh().then(follow);
  setInterval(refresh, 10000);
  setInterval(follow, 1000);
})();
