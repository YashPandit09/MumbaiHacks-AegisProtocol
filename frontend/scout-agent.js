    (function () {
      try {
        var params = new URLSearchParams(window.location.search);
        var b = params.get('backend');
        if (b) { window.BACKEND_BASE = String(b).replace(/\/$/, ''); }
      } catch (e) { }
    })();
    const API_BASE = (typeof window !== 'undefined' && window.BACKEND_BASE) ? window.BACKEND_BASE : '/api';

    async function fetchWithRetry(url, options = {}, retries = 3, delayMs = 800) {
      for (let i = 0; i < retries; i++) {
        try {
          const res = await fetch(url, options);
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          return res.json();
        } catch (e) {
          if (i === retries - 1) throw e;
          await new Promise(r => setTimeout(r, delayMs * Math.pow(2, i)));
        }
      }
    }

    function renderList(gridId, items, limit = 3) {
      const grid = document.getElementById(gridId);
      grid.innerHTML = '';
      const sourceItems = (items && items.length ? items : [
        { title: 'Global markets update', source: 'Market News', link: '#' },
        { title: 'Tech stocks mixed amid earnings', source: 'Market News', link: '#' },
        { title: 'Energy sector advances on crude gains', source: 'Market News', link: '#' }
      ]);
      sourceItems.slice(0, limit).forEach(it => {
        const card = document.createElement('div');
        card.className = 'claim-card';
        const h = document.createElement('h3'); h.className = 'claim-title'; h.textContent = it.title || '';
        const p = document.createElement('p'); p.textContent = it.source ? `${it.source}` : '';
        const a = document.createElement('a'); a.className = 'toggle-btn'; a.href = it.link || '#'; a.target = '_blank'; a.textContent = 'Open';
        card.appendChild(h); card.appendChild(p); card.appendChild(a);
        grid.appendChild(card);
      });
    }

    async function init() {
      try {
        const data = await fetchWithRetry(`${API_BASE}/trending-news`, { cache: 'no-store' }, 3, 800);
        let items = (data && Array.isArray(data.items) && data.items.length) ? data.items : [];
        let compactLimit = 3;
        renderList('trendingGrid', items, compactLimit);
        const moreBtn = document.getElementById('trendingMore');
        moreBtn.onclick = () => {
          compactLimit = compactLimit === 3 ? 8 : 3;
          moreBtn.textContent = compactLimit === 3 ? 'Show more' : 'Show less';
          renderList('trendingGrid', items, compactLimit);
        };
      } catch (e) {
        renderList('trendingGrid', [], 3);
        const moreBtn = document.getElementById('trendingMore');
        if (moreBtn) { moreBtn.style.display = 'none'; }
      }
    }

    document.getElementById('analyzeForm').addEventListener('submit', async (e) => {
      e.preventDefault();
      const t = document.getElementById('tickerInput').value.trim();
      if (!t) return;
      try {
        const res = await fetchWithRetry(`${API_BASE}/scout/analyze`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ticker: t })
        }, 3, 800);
        const stock = res.stock || {};
        const news = res.news || {};
        const sr = document.getElementById('stockResult');
        sr.innerHTML = '';
        const card = document.createElement('div');
        card.className = 'claim-card';
        const h = document.createElement('h3'); h.className = 'claim-title'; h.textContent = `${res.ticker || t} — ${stock.current_price ? '₹' + stock.current_price : ''}`;
        const p1 = document.createElement('p'); p1.textContent = `Drop: ${stock.drop_percent ?? 0}%  •  Z-score: ${stock.z_score ?? 0}`;
        const p2 = document.createElement('p'); p2.textContent = `Crashing: ${stock.is_crashing ? 'Yes' : 'No'}`;
        card.appendChild(h); card.appendChild(p1); card.appendChild(p2);
        sr.appendChild(card);
        const cmp = (news.company || []).map(x => ({ title: x.title, source: x.source }));
        const ceo = (news.ceo || []).map(x => ({ title: x.title, source: x.source }));
        const ana = (news.analysis || []).map(x => ({ title: x.title, source: x.source }));
        renderList('companyNews', cmp, 3);
        renderList('ceoNews', ceo, 3);
        renderList('analysisNews', ana, 3);
      } catch (err) {
        const sr = document.getElementById('stockResult');
        sr.innerHTML = '';
        const card = document.createElement('div');
        card.className = 'claim-card';
        const h = document.createElement('h3'); h.className = 'claim-title'; h.textContent = `${t}`;
        const p1 = document.createElement('p'); p1.textContent = `Data unavailable. Showing general market headlines.`;
        card.appendChild(h); card.appendChild(p1);
        sr.appendChild(card);
        renderList('companyNews', [], 3);
        renderList('ceoNews', [], 3);
        renderList('analysisNews', [], 3);
      }
    });

    const demoBadge = document.getElementById('demoSyntheticBadge');
    if (demoBadge) {
      demoBadge.textContent = 'synthetic demo';
    }

    document.querySelectorAll('#tickerChips [data-ticker]').forEach((chip) => {
      chip.addEventListener('click', () => {
        const input = document.getElementById('tickerInput');
        if (input) {
          input.value = chip.getAttribute('data-ticker') || '';
        }
      });
    });

    window.addEventListener('DOMContentLoaded', init);
