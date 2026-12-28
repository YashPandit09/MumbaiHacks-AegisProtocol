    const API_BASE = window.BACKEND_BASE || "/api";
    const form = document.getElementById('statusForm');
    const statusCard = document.getElementById('statusCard');
    const statusContent = document.getElementById('statusContent');

    // Check if there's a claim ID in the URL
    const urlParams = new URLSearchParams(window.location.search);
    const urlClaimId = urlParams.get('id');
    if (urlClaimId) {
      document.getElementById('claimId').value = urlClaimId;
      checkStatus(urlClaimId);
    }

    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const claimId = document.getElementById('claimId').value.trim();
      if (!claimId) return;
      checkStatus(claimId);
    });

    function safeHref(rawUrl) {
      try {
        const parsed = new URL(String(rawUrl || ''), window.location.origin);
        if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
          return parsed.href;
        }
      } catch (_) {}
      return '';
    }

    async function checkStatus(claimId) {
      try {
        statusCard.style.display = 'block';
        statusContent.replaceChildren();
        const loadingP = document.createElement('p');
        const loadingEm = document.createElement('em');
        loadingEm.textContent = 'Loading claim status...';
        loadingP.appendChild(loadingEm);
        statusContent.appendChild(loadingP);

        const res = await fetch(`${API_BASE}/claims/${encodeURIComponent(claimId)}`);

        if (!res.ok) {
          throw new Error(`Claim not found (${res.status})`);
        }

        const data = await res.json();
        statusContent.replaceChildren();

        const heading = document.createElement('h3');
        heading.textContent = 'Claim Details';
        statusContent.appendChild(heading);

        const claimBox = document.createElement('div');
        claimBox.className = 'claim-text';
        claimBox.style.cssText = 'margin-left: 0; margin-bottom: 1.5rem; padding: 1rem; background: var(--bg-tertiary); border-radius: var(--radius-md);';
        claimBox.textContent = data.claim_text || data.normalized_text || '';
        statusContent.appendChild(claimBox);

        // Status, Verdict, and Grounding Badges
        const metaDiv = document.createElement('div');
        metaDiv.className = 'claim-meta';
        metaDiv.style.cssText = 'margin-bottom: 1rem; margin-top: 1rem; display: flex; gap: 0.5rem; flex-wrap: wrap;';

        const statusBadge = document.createElement('span');
        statusBadge.className = `badge ${data.status === 'completed' ? 'badge-true' : ''}`;
        statusBadge.textContent = String(data.status || 'unknown').toUpperCase();
        metaDiv.appendChild(statusBadge);

        if (data.verdict) {
          const verdictBadge = document.createElement('span');
          verdictBadge.className = `badge ${data.verdict === 'True' ? 'badge-true' : 'badge-false'}`;
          verdictBadge.textContent = data.verdict;
          metaDiv.appendChild(verdictBadge);
        }

        const evidenceList = Array.isArray(data.evidence) ? data.evidence : [];
        const groundingBadge = document.createElement('span');
        groundingBadge.className = 'badge';
        if (data.grounded && evidenceList.length > 0) {
          groundingBadge.textContent = `Based on ${evidenceList.length} sources`;
          groundingBadge.style.cssText = 'background: rgba(16, 185, 129, 0.15); color: #059669;';
        } else {
          groundingBadge.textContent = 'Ungrounded';
          groundingBadge.style.cssText = 'background: rgba(245, 158, 11, 0.15); color: #d97706;';
        }
        metaDiv.appendChild(groundingBadge);

        if (data.search_provider) {
          const providerBadge = document.createElement('span');
          providerBadge.className = 'badge';
          providerBadge.textContent = `Search: ${data.search_provider}`;
          metaDiv.appendChild(providerBadge);
        }

        if (data.model_used) {
          const modelBadge = document.createElement('span');
          modelBadge.className = 'badge';
          modelBadge.textContent = `Model: ${data.model_used}`;
          metaDiv.appendChild(modelBadge);
        }

        if (data.fallback_used) {
          const fallbackBadge = document.createElement('span');
          fallbackBadge.className = 'badge';
          fallbackBadge.textContent = 'answered by fallback model';
          metaDiv.appendChild(fallbackBadge);
        }
        statusContent.appendChild(metaDiv);

        if (data.confidence !== null && data.confidence !== undefined) {
          const confP = document.createElement('p');
          const confStrong = document.createElement('strong');
          confStrong.textContent = 'Confidence: ';
          confP.appendChild(confStrong);
          confP.appendChild(document.createTextNode(`${(Number(data.confidence) * 100).toFixed(0)}%`));
          statusContent.appendChild(confP);
        }

        if (data.severity) {
          const sevP = document.createElement('p');
          const sevStrong = document.createElement('strong');
          sevStrong.textContent = 'Severity: ';
          sevP.appendChild(sevStrong);
          sevP.appendChild(document.createTextNode(String(data.severity)));
          statusContent.appendChild(sevP);
        }

        if (data.error_message) {
          const errDiv = document.createElement('div');
          errDiv.className = 'debug-banner error';
          errDiv.textContent = data.error_message;
          statusContent.appendChild(errDiv);
        }

        if (data.explanation) {
          const reasonWrap = document.createElement('div');
          reasonWrap.style.marginTop = '1.5rem';
          const reasonH = document.createElement('h4');
          reasonH.style.marginBottom = '0.5rem';
          reasonH.textContent = 'Explanation';
          const reasonP = document.createElement('p');
          reasonP.style.cssText = 'line-height: 1.7; color: var(--text-secondary);';
          reasonP.textContent = data.explanation;
          reasonWrap.appendChild(reasonH);
          reasonWrap.appendChild(reasonP);
          statusContent.appendChild(reasonWrap);
        }

        if (evidenceList.length > 0) {
          const evWrap = document.createElement('div');
          evWrap.style.marginTop = '1.5rem';
          const evH = document.createElement('h4');
          evH.style.marginBottom = '0.75rem';
          evH.textContent = `Evidence (${evidenceList.length} items)`;
          evWrap.appendChild(evH);

          const evGrid = document.createElement('div');
          evGrid.style.cssText = 'display: grid; gap: 1rem;';

          evidenceList.forEach((ev, i) => {
            const cardDiv = document.createElement('div');
            cardDiv.style.cssText = 'padding: 1rem; background: var(--bg-tertiary); border-radius: var(--radius-md); border-left: 3px solid var(--primary);';

            if (ev.stance) {
              const stanceSpan = document.createElement('span');
              stanceSpan.className = 'badge';
              stanceSpan.style.marginBottom = '0.5rem';
              stanceSpan.textContent = String(ev.stance).toUpperCase();
              cardDiv.appendChild(stanceSpan);
            }

            if (ev.tier) {
              const tierSpan = document.createElement('span');
              tierSpan.className = 'badge';
              tierSpan.style.marginBottom = '0.5rem';
              tierSpan.style.fontSize = '0.75rem';
              tierSpan.style.opacity = '0.8';
              tierSpan.textContent = 'Tier ' + String(ev.tier) + ' source';
              cardDiv.appendChild(tierSpan);
            }

            const sumP = document.createElement('p');
            sumP.style.cssText = 'margin: 0.25rem 0 0 0; color: var(--text-primary); font-weight: 500;';
            sumP.textContent = ev.summary || ev.text || `Evidence item ${i + 1}`;
            cardDiv.appendChild(sumP);

            const href = safeHref(ev.source_url || ev.url);
            if (href) {
              const linkP = document.createElement('p');
              linkP.style.cssText = 'margin: 0.5rem 0 0 0;';
              const a = document.createElement('a');
              a.href = href;
              a.target = '_blank';
              a.rel = 'noopener noreferrer';
              a.className = 'source-link';
              a.textContent = ev.title || ev.domain || href;
              linkP.appendChild(a);
              cardDiv.appendChild(linkP);
            }

            evGrid.appendChild(cardDiv);
          });

          evWrap.appendChild(evGrid);
          statusContent.appendChild(evWrap);
        }

        if (data.created_at || data.updated_at) {
          const tsDiv = document.createElement('div');
          tsDiv.style.cssText = 'margin-top: 1.5rem; padding-top: 1rem; border-top: 1px solid var(--border); font-size: 0.875rem; color: var(--text-muted);';
          if (data.created_at) {
            const cP = document.createElement('p');
            cP.style.margin = '0';
            cP.textContent = `Created: ${new Date(data.created_at).toLocaleString()}`;
            tsDiv.appendChild(cP);
          }
          if (data.updated_at) {
            const uP = document.createElement('p');
            uP.style.margin = '0.25rem 0 0 0';
            uP.textContent = `Last Updated: ${new Date(data.updated_at).toLocaleString()}`;
            tsDiv.appendChild(uP);
          }
          statusContent.appendChild(tsDiv);
        }

        if (data.status === 'pending' || data.status === 'in_progress') {
          const pendDiv = document.createElement('div');
          pendDiv.className = 'debug-banner info';
          pendDiv.style.marginTop = '1rem';
          pendDiv.textContent = 'This claim is still being processed. The page will auto-refresh in 5 seconds...';
          statusContent.appendChild(pendDiv);
          setTimeout(() => checkStatus(claimId), 5000);
        }
      } catch (err) {
        statusCard.style.display = 'block';
        statusContent.replaceChildren();
        const errDiv = document.createElement('div');
        errDiv.className = 'debug-banner error';
        errDiv.textContent = err.message || 'Error loading claim status. Please check the claim ID and try again.';
        statusContent.appendChild(errDiv);
      }
    }
