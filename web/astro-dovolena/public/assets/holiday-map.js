/* Viewport-only OSM tiles. No dependencies, telemetry, prefetch or storage. */
(function () {
    'use strict';
    const SIZE = 256;
    function project(lat, lon, zoom) {
        const sin = Math.sin(Math.max(-85.0511, Math.min(85.0511, lat)) * Math.PI / 180);
        const world = SIZE * Math.pow(2, zoom);
        return [(lon + 180) / 360 * world, (.5 - Math.log((1 + sin) / (1 - sin)) / (4 * Math.PI)) * world];
    }
    function fit(points, width, height) {
        const xy = points.map(p => project(p.lat, p.lon, 0));
        const xs = xy.map(p => p[0]), ys = xy.map(p => p[1]);
        const bounds = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
        const scale = Math.min(Math.max(1, width - 70) / Math.max(.001, bounds[1] - bounds[0]), Math.max(1, height - 70) / Math.max(.001, bounds[3] - bounds[2]));
        const zoom = Math.max(3, Math.min(14, Math.floor(Math.log2(scale))));
        return { zoom, center: [(bounds[0] + bounds[1]) / 2 * 2 ** zoom, (bounds[2] + bounds[3]) / 2 * 2 ** zoom] };
    }
    function formatPoint(p) {
        const m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/.exec(String(p && p.time || ''));
        const stamp = m ? `${m[3]}. ${m[2]}. ${m[1]} ${m[4]}:${m[5]} UTC` : String(p && p.time || '');
        const lat = Number(p && p.lat), lon = Number(p && p.lon);
        if (!Number.isFinite(lat) || !Number.isFinite(lon)) return stamp;
        return `${stamp} · ${Math.abs(lat).toFixed(4)}° ${lat >= 0 ? 'N' : 'S'}, ${Math.abs(lon).toFixed(4)}° ${lon >= 0 ? 'E' : 'W'}`;
    }
    if (typeof module !== 'undefined' && module.exports) { module.exports = { project, fit, formatPoint }; return; }
    function init(root) {
        let points;
        try { points = JSON.parse(root.dataset.points); } catch (_) { return; }
        if (!Array.isArray(points) || !points.length || points.length > 50000 || points.some(p => !Number.isFinite(p.lat) || !Number.isFinite(p.lon) || Math.abs(p.lat) > 85 || Math.abs(p.lon) > 180 || !Number.isFinite(Date.parse(p.time)))) { return; }
        const canvas = root.querySelector('.sail-map-canvas'), tiles = root.querySelector('.sail-map-tiles');
        const svg = root.querySelector('svg'), status = root.querySelector('.sail-map-status'), select = root.querySelector('select');
        const days = [...new Set(points.map(p => p.time.slice(0, 10)))].sort();
        days.forEach(day => { const option = document.createElement('option'); option.value = day; option.textContent = day.split('-').reverse().join('. '); select.append(option); });
        const colors = ['#b62336', '#125fa0', '#6e398f', '#b05a00', '#007665'];
        let active = false, state, selected = points, frame = 0, drag = null;
        const tileNodes = new Map();
        function dimensions() { return [canvas.clientWidth, canvas.clientHeight]; }
        function message() {
            const failed = [...tileNodes.values()].some(tile => tile.querySelector('img').dataset.failed === 'true');
            const seamarksFailed = [...tileNodes.values()].some(tile => tile.querySelector('.sail-map-seamark').dataset.failed === 'true');
            const dayLabel = select.value ? select.value.split('-').reverse().join('. ') : 'celá plavba';
            status.textContent = failed ? 'Část mapového podkladu se nepodařilo načíst. Zkuste stránku obnovit později.' : `${seamarksFailed ? 'Námořní značky se nepodařilo načíst. ' : ''}${selected.length} polohových bodů · ${dayLabel} · posun tažením nebo šipkami, přiblížení tlačítky + / −. Klepnutím na bod zobrazíte čas a souřadnice.`;
        }
        function draw() {
            frame = 0;
            if (!active) return;
            const [width, height] = dimensions();
            if (!width || !height) return;
            if (!state) state = fit(selected, width, height);
            const world = SIZE * 2 ** state.zoom;
            state.center[0] = Math.max(0, Math.min(world, state.center[0]));
            state.center[1] = Math.max(0, Math.min(world, state.center[1]));
            const left = state.center[0] - width / 2, top = state.center[1] - height / 2;
            const wanted = new Set();
            for (let x = Math.floor(left / SIZE); x <= Math.floor((left + width - 1) / SIZE); x++) {
                for (let y = Math.floor(top / SIZE); y <= Math.floor((top + height - 1) / SIZE); y++) {
                    if (x < 0 || y < 0 || x >= 2 ** state.zoom || y >= 2 ** state.zoom) continue;
                    const key = `${state.zoom}/${x}/${y}`; wanted.add(key);
                    let tile = tileNodes.get(key);
                    if (!tile) {
                        tile = document.createElement('div'); tile.className = 'sail-map-tile';
                        ['https://tile.openstreetmap.org/', 'https://tiles.openseamap.org/seamark/'].forEach((url, index) => {
                            const img = document.createElement('img'); img.alt = ''; img.draggable = false;
                            if (index) img.className = 'sail-map-seamark';
                            img.referrerPolicy = 'strict-origin-when-cross-origin';
                            img.onload = () => { img.dataset.failed = 'false'; message(); };
                            img.onerror = () => { img.dataset.failed = 'true'; message(); };
                            img.src = `${url}${key}.png`; tile.append(img);
                        });
                        tileNodes.set(key, tile); tiles.append(tile);
                    }
                    tile.style.transform = `translate(${x * SIZE - left}px,${y * SIZE - top}px)`;
                }
            }
            tileNodes.forEach((img, key) => { if (!wanted.has(key)) { img.remove(); tileNodes.delete(key); } });
            svg.setAttribute('viewBox', `0 0 ${width} ${height}`); svg.replaceChildren();
            if (selected.length > 1) {
                const poly = document.createElementNS('http://www.w3.org/2000/svg', 'polyline');
                const coords = selected.map(p => {
                    const xy = project(p.lat, p.lon, state.zoom);
                    return `${(xy[0] - left).toFixed(1)},${(xy[1] - top).toFixed(1)}`;
                }).join(' ');
                poly.setAttribute('points', coords);
                poly.setAttribute('fill', 'none');
                poly.setAttribute('stroke', '#173e55');
                poly.setAttribute('stroke-width', '2');
                poly.setAttribute('stroke-dasharray', '5 4');
                poly.setAttribute('stroke-opacity', '0.65');
                poly.setAttribute('stroke-linejoin', 'round');
                poly.setAttribute('stroke-linecap', 'round');
                svg.append(poly);
            }
            selected.forEach((p, idx) => {
                const xy = project(p.lat, p.lon, state.zoom), x = xy[0] - left, y = xy[1] - top;
                if (x < -8 || y < -8 || x > width + 8 || y > height + 8) return;
                const dot = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
                const isEndpoint = idx === 0 || idx === selected.length - 1;
                dot.setAttribute('cx', x); dot.setAttribute('cy', y); dot.setAttribute('r', isEndpoint ? '5.5' : '4');
                dot.setAttribute('fill', colors[days.indexOf(p.time.slice(0, 10)) % colors.length]);
                dot.setAttribute('stroke', '#fff'); dot.setAttribute('stroke-width', isEndpoint ? '1.8' : '1.2');
                const title = document.createElementNS('http://www.w3.org/2000/svg', 'title');
                const label = formatPoint(p) + (idx === 0 ? ' (vyplutí)' : idx === selected.length - 1 ? ' (zakotvení)' : '');
                title.textContent = label; dot.append(title);
                dot.addEventListener('click', () => { status.textContent = label; }); svg.append(dot);
            });
            message();
        }
        function schedule() { if (!frame) frame = requestAnimationFrame(draw); }
        function zoom(delta) {
            if (!state) return;
            const next = Math.max(3, Math.min(16, state.zoom + delta));
            state.center = state.center.map(v => v * 2 ** (next - state.zoom)); state.zoom = next; schedule();
        }
        root.querySelectorAll('[data-map-action]').forEach(button => button.addEventListener('click', () => {
            if (button.dataset.mapAction === 'fit') { select.value = ''; selected = points; state = null; schedule(); }
            else zoom(button.dataset.mapAction === 'in' ? 1 : -1);
        }));
        select.addEventListener('change', () => { selected = select.value ? points.filter(p => p.time.startsWith(select.value)) : points; state = null; schedule(); });
        canvas.addEventListener('keydown', event => {
            const moves = { ArrowLeft: [-60, 0], ArrowRight: [60, 0], ArrowUp: [0, -60], ArrowDown: [0, 60] };
            if (moves[event.key] && state) { event.preventDefault(); state.center = state.center.map((v, i) => v + moves[event.key][i]); schedule(); }
            if (event.key === '+' || event.key === '=') { event.preventDefault(); zoom(1); }
            if (event.key === '-') { event.preventDefault(); zoom(-1); }
        });
        canvas.addEventListener('pointerdown', event => {
            if (!state || event.target.closest('a, circle') || event.button !== 0) return;
            drag = { id: event.pointerId, x: event.clientX, y: event.clientY, center: [...state.center] };
            canvas.setPointerCapture(event.pointerId);
        });
        canvas.addEventListener('pointermove', event => {
            if (!drag || drag.id !== event.pointerId) return;
            state.center = [drag.center[0] - (event.clientX - drag.x), drag.center[1] - (event.clientY - drag.y)]; schedule();
        });
        ['pointerup', 'pointercancel', 'lostpointercapture'].forEach(type => canvas.addEventListener(type, () => { drag = null; }));
        new ResizeObserver(() => { state = null; schedule(); }).observe(canvas);
        const observer = new IntersectionObserver(entries => {
            active = entries[0].isIntersecting;
            if (active) schedule();
        });
        observer.observe(canvas);
    }
    document.querySelectorAll('.sail-map').forEach(init);
}());
