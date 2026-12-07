import { CLOCK_HOURS, WEEKDAYS } from './config.js';

export function createStationPanel({ map, meta, stationProfiles, getCurrentSelection }) {
  const stationPanel = document.getElementById('velib-station');
  const stationClose = document.getElementById('velib-station-close');
  const stationFields = stationPanel.querySelectorAll('[data-station-field]');
  const stationTime = document.getElementById('velib-station-time');
  const stationCanvas = document.getElementById('velib-station-hourly');
  const stationEmpty = document.getElementById('velib-station-empty');
  const statePeriod = document.getElementById('velib-station-state-period');
  const stateEmpty = document.getElementById('velib-state-empty');
  const stateKeyEl = document.getElementById('velib-state-key');
  const stationHeatmap = document.getElementById('velib-station-heatmap');
  const stationCell = document.getElementById('velib-station-cell');

  const {
    palette,
    no_reading_color: noReadingColor,
    unknown_occupancy: unknownOccupancy,
    station_states: stationStates,
  } = meta;

  let selectedStation = null;

  // Populate station state legend
  stateKeyEl.replaceChildren(
    ...stationStates.map(([name, detail, color]) => {
      const span = document.createElement('span');
      span.className = 'velib-swatch';
      span.style.setProperty('--state-color', color);
      span.textContent = detail ? `${name} (${detail})` : name;
      return span;
    }),
  );

  const stationChart = new Chart(stationCanvas, {
    type: 'line',
    data: {
      labels: CLOCK_HOURS,
      datasets: [
        { label: 'Weekdays', borderColor: '#254887' },
        { label: 'Weekends', borderColor: '#b83523' },
      ].map(dataset => ({
        ...dataset,
        data: [],
        backgroundColor: dataset.borderColor,
        borderWidth: 2,
        pointRadius: 2,
      })),
    },
    options: {
      maintainAspectRatio: false,
      animation: false,
      interaction: { mode: 'index', intersect: false },
      scales: {
        x: { ticks: { maxRotation: 0, maxTicksLimit: 6 } },
        y: { min: 0, max: 100, ticks: { stepSize: 25, callback: value => `${value}%` } },
      },
      plugins: {
        legend: { position: 'bottom', onClick: () => {}, labels: { boxWidth: 12 } },
        tooltip: {
          callbacks: {
            label: ({ dataset, parsed }) => `${dataset.label} · ${parsed.y.toFixed(1)}% occupied`,
          },
        },
      },
    },
  });

  const stateChart = new Chart(document.getElementById('velib-station-states'), {
    type: 'bar',
    data: {
      labels: CLOCK_HOURS,
      datasets: stationStates.map(([label, , backgroundColor]) => ({
        label,
        backgroundColor,
        data: [],
      })),
    },
    options: {
      maintainAspectRatio: false,
      animation: false,
      interaction: { mode: 'index', intersect: false },
      scales: {
        x: { stacked: true, ticks: { maxRotation: 0, maxTicksLimit: 6 } },
        y: { stacked: true, min: 0, max: 100, ticks: { stepSize: 25, callback: value => `${value}%` } },
      },
      plugins: {
        legend: { display: false },
        tooltip: {
          itemSort: (a, b) => a.datasetIndex - b.datasetIndex,
          filter: item => item.parsed.y > 0,
          callbacks: { label: ({ dataset, parsed }) => `${dataset.label} · ${parsed.y.toFixed(1)}%` },
        },
      },
    },
  });

  function renderStationStates() {
    if (!selectedStation) return;
    const [weekdaysCounts, weekendsCounts] = stationProfiles[selectedStation.feature.id].states;
    const counts =
      statePeriod.value === 'weekdays'
        ? weekdaysCounts
        : weekdaysCounts.map((count, index) => count + weekendsCounts[index]);
    const size = stationStates.length;
    const totals = CLOCK_HOURS.map((_, hour) =>
      counts.slice(hour * size, (hour + 1) * size).reduce((a, b) => a + b, 0),
    );
    stateChart.data.datasets.forEach((dataset, state) => {
      dataset.data = totals.map((total, hour) => (total ? (100 * counts[hour * size + state]) / total : null));
    });
    stateEmpty.hidden = totals.some(total => total > 0);
    stateChart.update();
  }

  function renderStationHeatmap(values) {
    stationHeatmap.replaceChildren();
    const heading = stationHeatmap.createTHead().insertRow();
    heading.append(document.createElement('th'));
    CLOCK_HOURS.forEach((hour, index) => {
      const th = document.createElement('th');
      th.scope = 'col';
      th.setAttribute('aria-label', hour);
      if (index % 3 === 0) th.textContent = hour.slice(0, 2);
      heading.append(th);
    });

    const body = stationHeatmap.createTBody();
    WEEKDAYS.forEach((day, weekday) => {
      const row = body.insertRow();
      const th = document.createElement('th');
      th.scope = 'row';
      th.setAttribute('aria-label', day);
      th.textContent = day.slice(0, 3);
      row.append(th);

      CLOCK_HOURS.forEach((clock, hour) => {
        const value = values[weekday * CLOCK_HOURS.length + hour];
        const cell = row.insertCell();
        cell.style.backgroundColor = value === null ? noReadingColor : palette[Math.round(value)];
        cell.title = `${day} ${clock} · ${value === null ? 'No reading' : `${value.toFixed(1)}% occupied`}`;
        const detail = document.createElement('span');
        detail.className = 'velib-visually-hidden';
        detail.textContent = cell.title;
        cell.append(detail);
      });
    });
  }

  function updateStationTime(interval, readings) {
    if (!selectedStation) return;
    const percent = readings ? readings.charCodeAt(selectedStation.feature.properties.index) : unknownOccupancy;
    const status = percent === unknownOccupancy ? 'No reading' : `${percent}% occupied`;
    stationTime.textContent = interval ? `${status} · ${interval.captured ?? interval.label}` : 'Select a time';
  }

  function showStation(marker) {
    selectedStation = marker;
    const { id, properties } = marker.feature;
    const { hourly, heatmap } = stationProfiles[id];

    stationFields.forEach(field => {
      field.textContent = properties[field.dataset.stationField];
    });
    stationCell.textContent = 'Select a square to see its average.';
    renderStationHeatmap(heatmap);

    stationPanel.hidden = false;
    stationPanel.scrollTop = 0;
    document.body.classList.add('velib-station-open');
    map.invalidateSize();
    marker.closeTooltip();
    map.panInside(marker.getLatLng(), { padding: [24, 24], animate: false });

    stationChart.resize();
    stateChart.resize();
    stationChart.data.datasets.forEach((dataset, index) => {
      dataset.data = hourly[index];
    });
    stationEmpty.hidden = hourly.some(values => values.some(Number.isFinite));

    const summary = stationChart.data.datasets.map(({ label, data }) => {
      const values = data.flatMap((value, hour) =>
        value === null ? [] : [`${CLOCK_HOURS[hour]} ${value.toFixed(1)}%`],
      );
      return `${label} · ${values.join(', ') || 'No readings'}`;
    });
    stationCanvas.setAttribute('aria-label', summary.join('. '));
    stationChart.update();
    renderStationStates();

    const { interval, readings } = getCurrentSelection();
    updateStationTime(interval, readings);
    stationClose.focus({ preventScroll: true });
  }

  function closeStation() {
    stationPanel.hidden = true;
    selectedStation = null;
    document.body.classList.remove('velib-station-open');
    map.invalidateSize();
    map.getContainer().focus({ preventScroll: true });
  }

  statePeriod.addEventListener('change', renderStationStates);
  stationClose.addEventListener('click', closeStation);
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !stationPanel.hidden) closeStation();
  });
  stationHeatmap.addEventListener('click', event => {
    const cell = event.target.closest('td');
    if (cell) stationCell.textContent = cell.title;
  });

  return { showStation, closeStation, updateStationTime };
}
