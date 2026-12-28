(function () {
  // Kept strictly in memory (never written to web storage, cookies, or URLs).
  let adminKeyMemory = "";

  const keyInput = document.getElementById("adminApiKey");
  const form = document.getElementById("personalScanForm");
  const statusEl = document.getElementById("personalScanStatus");
  const resultsEl = document.getElementById("personalScanResults");

  if (keyInput) {
    keyInput.addEventListener("input", () => {
      adminKeyMemory = keyInput.value.trim();
    });
  }

  function setStatus(msg) {
    if (statusEl) statusEl.textContent = msg;
  }

  function renderResults(data) {
    if (!resultsEl) return;
    resultsEl.replaceChildren();
    const mentions = data.mentions || [];
    if (mentions.length === 0) {
      setStatus("Scan complete: 0 mentions found.");
      return;
    }
    setStatus(
      `Scan complete: ${data.total_mentions || mentions.length} mentions, ${data.high_risk_count || 0} high-risk.`
    );
    mentions.forEach((item) => {
      resultsEl.appendChild(
        makeClaimCard({
          className: "threat-card",
          title: String(item.title || item.author || item.source || "Mention"),
          summary: String(item.snippet || item.content || ""),
          url: item.url,
          linkText: String(item.source || "Source"),
        })
      );
    });
  }

  if (form) {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const name = (document.getElementById("vipName")?.value || "").trim();
      const twitter = (document.getElementById("vipHandle")?.value || "").trim();
      adminKeyMemory = (keyInput?.value || "").trim();
      if (!name) return;

      const headers = { "Content-Type": "application/json" };
      if (adminKeyMemory) headers["X-API-Key"] = adminKeyMemory;

      setStatus("Running admin scan...");
      resultsEl?.replaceChildren();

      try {
        const res = await fetch("/api/personal/scan", {
          method: "POST",
          headers,
          body: JSON.stringify({
            name,
            official_handles: twitter ? { twitter } : {},
          }),
        });
        if (res.status === 401) {
          setStatus("Admin key required: enter a valid X-API-Key above and retry.");
          return;
        }
        if (res.status === 503) {
          const errData = await res.json().catch(() => ({}));
          if (errData?.detail?.code === "admin_not_configured") {
            setStatus("Admin key required: ADMIN_API_KEY is not configured on this server (503).");
            return;
          }
          setStatus(errData?.detail?.error || "Service unavailable (503).");
          return;
        }
        if (!res.ok) {
          setStatus(`Scan failed (HTTP ${res.status}).`);
          return;
        }
        renderResults(await res.json());
      } catch (err) {
        setStatus("Request failed: " + String(err.message || err));
      }
    });
  }
})();
