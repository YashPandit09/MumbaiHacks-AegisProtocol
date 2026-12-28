    const API_BASE = window.BACKEND_BASE || "/api";
    const form = document.getElementById('claimForm');
    const resultCard = document.getElementById('resultCard');
    const resultContent = document.getElementById('resultContent');
    const resultActions = document.getElementById('resultActions');
    const submitBtn = document.getElementById('submitBtn');
    const btnText = document.getElementById('btnText');

    let currentClaimId = null;

    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const claimText = document.getElementById('claimText').value.trim();
      const sourceUrl = document.getElementById('sourceUrl').value.trim();

      if (!claimText) return;

      // Show loading state
      submitBtn.disabled = true;
      btnText.textContent = 'Submitting...';
      resultCard.style.display = 'none';

      try {
        const payload = { claim_text: claimText };
        if (sourceUrl) {
          payload.source_url = sourceUrl;
        }

        const res = await fetch(`${API_BASE}/claims/submit`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        });

        if (!res.ok) {
          throw new Error(`Server error: ${res.status}`);
        }

        const data = await res.json();
        currentClaimId = data.claim_id;

        resultCard.style.display = 'block';

        if (data.is_new === false) {
          // Existing claim
          resultContent.replaceChildren();
          const banner = document.createElement('div');
          banner.className = 'debug-banner info';
          const p1 = document.createElement('p');
          p1.style.margin = '0';
          p1.textContent = 'ℹ️ This claim was already processed!';
          banner.appendChild(p1);
          const p2 = document.createElement('p');
          p2.style.margin = '0.5rem 0 0 0';
          p2.textContent = 'Claim ID: ';
          const code = document.createElement('code');
          code.textContent = data.claim_id;
          p2.appendChild(code);
          banner.appendChild(p2);
          const p3 = document.createElement('p');
          p3.style.margin = '0.5rem 0 0 0';
          p3.textContent = 'Status: ';
          const badge = document.createElement('span');
          badge.className = 'badge ' + (data.status === 'completed' ? 'badge-true' : '');
          badge.textContent = data.status;
          p3.appendChild(badge);
          banner.appendChild(p3);
          resultContent.appendChild(banner);
        } else {
          // New claim
          resultContent.replaceChildren();
          const banner = document.createElement('div');
          banner.className = 'debug-banner info';
          const p1 = document.createElement('p');
          p1.style.margin = '0';
          p1.textContent = '✅ Claim submitted successfully!';
          banner.appendChild(p1);
          const p2 = document.createElement('p');
          p2.style.margin = '0.5rem 0 0 0';
          p2.textContent = 'Claim ID: ';
          const code2 = document.createElement('code');
          code2.textContent = data.claim_id;
          p2.appendChild(code2);
          banner.appendChild(p2);
          const p3 = document.createElement('p');
          p3.style.margin = '0.5rem 0 0 0';
          p3.textContent = 'Status: ';
          const badge2 = document.createElement('span');
          badge2.className = 'badge';
          badge2.textContent = data.status;
          p3.appendChild(badge2);
          banner.appendChild(p3);
          const p4 = document.createElement('p');
          p4.style.margin = '0.75rem 0 0 0';
          p4.style.fontSize = '0.875rem';
          p4.textContent = 'Our AI agents are now analyzing your claim. This typically takes 10-30 seconds.';
          banner.appendChild(p4);
          resultContent.appendChild(banner);
        }

        resultActions.style.display = 'block';

        // Scroll to result
        resultCard.scrollIntoView({ behavior: 'smooth', block: 'nearest' });

      } catch (err) {
        resultCard.style.display = 'block';
        resultContent.replaceChildren();
        const banner = document.createElement('div');
        banner.className = 'debug-banner error';
        banner.textContent = '❌ Error submitting claim: ' + escapeHtml(String(err.message)) + '. Please try again.';
        resultContent.appendChild(banner);
        resultActions.style.display = 'none';
      } finally {
        submitBtn.disabled = false;
        btnText.textContent = 'Submit Claim';
      }
    });

    // View status button
    document.getElementById('viewStatusBtn').addEventListener('click', () => {
      if (currentClaimId) {
        window.location.href = `status.html?id=${currentClaimId}`;
      }
    });

    // Submit another button
    document.getElementById('submitAnotherBtn').addEventListener('click', () => {
      form.reset();
      resultCard.style.display = 'none';
      currentClaimId = null;
      document.getElementById('claimText').focus();
    });

    // Character counter functionality
    const claimTextArea = document.getElementById('claimText');
    const charCounter = document.getElementById('charCounter');
    const maxChars = 1000;

    claimTextArea.addEventListener('input', () => {
      const currentLength = claimTextArea.value.length;
      charCounter.textContent = `${currentLength} / ${maxChars} characters`;

      // Add warning/error classes
      charCounter.classList.remove('warning', 'error');
      if (currentLength > maxChars * 0.9) {
        charCounter.classList.add('warning');
      }
      if (currentLength > maxChars) {
        charCounter.classList.add('error');
      }
    });

    // Function to fill example claims
    window.fillExample = function (exampleText) {
      claimTextArea.value = exampleText;
      // Trigger char counter update
      claimTextArea.dispatchEvent(new Event('input'));
      // Smooth scroll to form
      claimTextArea.scrollIntoView({ behavior: 'smooth', block: 'center' });
      // Focus textarea
      claimTextArea.focus();
    };

    document.querySelectorAll('.example-claim[data-example]').forEach((el) => {
      el.addEventListener('click', () => {
        window.fillExample(el.dataset.example || '');
      });
    });
