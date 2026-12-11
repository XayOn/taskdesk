(() => {
  if (window !== window.top) {
    const style = document.createElement("style");
    style.textContent = "div:has(> #main-content) > :not(#main-content) { display: none !important; }" +
      "#main-content { margin-left: 0 !important; width: 100% !important; } #main-content > div { padding: 0 !important; }";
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
  let registered = new Set();
  const refresh = () => fetch("/_taskdesk/sessions").then((r) => r.json())
    .then((d) => { registered = new Set(d.sessions.map((s) => s.session_id)); });
  const follow = () => {
    const id = (location.pathname.match(/\/sessions\/([0-9a-f-]{36})/) || [])[1];
    button.href = id ? `/_taskdesk/desk.html?session=${id}` : "/_taskdesk/desk.html";
    button.style.opacity = id && registered.has(id) ? "1" : "0.75";
  };
  refresh().then(follow);
  setInterval(refresh, 10000);
  setInterval(follow, 1000);
})();
