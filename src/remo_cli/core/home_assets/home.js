// remo home (spec 042): the page. No inline script, no third-party resource; every API
// call carries the per-run token. Server text is only ever inserted with textContent,
// and the editor's login URL is never shown or stored.
//
// The token is never in the page itself (#383): any server on another 127.0.0.1 port
// receives Home's cookie and could fetch the page. Sign-in redirects to "/#t=TOKEN";
// the token is kept in this tab's sessionStorage (Home's exact origin only) so a reload
// keeps working, and removed from the address bar and history at once.
(() => {
  "use strict";

  const TOKEN_KEY = "remo-home-token";
  const $ = (id) => document.getElementById(id);

  function takeToken() {
    const found = /^#t=([A-Za-z0-9_-]+)$/.exec(window.location.hash);
    if (found) {
      try {
        window.sessionStorage.setItem(TOKEN_KEY, found[1]);
      } catch (_) {
        /* storage refused: the token still works until this page is left */
      }
      window.history.replaceState(null, "", window.location.pathname + window.location.search);
      return found[1];
    }
    try {
      return window.sessionStorage.getItem(TOKEN_KEY);
    } catch (_) {
      return null;
    }
  }

  const token = takeToken();
  const view = { inv: null, filter: "", jobs: new Map(), notice: null, last: "" };

  async function api(method, path, payload) {
    const opts = {
      method,
      headers: { "X-Remo-Home-Token": token },
      credentials: "same-origin",
      cache: "no-store",
    };
    if (payload !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(payload);
    }
    let res;
    try {
      res = await fetch(path, opts);
    } catch (_) {
      return { ok: false, status: 0, data: null };
    }
    let data = null;
    try {
      data = await res.json();
    } catch (_) {
      data = null;
    }
    return { ok: res.ok, status: res.status, data };
  }

  function el(tag, text, cls) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  }

  function when(iso) {
    if (!iso) return "unknown time";
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
  }

  function copyable(command) {
    const wrap = el("span");
    wrap.append(el("code", command), document.createTextNode(" "));
    const btn = el("button", "Copy");
    btn.type = "button";
    btn.addEventListener("click", () => {
      if (navigator.clipboard) navigator.clipboard.writeText(command);
    });
    wrap.append(btn);
    return wrap;
  }

  function matches(host, row) {
    const q = view.filter.trim().toLowerCase();
    if (!q) return true;
    return row.project.toLowerCase().includes(q) || host.name.toLowerCase().includes(q);
  }

  function hostBadges(host) {
    const box = el("span");
    box.append(el("span", host.context, "badge"));
    const tone = host.state === "reachable" ? "badge" : host.state === "stopped" || host.state === "asking" ? "badge warn" : "badge bad";
    box.append(el("span", host.state, tone));
    if (host.billable) box.append(el("span", "billable", "badge warn"));
    if (host.forward && host.forward !== "none") box.append(el("span", "forward " + host.forward, "badge"));
    return box;
  }

  function rowNode(host, row) {
    const node = el("div", null, "row");
    node.append(el("div", row.project, "name"));
    const meta = el("div", null, "meta");
    meta.append(el("span", "IDE " + row.ide, "badge"));
    meta.append(el("span", "container " + row.container, "badge"));
    meta.append(el("span", row.terminals === null ? "terminals ?" : "terminals " + row.terminals, "badge"));
    if (row.freshness !== "live") meta.append(el("span", "seen at " + when(row.observed_at), "badge warn"));
    node.append(meta);

    const job = view.jobs.get(row.target);
    const act = el("div");
    if (row.action === "blocked") {
      act.append(el("span", "Not available", "badge bad"));
    } else {
      const btn = el("button", row.action === "start-and-open" ? "Start and open" : "Open");
      btn.type = "button";
      btn.disabled = Boolean(job && job.state === "running");
      btn.addEventListener("click", () => launch(row, false));
      act.append(btn);
    }
    node.append(act);

    const why = el("div", null, "why");
    let any = false;
    if (row.action === "blocked" && row.reason) {
      why.append(el("span", row.reason + " "));
      any = true;
    }
    if (row.action === "blocked" && row.next_step) {
      why.append(copyable(row.next_step));
      any = true;
    }
    if (job) {
      any = true;
      if (job.state === "running") why.append(el("span", "Working: " + job.stage + "…"));
      if (job.state === "ready" && job.address) why.append(el("span", "Opened at " + job.address + " "));
      if (job.url) {
        const again = el("button", "Open project tab");
        again.type = "button";
        again.addEventListener("click", () => {
          window.open(job.url, "_blank", "noopener");
          job.url = null;
          render();
        });
        why.append(again);
      }
      if (job.err) {
        why.append(el("span", job.err.message + " ", "error"));
        if (job.err.next_step) why.append(copyable(job.err.next_step));
      }
    }
    if (any) node.append(why);
    return node;
  }

  function render() {
    const inv = view.inv;
    if (!inv) return;
    const list = $("list");
    list.replaceChildren();
    $("status").textContent = inv.discovering ? "Asking hosts…" : "Updated " + when(inv.generated_at);
    $("refresh").disabled = inv.discovering;
    const empty = $("empty");
    empty.hidden = !inv.empty_hint;
    empty.textContent = inv.empty_hint || "";
    const notice = $("notice");
    notice.hidden = !view.notice;
    notice.textContent = view.notice || "";

    for (const host of inv.hosts) {
      const rows = inv.rows.filter((row) => row.host === host.name && matches(host, row));
      const hostMatch = !view.filter.trim() || host.name.toLowerCase().includes(view.filter.trim().toLowerCase());
      if (!rows.length && !hostMatch) continue;
      const head = el("div", null, "host");
      head.append(el("h2", host.name), hostBadges(host));
      if (host.observed_at && host.state !== "reachable") head.append(el("span", "last seen " + when(host.observed_at), "badge"));
      list.append(head);
      if (host.error) {
        const note = el("p", host.error + " ", "hostnote");
        if (host.next_step) note.append(copyable(host.next_step));
        list.append(note);
      }
      for (const row of rows) list.append(rowNode(host, row));
    }
  }

  async function loadInventory() {
    const res = await api("GET", "/api/inventory");
    if (res.ok) {
      view.inv = res.data;
      render();
    } else if (res.status === 401 || res.status === 403) {
      view.notice = "Home signed you out. Press Enter in the terminal running remo home for a fresh sign-in link.";
      render();
    }
  }

  async function tick() {
    await loadInventory();
    const busy = view.inv && view.inv.discovering;
    window.setTimeout(tick, busy ? 500 : 5000);
  }

  async function refresh() {
    view.notice = null;
    await api("POST", "/api/refresh", {});
    await loadInventory();
  }

  function consent(row, error) {
    $("consent-message").textContent = error.message;
    $("consent-notice").textContent = error.cost_notice || "";
    $("consent").hidden = false;
    $("consent-start").onclick = () => {
      $("consent").hidden = true;
      launch(row, true);
    };
    $("consent-cancel").onclick = () => {
      $("consent").hidden = true;
      view.notice = "Nothing was started." + (row.next_step ? " Start it later with: " + row.next_step : " Start the host from the command line, then refresh.");
      render();
    };
  }

  async function launch(row, confirmStart) {
    // Open the tab on the click itself, so the browser allows it; it is sent to the editor later.
    const tab = window.open("about:blank", "_blank");
    if (tab) {
      try {
        tab.opener = null;
      } catch (_) {
        /* the tab is already isolated */
      }
    }
    const job = { state: "running", stage: "resolving", address: null, url: null, err: null };
    view.jobs.set(row.target, job);
    render();
    const res = await api("POST", "/api/launch", { target: row.target, action: row.action, confirm_start: confirmStart });
    if (!res.ok) {
      if (tab) tab.close();
      view.jobs.delete(row.target);
      const error = res.data && res.data.error ? res.data.error : { kind: "failed", message: "Home did not answer.", next_step: null };
      if (error.kind === "consent-required") return consent(row, error);
      if (error.kind === "target-changed" || error.kind === "unknown-target") {
        view.notice = error.message + " The list was refreshed.";
        return refresh();
      }
      job.state = "refused";
      job.err = error;
      view.jobs.set(row.target, job);
      return render();
    }
    await follow(res.data.launch, job, tab);
  }

  async function follow(launchId, job, tab) {
    for (;;) {
      const res = await api("GET", "/api/launch/" + encodeURIComponent(launchId));
      if (!res.ok || !res.data) {
        if (tab) tab.close();
        job.state = "failed";
        job.err = { message: "Home lost track of this launch.", next_step: "Refresh the list." };
        return render();
      }
      const status = res.data;
      job.state = status.state;
      job.stage = status.stage;
      job.address = status.address;
      if (status.state === "running") {
        render();
        await new Promise((resolve) => window.setTimeout(resolve, 500));
        continue;
      }
      if (status.state === "ready") {
        if (status.url && tab && !tab.closed) tab.location.href = status.url;
        else if (status.url) job.url = status.url;
        // A joined launch: another poll took the single-use URL, and its tab signs in
        // on this origin; send this tab to the address (no secret) rather than leave it blank.
        else if (tab && !tab.closed && status.address) tab.location.href = status.address;
        else if (tab) tab.close();
      } else {
        if (tab) tab.close();
        job.err = status.error;
      }
      render();
      if (status.state !== "ready") {
        if (status.error && (status.error.kind === "target-changed" || status.error.kind === "unknown-target")) await refresh();
      } else {
        await loadInventory();
      }
      return;
    }
  }

  if (!token) {
    // Signed in by cookie but not in this tab: say how to get a fresh link, start nothing.
    $("signin").hidden = false;
    $("search").hidden = true;
    $("refresh").hidden = true;
    document.querySelector("main").hidden = true;
    return;
  }
  $("search").addEventListener("input", (event) => {
    view.filter = event.target.value;
    render();
  });
  $("refresh").addEventListener("click", refresh);
  tick();
})();
