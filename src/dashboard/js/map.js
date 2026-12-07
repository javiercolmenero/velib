import { PLAN_IGN_URL } from './config.js';

function arrondissementTooltipHtml(props) {
  return (
    '<table class="velib-arrondissement-tooltip">' +
    `<tr><th>Arrondissement</th><td>${props.l_ar}</td></tr>` +
    `<tr><th>Name</th><td>${props.l_aroff}</td></tr>` +
    `<tr><th>Mapped stations</th><td>${props.stations}</td></tr>` +
    '</table>'
  );
}

export function createMap({ containerId, meta, stationsGeoJson, arrondissementsGeoJson, activityLayers, onStationClick }) {
  const map = L.map(containerId, {
    preferCanvas: true,
    zoomSnap: 0.5,
  });

  L.control.scale().addTo(map);

  L.tileLayer(PLAN_IGN_URL, {
    attribution: '© <a href="https://cartes.gouv.fr/">IGN</a>',
    opacity: 0.85,
    minZoom: 0,
    maxZoom: 19,
  }).addTo(map);

  const overlays = {};

  const arrondissementLayer = L.geoJSON(arrondissementsGeoJson, {
    style: feature => ({
      color: feature.properties.color,
      weight: 2,
      fillOpacity: 0.10,
    }),
    onEachFeature: (feature, layer) => {
      layer.bindTooltip(arrondissementTooltipHtml(feature.properties), { sticky: true });
    },
  }).addTo(map);
  overlays['Paris arrondissements'] = arrondissementLayer;

  for (const spec of activityLayers) {
    const gradient = {};
    for (const [stop, color] of Object.entries(spec.gradient)) {
      gradient[Number(stop)] = color;
    }
    const heatLayer = L.heatLayer(spec.points, {
      gradient,
      radius: 18,
      blur: 15,
    });
    const swatch = `<span aria-hidden="true" style="color:${spec.color}">●</span>`;
    overlays[`${swatch} ${spec.name}`] = heatLayer;
  }

  const baseColor = meta.capacity_color;
  const stationLayer = L.geoJSON(stationsGeoJson, {
    pointToLayer: (feature, latlng) => L.circleMarker(latlng, {
      radius: feature.properties.radius,
      color: baseColor,
      fill: true,
      fillColor: baseColor,
      fillOpacity: 0.6,
      weight: 0.7,
    }),
    onEachFeature: (feature, marker) => {
      const label = document.createElement('span');
      label.textContent = feature.properties.name;
      marker.bindTooltip(label);
    },
  }).addTo(map);
  overlays['Station capacity'] = stationLayer;

  map.fitBounds(stationLayer.getBounds(), { padding: [18, 18] });
  L.control.layers(null, overlays, { collapsed: false }).addTo(map);

  stationLayer.on('click', event => onStationClick(event.layer));

  function updateStations(interval, readings) {
    const counts = new Uint16Array(256);
    const { palette, no_reading_color: noReadingColor, unknown_occupancy: unknownOccupancy } = meta;

    stationLayer.eachLayer(marker => {
      const { index } = marker.feature.properties;
      const percent = readings ? readings.charCodeAt(index) : unknownOccupancy;
      const outlined = percent === 0 || percent === 100;
      const hasReading = percent !== unknownOccupancy;
      const fillColor = interval ? (palette[percent] ?? noReadingColor) : baseColor;
      const weight = outlined ? 2 : 0.7;
      counts[percent] += 1;

      if (marker.options.fillColor !== fillColor || marker.options.weight !== weight) {
        marker.setStyle({
          color: outlined ? '#141414' : fillColor,
          weight,
          fillColor,
          fillOpacity: hasReading ? 0.9 : 0.6,
        });
      }
      if (outlined) marker.bringToFront();
    });

    return counts;
  }

  return { map, stationLayer, updateStations };
}
