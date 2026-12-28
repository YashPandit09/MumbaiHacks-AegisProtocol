        let currentAsset = 'Deepika Padukone';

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

            try {
                const response = await fetch('/api/trending/scan', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        asset_name: currentAsset,
                        identifiers: {
                            instagram_url: 'https://www.instagram.com/viralbhayani/',
                            hashtag: '#' + currentAsset.replace(/\s+/g, ''),
                            box_office: true
                        }
                    })
                });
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

        refreshFeed();
