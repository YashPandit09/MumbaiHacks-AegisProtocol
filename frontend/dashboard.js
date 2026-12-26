const API_BASE = window.BACKEND_BASE || "/api";
const API_URL = `${API_BASE}/dashboard/claims`;

function updateStatCards(items) {
  const trueCount = items.filter(i => String(i.verdict).toLowerCase() === "true").length;
  const falseCount = items.filter(i => String(i.verdict).toLowerCase() === "false").length;
  const misleadingCount = items.filter(i => String(i.verdict).toLowerCase() === "misleading").length;
  const unverifiedCount = items.length - (trueCount + falseCount + misleadingCount);

  const elTrue = document.getElementById('trueCount');
  const elFalse = document.getElementById('falseCount');
  const elMis = document.getElementById('misleadingCount');
  const elUnv = document.getElementById('unverifiedCount');
  if (elTrue) elTrue.textContent = trueCount;
  if (elFalse) elFalse.textContent = falseCount;
  if (elMis) elMis.textContent = misleadingCount;
  if (elUnv) elUnv.textContent = unverifiedCount;

  return { trueCount, falseCount, misleadingCount, unverifiedCount };
}

function buildPieChart(stats) {
  const ctx = document.getElementById('pieChart') || document.getElementById('claimsPieChart');
  if (!ctx) return;

  new Chart(ctx, {
    type: 'doughnut',
    data: {
      labels: ['True', 'False', 'Misleading', 'Unverified'],
      datasets: [{
        data: [stats.trueCount, stats.falseCount, stats.misleadingCount, stats.unverifiedCount],
        backgroundColor: [
          'rgba(16, 185, 129, 0.8)',
          'rgba(239, 68, 68, 0.8)',
          'rgba(251, 191, 36, 0.8)',
          'rgba(139, 92, 246, 0.8)'
        ],
        borderColor: [
          '#10b981',
          '#ef4444',
          '#fbbf24',
          '#8b5cf6'
        ],
        borderWidth: 2
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: {
          position: 'bottom',
          labels: {
            color: '#cbd5e1',
            font: {
              size: 12,
              family: 'Inter'
            },
            padding: 12
          }
        }
      }
    }
  });
}

function buildBarChart(stats) {
  const ctx = document.getElementById('barChart') || document.getElementById('claimsBarChart');
  if (!ctx) return;

  new Chart(ctx, {
    type: 'bar',
    data: {
      labels: ['True', 'False', 'Misleading', 'Unverified'],
      datasets: [{
        label: 'Claims',
        data: [stats.trueCount, stats.falseCount, stats.misleadingCount, stats.unverifiedCount],
        backgroundColor: [
          'rgba(16, 185, 129, 0.7)',
          'rgba(239, 68, 68, 0.7)',
          'rgba(251, 191, 36, 0.7)',
          'rgba(139, 92, 246, 0.7)'
        ],
        borderColor: [
          '#10b981',
          '#ef4444',
          '#fbbf24',
          '#8b5cf6'
        ],
        borderWidth: 2,
        borderRadius: 6
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: {
          display: false
        }
      },
      scales: {
        y: {
          beginAtZero: true,
          ticks: {
            color: '#cbd5e1',
            font: {
              family: 'Inter'
            }
          },
          grid: {
            color: 'rgba(203, 213, 225, 0.1)'
          }
        },
        x: {
          ticks: {
            color: '#cbd5e1',
            font: {
              family: 'Inter'
            }
          },
          grid: {
            display: false
          }
        }
      }
    }
  });
}

function buildCard(item) {
  const card = document.createElement("div");
  card.className = "claim-card";

  // Green indicator dot
  const indicator = document.createElement("div");
  indicator.className = "claim-indicator";

  const title = document.createElement("h3");
  title.className = "claim-text";
  title.textContent = item.claim || "";

  // Verdict badge - shown in collapsed state
  const badgeContainer = document.createElement("div");
  badgeContainer.style.marginLeft = "2rem";
  badgeContainer.style.marginBottom = "0.75rem";

  const badge = document.createElement("span");
  const isTrue = String(item.verdict).toLowerCase() === "true";
  badge.className = `badge ${isTrue ? "badge-true" : "badge-false"}`;
  badge.textContent = isTrue ? "True" : "False";
  badgeContainer.appendChild(badge);

  if (item.source) {
    const sourceTag = document.createElement("span");
    sourceTag.className = "badge";
    sourceTag.style.marginLeft = "0.5rem";
    sourceTag.style.background = "rgba(148, 163, 184, 0.2)";
    sourceTag.style.color = "#64748b";
    sourceTag.textContent = item.source;
    badgeContainer.appendChild(sourceTag);
  }

  const summary = document.createElement("p");
  summary.className = "claim-summary";
  summary.textContent = item.explanation || "";

  const btn = document.createElement("button");
  btn.className = "toggle-btn";
  btn.textContent = "Show Evidence";

  const evidence = document.createElement("div");
  evidence.className = "evidence-section";

  const evidenceContent = document.createElement("div");
  evidenceContent.className = "evidence-content";
  const initialMsg = document.createElement("p");
  initialMsg.style.color = "#64748b";
  initialMsg.textContent = "Loading AI explanation...";
  evidenceContent.appendChild(initialMsg);

  evidence.appendChild(evidenceContent);

  function safeHref(rawUrl) {
    try {
      const parsed = new URL(String(rawUrl || ""), window.location.origin);
      if (parsed.protocol === "http:" || parsed.protocol === "https:") {
        return parsed.href;
      }
    } catch (_) {}
    return "";
  }

  btn.addEventListener("click", async () => {
    const isExpanded = card.classList.contains("expanded");

    if (!isExpanded) {
      card.classList.add("expanded");
      btn.textContent = "Hide Evidence";

      try {
        evidenceContent.replaceChildren();
        const loadingP = document.createElement("p");
        loadingP.style.color = "#64748b";
        loadingP.textContent = "Generating AI explanation...";
        evidenceContent.appendChild(loadingP);

        const response = await fetch(`${API_BASE}/explain-claim`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            claim: item.claim,
            verdict: item.verdict
          })
        });

        const data = await response.json();
        if (!response.ok) {
          throw new Error((data && data.detail && data.detail.error) || `HTTP ${response.status}`);
        }

        evidenceContent.replaceChildren();

        // Verdict + Grounding badges
        const badgeBlock = document.createElement("div");
        badgeBlock.className = "evidence-block";

        const verdictBadge = document.createElement("span");
        verdictBadge.className = `badge ${isTrue ? "badge-true" : "badge-false"}`;
        verdictBadge.textContent = isTrue ? "True" : "False";
        badgeBlock.appendChild(verdictBadge);

        const links = Array.isArray(data.evidence) ? data.evidence.slice() : [];
        if (links.length === 0 && data.evidence_url) {
          links.push({ source_url: data.evidence_url, title: data.evidence_url });
        }
        const sourceCount = typeof data.sources_count === "number" ? data.sources_count : links.length;
        const groundingBadge = document.createElement("span");
        groundingBadge.className = "badge";
        groundingBadge.style.marginLeft = "0.5rem";
        if (data.grounded && sourceCount > 0) {
          groundingBadge.textContent = `Based on ${sourceCount} sources`;
          groundingBadge.style.background = "rgba(16, 185, 129, 0.15)";
          groundingBadge.style.color = "#059669";
        } else {
          groundingBadge.textContent = "Ungrounded";
          groundingBadge.style.background = "rgba(245, 158, 11, 0.15)";
          groundingBadge.style.color = "#d97706";
        }
        badgeBlock.appendChild(groundingBadge);
        evidenceContent.appendChild(badgeBlock);

        // AI Analysis block (textContent only)
        const analysisBlock = document.createElement("div");
        analysisBlock.className = "evidence-block";
        const analysisTitle = document.createElement("h4");
        analysisTitle.textContent = "AI Analysis:";
        const analysisText = document.createElement("p");
        analysisText.textContent = data.explanation || "Unable to generate explanation.";
        analysisBlock.appendChild(analysisTitle);
        analysisBlock.appendChild(analysisText);
        evidenceContent.appendChild(analysisBlock);

        // Evidence Links block (every item as <a target="_blank" rel="noopener noreferrer">)
        const linksBlock = document.createElement("div");
        linksBlock.className = "evidence-block";
        const linksTitle = document.createElement("h4");
        linksTitle.textContent = "Evidence Links:";
        linksBlock.appendChild(linksTitle);

        const validLinks = links.filter((ev) => safeHref(ev.source_url || ev.url));
        if (validLinks.length > 0) {
          const ul = document.createElement("ul");
          ul.style.paddingLeft = "1.25rem";
          ul.style.margin = "0.5rem 0";
          validLinks.forEach((ev) => {
            const li = document.createElement("li");
            const a = document.createElement("a");
            a.href = safeHref(ev.source_url || ev.url);
            a.target = "_blank";
            a.rel = "noopener noreferrer";
            a.textContent = ev.title || ev.domain || ev.source_url || ev.url;
            if (ev.tier) {
              const tierSpan = document.createElement("span");
              tierSpan.style.fontSize = "0.7rem";
              tierSpan.style.opacity = "0.7";
              tierSpan.style.marginRight = "0.4rem";
              tierSpan.textContent = "[Tier " + String(ev.tier) + "] ";
              li.insertBefore(tierSpan, a);
            }
            li.appendChild(a);
            ul.appendChild(li);
          });
          linksBlock.appendChild(ul);
        } else {
          const noLink = document.createElement("span");
          noLink.style.color = "#94a3b8";
          noLink.textContent = "No link available";
          linksBlock.appendChild(noLink);
        }
        evidenceContent.appendChild(linksBlock);
        card.dataset.loaded = "1";
      } catch (error) {
        evidenceContent.replaceChildren();
        const errBlock = document.createElement("div");
        errBlock.className = "evidence-block";
        const errP = document.createElement("p");
        errP.style.color = "#ef4444";
        errP.textContent = `Failed to load AI explanation: ${error.message || "Please try again."}`;
        errBlock.appendChild(errP);
        evidenceContent.appendChild(errBlock);
      }
    } else {
      card.classList.remove("expanded");
      btn.textContent = "Show Evidence";
    }
  });

  card.appendChild(indicator);
  card.appendChild(title);
  card.appendChild(badgeContainer);
  card.appendChild(summary);
  card.appendChild(btn);
  card.appendChild(evidence);
  return card;
}

async function init() {
  try {
    console.time("fetch-dashboard-claims");
    const res = await fetch(API_URL, { cache: "no-store" });
    if (!res.ok) {
      const container = document.getElementById("claimsContainer");
      if (container) container.innerHTML = "";
      const dbg = document.getElementById("debugArea");
      if (dbg) { dbg.style.display = "block"; const b=document.createElement("div"); b.className="debug-banner error"; b.textContent=`Failed to load dashboard claims (${res.status})`; dbg.appendChild(b);} 
      return;
    }
    const data = await res.json();
    console.timeEnd("fetch-dashboard-claims");

    const container = document.getElementById("claimsContainer");
    if (container) {
      container.innerHTML = "";
      data.forEach(item => container.appendChild(buildCard(item)));
    }

    // Update stat cards and build charts
    const stats = updateStatCards(data);
    buildPieChart(stats);
    buildBarChart(stats);
  } catch (e) {
    const container = document.getElementById("claimsContainer");
    if (container) container.innerHTML = "";
    const dbg = document.getElementById("debugArea");
    if (dbg) { dbg.style.display = "block"; const b=document.createElement("div"); b.className="debug-banner error"; b.textContent=`Error fetching dashboard data: ${e}`; dbg.appendChild(b);} 
  }
}

window.addEventListener("DOMContentLoaded", init);

// Search and Filter Functionality
window.addEventListener("DOMContentLoaded", () => {
  let allClaims = [];

  // Store all claims for filtering
  async function loadAllClaims() {
    try {
      const res = await fetch(API_URL, { cache: "no-store" });
      if (!res.ok) return;
      allClaims = await res.json();
      renderFilteredClaims();
    } catch (e) {
      console.error('Error loading claims for filtering:', e);
    }
  }

  // Render filtered claims
  function renderFilteredClaims() {
    const container = document.getElementById("claimsContainer");
    if (!container) return;

    // Get current filters
    const searchTerm = document.getElementById('searchInput')?.value.toLowerCase() || '';
    const activeFilter = document.querySelector('.filter-btn.active')?.dataset.filter || 'all';

    // Filter claims
    let filtered = allClaims.filter(claim => {
      // Search filter
      const matchesSearch = !searchTerm || 
        (claim.claim || '').toLowerCase().includes(searchTerm) ||
        (claim.explanation || '').toLowerCase().includes(searchTerm);

      // Verdict filter
      const matchesFilter = activeFilter === 'all' || 
        String(claim.verdict).toLowerCase() === activeFilter.toLowerCase();

      return matchesSearch && matchesFilter;
    });

    // Clear and render
    container.innerHTML = "";
    if (filtered.length === 0) {
      container.innerHTML = '<p style="textAlign: center; color: var(--text-muted); padding: 3rem;">No claims match your filters.</p>';
    } else {
      filtered.forEach(item => container.appendChild(buildCard(item)));
    }

    // Update stats with filtered data
    const stats = updateStatCards(filtered);
  }

  // Search input
  const searchInput = document.getElementById('searchInput');
  if (searchInput) {
    let searchTimeout;
    searchInput.addEventListener('input', () => {
      clearTimeout(searchTimeout);
      searchTimeout = setTimeout(renderFilteredClaims, 300); // Debounce
    });
  }

  // Filter buttons
  const filterButtons = document.querySelectorAll('.filter-btn');
  filterButtons.forEach(btn => {
    btn.addEventListener('click', () => {
      filterButtons.forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      renderFilteredClaims();
    });
  });

  // Refresh button
  const refreshBtn = document.getElementById('refreshBtn');
  if (refreshBtn) {
    refreshBtn.addEventListener('click', async () => {
      refreshBtn.classList.add('spinning');
      await loadAllClaims();
      await init(); // Reload charts
      setTimeout(() => refreshBtn.classList.remove('spinning'), 1000);
    });
  }

  // Initial load
  loadAllClaims();
});
