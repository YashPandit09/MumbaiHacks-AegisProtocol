    // Fetch trending misinformations (false claims)
    async function fetchTrendingMisinformations() {
      const API_BASE = window.BACKEND_BASE || "/api";
      const container = document.getElementById('trendingClaims');

      try {
        const res = await fetch(`${API_BASE}/dashboard/claims`);

        if (!res.ok) {
          const errorText = await res.text();
          throw new Error(`API returned ${res.status}: ${errorText}`);
        }

        const claims = await res.json();

        // Filter only false claims and get top 6
        const falseClaims = claims.filter(claim => claim.verdict === 'False').slice(0, 6);

        if (falseClaims.length === 0) {
          container.replaceChildren();
          const p = document.createElement('p');
          p.className = 'no-data';
          p.textContent = 'No trending misinformations at the moment.';
          container.appendChild(p);
          return;
        }

        container.replaceChildren();
        falseClaims.forEach(claim => {
          const card = document.createElement('div');
          card.className = 'trending-card';

          const badgeDiv = document.createElement('div');
          badgeDiv.className = 'trending-badge';
          const badge = document.createElement('span');
          badge.className = 'badge badge-false';
          badge.textContent = 'FALSE';
          badgeDiv.appendChild(badge);
          card.appendChild(badgeDiv);

          const h3 = document.createElement('h3');
          h3.className = 'trending-claim';
          h3.textContent = claim.claim || claim.claim_text || 'No claim text';
          card.appendChild(h3);

          const p = document.createElement('p');
          p.className = 'trending-reason';
          p.textContent = 'Verified as false by our AI system.';
          card.appendChild(p);

          const footer = document.createElement('div');
          footer.className = 'trending-footer';
          const span = document.createElement('span');
          span.className = 'trending-date';
          span.textContent = 'Recently verified';
          footer.appendChild(span);
          card.appendChild(footer);

          container.appendChild(card);
        });

      } catch (err) {
        container.replaceChildren();
        const p = document.createElement('p');
        p.className = 'error-msg';
        p.textContent = 'Unable to load trending misinformations: ' + escapeHtml(String(err.message));
        container.appendChild(p);
      }
    }

    // Load trending claims when page loads
    document.addEventListener('DOMContentLoaded', fetchTrendingMisinformations);

    // Animated counter function
    function animateCounter(element, target, suffix = '', duration = 2000) {
      const start = 0;
      const increment = target / (duration / 16);
      let current = start;

      const timer = setInterval(() => {
        current += increment;
        if (current >= target) {
          current = target;
          clearInterval(timer);
        }
        element.textContent = Math.floor(current) + suffix;
      }, 16);
    }

    // Fetch and update statistics
    async function updateStatistics() {
      const API_BASE = window.BACKEND_BASE || "/api";

      try {
        const res = await fetch(`${API_BASE}/dashboard/claims`);
        if (!res.ok) throw new Error('Failed to fetch');

        const claims = await res.json();

        // Calculate statistics
        const totalClaims = claims.length;
        const completed = claims.filter(c => c.status === 'completed');
        const pending = claims.filter(c => c.status === 'pending');

        // Animate counters
        const totalClaimsEl = document.getElementById('totalClaims');
        const activeClaimsEl = document.getElementById('activeClaims');

        if (totalClaimsEl) {
          animateCounter(totalClaimsEl, totalClaims);
        }

        if (activeClaimsEl) {
          animateCounter(activeClaimsEl, pending.length);
        }

      } catch (err) {
        console.error('Error fetching statistics:', err);
        // Show static numbers if API fails
        document.getElementById('totalClaims').textContent = '100+';
        document.getElementById('activeClaims').textContent = '2';
      }
    }

    // Initialize statistics on page load
    document.addEventListener('DOMContentLoaded', updateStatistics);
