        let currentAsset = 'Deepika Padukone';
        // Kept strictly in memory (never stored in web storage, cookies, or URLs).
        let adminKeyMemory = '';

        function getAdminKey() {
            const input = document.getElementById('adminApiKey');
            if (input) adminKeyMemory = input.value.trim();
            return adminKeyMemory;
        }

        function setAdminStatus(msg) {
            const el = document.getElementById('adminActionStatus');
            if (el) el.textContent = msg;
        }

        async function selectAsset(name) {
            currentAsset = name;
            document.getElementById('currentAsset').textContent = name;
            document.querySelectorAll('.asset-item').forEach(el => {
                el.classList.remove('active');
                if (el.textContent.includes(name)) el.classList.add('active');
            });
            await refreshFeed();
        }

        async function refreshFeed() {
            const feed = document.getElementById('threatFeed');
            const loader = document.getElementById('loadingState');
            feed.replaceChildren();
            loader.classList.remove('hidden');

            const key = getAdminKey();
            const headers = { 'Content-Type': 'application/json' };
            const identifiers = { box_office: true };
            // Apify-backed social scraping is admin-only; public scans stay news/box-office only.
            if (key) {
                headers['X-API-Key'] = key;
                identifiers.instagram_url = 'https://www.instagram.com/viralbhayani/';
                identifiers.hashtag = '#' + currentAsset.replace(/\s+/g, '');
            }

            try {
                const response = await fetch('/api/trending/scan', {
                    method: 'POST',
                    headers,
                    body: JSON.stringify({
                        asset_name: currentAsset,
                        identifiers
                    })
                });
                if (response.status === 401) {
                    setAdminStatus('Admin key required for Apify social scraping (401).');
                    return;
                }
                if (response.status === 503) {
                    const errData = await response.json().catch(() => ({}));
                    if (errData?.detail?.code === 'admin_not_configured') {
                        setAdminStatus('Admin key required: ADMIN_API_KEY is not configured on this server (503).');
                        return;
                    }
                    setAdminStatus(errData?.detail?.error || 'Service unavailable (503).');
                    return;
                }
                const data = await response.json();
                renderFeed(data);
            } catch (e) {
                console.error(e);
                const errDiv = document.createElement('div');
                errDiv.className = 'error-msg';
                errDiv.textContent = 'Failed to fetch data: ' + escapeHtml(String(e.message));
                feed.appendChild(errDiv);
            } finally {
                loader.classList.add('hidden');
            }
        }

        async function deployWarRoomResponse(event) {
            event.preventDefault();
            const eventId = parseInt(document.getElementById('deployEventId')?.value || '', 10);
            const responseType = document.getElementById('deployType')?.value || 'official_denial';
            if (!Number.isFinite(eventId) || eventId < 1) {
                setAdminStatus('Enter a valid numeric event ID.');
                return;
            }
            const headers = { 'Content-Type': 'application/json' };
            const key = getAdminKey();
            if (key) headers['X-API-Key'] = key;

            setAdminStatus('Deploying response...');
            try {
                const res = await fetch('/api/deploy-response', {
                    method: 'POST',
                    headers,
                    body: JSON.stringify({ event_id: eventId, response_type: responseType }),
                });
                if (res.status === 401) {
                    setAdminStatus('Admin key required: enter a valid X-API-Key to deploy (401).');
                    return;
                }
                if (res.status === 503) {
                    const errData = await res.json().catch(() => ({}));
                    if (errData?.detail?.code === 'admin_not_configured') {
                        setAdminStatus('Admin key required: ADMIN_API_KEY is not configured on this server (503).');
                        return;
                    }
                    setAdminStatus(errData?.detail?.error || 'Service unavailable (503).');
                    return;
                }
                if (!res.ok) {
                    setAdminStatus('Deploy failed (HTTP ' + res.status + ').');
                    return;
                }
                const data = await res.json();
                setAdminStatus('Response deployed: ' + String(data.response_type || responseType) + ' (event ' + String(data.event_id || eventId) + ').');
            } catch (e) {
                setAdminStatus('Deploy request failed: ' + String(e.message || e));
            }
        }

        function renderFeed(data) {
            const feed = document.getElementById('threatFeed');
            const sources = data.sources || {};

            if (sources.box_office && sources.box_office.source) {
                feed.appendChild(makeClaimCard({
                    className: 'threat-card',
                    title: 'Box Office: ' + escapeHtml(String(data.asset_name)),
                    summary: 'Net India: ' + escapeHtml(String(sources.box_office.net_india)) +
                             ' | Gross: ' + escapeHtml(String(sources.box_office.gross_worldwide)),
                }));
            }

            (sources.news || []).forEach(item => {
                feed.appendChild(makeClaimCard({
                    className: 'threat-card',
                    title: escapeHtml(String(item.title || '')),
                    summary: escapeHtml(String(item.summary || 'No analysis available')),
                    url: item.link,
                    linkText: escapeHtml(String(item.title || '')),
                }));
            });

            (sources.paparazzi || []).forEach(item => {
                feed.appendChild(makeClaimCard({
                    className: 'threat-card',
                    title: escapeHtml(String((item.caption ? item.caption.substring(0, 80) + '...') : 'Instagram Post')),
                    summary: escapeHtml(String(item.summary || 'Paparazzi update')),
                    url: item.url,
                    linkText: escapeHtml(String(item.title || 'Instagram Post')),
                }));
            });

            (sources.fan_wars || []).forEach(item => {
                feed.appendChild(makeClaimCard({
                    className: 'threat-card',
                    title: escapeHtml(String(item.text || '')),
                    summary: 'Fan War Activity',
                    url: item.url,
                    linkText: escapeHtml(String(item.text || '')),
                }));
            });

            if (feed.children.length === 0) {
                const empty = document.createElement('div');
                empty.className = 'empty-state';
                empty.textContent = 'No recent activity found.';
                feed.appendChild(empty);
            }
        }

        function showAddAssetModal() {
            alert('Add Asset feature coming soon!');
        }

        document.querySelectorAll('.asset-item[data-asset]').forEach(el => {
            el.addEventListener('click', () => selectAsset(el.dataset.asset || ''));
        });
        document.getElementById('addAssetBtn').addEventListener('click', showAddAssetModal);
        document.getElementById('refreshFeedBtn').addEventListener('click', refreshFeed);
        const deployForm = document.getElementById('deployResponseForm');
        if (deployForm) deployForm.addEventListener('submit', deployWarRoomResponse);
        const adminKeyInput = document.getElementById('adminApiKey');
        if (adminKeyInput) adminKeyInput.addEventListener('input', () => { adminKeyMemory = adminKeyInput.value.trim(); });

        refreshFeed();
