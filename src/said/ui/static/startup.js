// The main module cannot report a failed dependency before it starts.
(() => {
  const app = document.getElementById("app-module");
  app.addEventListener("error", () => {
    const panel = document.getElementById("startup");
    if (!panel || !document.getElementById("help")?.disabled) return;
    // The launcher already redeemed its single-use link. Retry only the
    // clean landing page, once, before the editor can accept any input.
    const navigation = performance.getEntriesByType("navigation")[0];
    if (navigation?.type === "navigate" && location.pathname === "/" && !location.search) {
      location.reload();
      return;
    }
    const details = panel.querySelector("details");
    const retry = details.querySelector("a");
    panel.querySelector("progress").remove();
    const title = panel.querySelector("h1");
    title.replaceChildren(...details.querySelector("summary").childNodes);
    title.setAttribute("role", "alert");
    details.replaceWith(...details.querySelectorAll("p"),retry);
    retry.addEventListener("click",event=>{
      event.preventDefault();
      location.reload();
    });
    retry.focus();
  }, {once:true});
})();
