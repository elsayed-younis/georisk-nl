const map = new maplibregl.Map({
    container: 'map',
    style: 'https://basemaps.cartocdn.com/gl/positron-gl-style/style.json',
    center: [5.1214, 52.0907], zoom: 9
});
map.on('load', async () => {
    try {
        const res = await fetch('data/sample_cells.json');
        map.addSource('cells', {type: 'geojson', data: await res.json()});
        map.addLayer({id: 'cells-fill', type: 'fill', source: 'cells', paint: {'fill-color': '#1a9850', 'fill-opacity': 0.6}});
    } catch(e) { console.log('Run extract_sample.py first'); }
});
