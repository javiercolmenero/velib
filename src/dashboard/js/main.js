import { fetchJson } from './config.js';
import { createMap } from './map.js';
import { createCharts } from './charts.js';
import { createStationPanel } from './station_panel.js';
import { createPlayback } from './playback.js';

function applyMetaToDom(meta) {
  document.documentElement.style.setProperty('--velib-gradient-stops', meta.gradient_stops);
  document.getElementById('velib-swatch-empty').style.setProperty('--state-color', meta.palette[0]);
  document.getElementById('velib-swatch-full').style.setProperty('--state-color', meta.palette[100]);
  document.getElementById('velib-swatch-none').style.setProperty('--state-color', meta.no_reading_color);
  document.getElementById('velib-swatch-heatmap-none').style.setProperty('--state-color', meta.no_reading_color);
  document.querySelectorAll('[data-profile-dates]').forEach(el => {
    el.textContent = meta.profile_dates;
  });
}

async function initDashboard() {
  const selectionEl = document.getElementById('velib-selection');

  if (window.location.protocol === 'file:') {
    selectionEl.textContent = 'Run via a local server: python3 src/serve.py';
    return;
  }

  if (typeof L === 'undefined' || typeof Chart === 'undefined') {
    selectionEl.textContent = 'Map or chart libraries could not load (internet connection required).';
    return;
  }

  try {
    const [meta, stationsGeoJson, arrondissementsGeoJson, activityLayers, stationProfiles, weatherByDay] =
      await Promise.all([
        fetchJson('dashboard/data/meta.json'),
        fetchJson('dashboard/data/stations.json'),
        fetchJson('dashboard/data/arrondissements.json'),
        fetchJson('dashboard/data/activity_pois.json'),
        fetchJson('dashboard/data/profiles.json'),
        fetchJson('dashboard/data/weather.json'),
      ]);

    applyMetaToDom(meta);

    const timeControl = document.getElementById('velib-time');
    const weatherMetric = document.getElementById('velib-weather-metric');

    let stationPanel = null;
    let playback = null;

    const mapController = createMap({
      containerId: 'velib-map',
      meta,
      stationsGeoJson,
      arrondissementsGeoJson,
      activityLayers,
      onStationClick: marker => stationPanel?.showStation(marker),
    });

    const charts = createCharts({ meta, timeControl, weatherMetric });

    stationPanel = createStationPanel({
      map: mapController.map,
      meta,
      stationProfiles,
      getCurrentSelection: () => playback.getCurrentSelection(),
    });

    playback = createPlayback({
      meta,
      weatherByDay,
      mapController,
      charts,
      stationPanel,
    });

    window.addEventListener('velib:sectionchange', event => {
      if (event.detail?.section === 'dashboard') {
        mapController.map.invalidateSize();
      }
    });

    await playback.init();
  } catch (error) {
    console.error(error);
    selectionEl.textContent =
      'Could not load dashboard data. Run `python3 src/dashboard/export_data.py` first.';
  }
}

initDashboard();
