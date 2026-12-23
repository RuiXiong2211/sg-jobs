// Public site: the page's /api calls are answered from jobs.json and the visitor's own localStorage. No server, no account.
window.PUBLIC = true;
(() => {
  const KEY = "sgtj.mine";  // { jobs: { id: { status, notes, status_at, job: copy of the listing } }, added: [job, ...] }
  const read = () => { try { return { jobs: {}, added: [], ...JSON.parse(localStorage.getItem(KEY) || "{}") }; } catch { return { jobs: {}, added: [] }; } };
  const write = mine => localStorage.setItem(KEY, JSON.stringify(mine));
  const reply = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  const tracked = saved => Boolean(saved.status) && saved.status !== "new" && saved.status !== "hidden";
  let listings = null;
  const realFetch = window.fetch.bind(window);

  window.fetch = async (path, options = {}) => {
    if (typeof path !== "string" || !path.startsWith("/api/")) return realFetch(path, options);
    const body = options.body ? JSON.parse(options.body) : null, mine = read();
    if (path === "/api/jobs") {
      listings ??= await realFetch("jobs.json", { cache: "no-cache" }).then(response => response.json());
      // A copy of each job you track is kept, so it stays under My applications after it leaves the list.
      const listed = new Map(listings.jobs.map(job => [job.id, job]));
      const kept = Object.entries(mine.jobs).filter(([, saved]) => tracked(saved));
      for (const [id, saved] of kept) if (listed.has(id)) saved.job = listed.get(id);
      if (kept.length) write(mine);
      const gone = kept.filter(([id, saved]) => !listed.has(id) && saved.job).map(([, saved]) => ({ ...saved.job, closed: 1 }));
      const jobs = [...listings.jobs, ...gone, ...mine.added].map(job => {
        const { job: copy, ...state } = mine.jobs[job.id] || {};
        return { ...job, ...state };
      });
      return reply({ ...listings, jobs, fetching: false, progress: null, mails: [], gmail: false, logos: Object.keys(listings.logo_files) });
    }
    if (path === "/api/job" && body) {
      const saved = mine.jobs[body.id] || {};
      if (body.status && body.status !== saved.status) saved.status_at = "status_at" in body ? body.status_at : new Date().toISOString();
      if (body.status) saved.status = body.status;
      if (typeof body.notes === "string") saved.notes = body.notes;
      const listing = listings?.jobs.find(job => job.id === body.id);
      if (listing && tracked(saved)) saved.job = listing;
      mine.jobs[body.id] = saved; write(mine);
      return reply({ ok: true });
    }
    if (path.startsWith("/api/job?id=")) {  // only a preview is published; the full description stays on the employer's site
      const id = decodeURIComponent(path.slice("/api/job?id=".length));
      const preview = (listings?.jobs.find(job => job.id === id) || mine.jobs[id]?.job)?.preview;
      return reply({ description: preview ? preview + "\n\nThis is a preview. Open the posting for the full description." : "" });
    }
    if (path === "/api/add" && body) {
      const url = String(body.url || "").trim();
      if (!/^https?:\/\//.test(url)) return reply({ error: "Enter a link starting with https://" }, 400);
      const id = "added:" + url, now = new Date().toISOString();
      mine.added = mine.added.filter(job => job.id !== id).concat([{ id, source: "manual", company: String(body.company).slice(0, 200), title: String(body.title).slice(0, 300),
        url, location: "", region: "singapore", role: null, level: null, posted: now, salary_min: null, salary_max: null, agency: 0, team: "",
        salary_from_mcf: 0, first_seen: now, view_only: 0, closed: 0, status: "new", notes: "", status_at: null }]);
      mine.jobs[id] = { ...(mine.jobs[id] || {}), status: "shortlisted", status_at: now };
      write(mine);
      return reply({ matched: false });
    }
    return reply({ error: "Not available on the public site" }, 400);
  };
})();
