import { INTERVALS_PER_HOUR, fetchJson } from './config.js';

export function createPlayback({ meta, weatherByDay, mapController, charts, stationPanel }) {
  const dayControl = document.getElementById('velib-date');
  const timeControl = document.getElementById('velib-time');
  const playControl = document.getElementById('velib-play');
  const speedControl = document.getElementById('velib-speed');
  const selectionEl = document.getElementById('velib-selection');
  const weatherSelectionEl = document.getElementById('velib-weather-selection');

  const dates = meta.dates;
  const dayCache = new Map();

  let intervals = [];
  let firstRecorded = -1;
  let lastRecorded = -1;
  let playbackTimer = null;
  let isPlaying = false;
  let loadToken = 0;

  function fetchDay(day) {
    if (!dayCache.has(day)) {
      dayCache.set(day, fetchJson(`dashboard/data/days/${day}.json`));
    }
    return dayCache.get(day);
  }

  function prefetchNextDay() {
    const nextIndex = dayControl.selectedIndex + 1;
    if (nextIndex < dates.length) {
      fetchDay(dates[nextIndex]).catch(() => {});
    }
  }

  function getCurrentSelection() {
    const interval = intervals[timeControl.value] ?? null;
    const readings = interval?.states ? atob(interval.states) : null;
    return { interval, readings };
  }

  function applyTime() {
    const { interval, readings } = getCurrentSelection();
    const counts = mapController.updateStations(interval, readings);

    if (readings) {
      selectionEl.textContent =
        `${interval.captured} · ${counts[0]} with all docks free · ` +
        `${counts[100]} full · ${counts[meta.unknown_occupancy]} no reading`;
    } else {
      selectionEl.textContent = interval
        ? `No snapshot for ${interval.label}.`
        : 'Choose a time or press Play.';
    }

    charts.updateWeatherSelection(interval);
    stationPanel.updateStationTime(interval, readings);
    charts.update();
  }

  function selectTime(index) {
    timeControl.value = String(index);
    applyTime();
  }

  function stopPlayback() {
    clearTimeout(playbackTimer);
    playbackTimer = null;
    isPlaying = false;
    playControl.textContent = 'Play';
    selectionEl.setAttribute('aria-live', 'polite');
    weatherSelectionEl.setAttribute('aria-live', 'polite');
  }

  async function loadDay(day) {
    const token = ++loadToken;
    selectionEl.textContent = `Loading ${day}…`;
    const loaded = await fetchDay(day);
    if (token !== loadToken) return false;

    intervals = loaded;
    firstRecorded = intervals.findIndex(({ states }) => Boolean(states));
    lastRecorded = intervals.findLastIndex(({ states }) => Boolean(states));

    timeControl.replaceChildren(new Option('Capacity view', ''));
    intervals.forEach(({ label }, index) => timeControl.add(new Option(label, index)));

    charts.setDayData(intervals, weatherByDay[day]);
    prefetchNextDay();
    return true;
  }

  function scheduleNextTick() {
    clearTimeout(playbackTimer);
    if (!isPlaying) return;
    playbackTimer = setTimeout(async () => {
      if (!isPlaying) return;
      const next = Number(timeControl.value) + 1;
      if (next <= lastRecorded) {
        selectTime(next);
      } else if (dayControl.selectedIndex < dates.length - 1) {
        dayControl.selectedIndex += 1;
        const ok = await loadDay(dayControl.value);
        if (!ok || !isPlaying) return;
        selectTime(firstRecorded);
      }
      if (dayControl.selectedIndex === dates.length - 1 && Number(timeControl.value) >= lastRecorded) {
        stopPlayback();
      } else {
        scheduleNextTick();
      }
    }, 1000 / Number(speedControl.value));
  }

  function startPlayback() {
    isPlaying = true;
    playControl.textContent = 'Pause';
    selectionEl.setAttribute('aria-live', 'off');
    weatherSelectionEl.setAttribute('aria-live', 'off');
    scheduleNextTick();
  }

  dayControl.addEventListener('change', async () => {
    stopPlayback();
    if (await loadDay(dayControl.value)) {
      applyTime();
    }
  });

  timeControl.addEventListener('change', () => {
    stopPlayback();
    applyTime();
  });

  playControl.addEventListener('click', () => {
    if (isPlaying) {
      stopPlayback();
      return;
    }
    const current = Number(timeControl.value);
    const finalDate = dayControl.selectedIndex === dates.length - 1;
    if (timeControl.value === '' || current < firstRecorded || (finalDate && current >= lastRecorded)) {
      selectTime(firstRecorded);
    }
    if (!finalDate || firstRecorded < lastRecorded) {
      startPlayback();
    }
  });

  speedControl.addEventListener('change', () => {
    if (isPlaying) scheduleNextTick();
  });

  function selectChartTime(event, plot, intervalsPerPoint) {
    const { x, y } = Chart.helpers.getRelativePosition(event, plot);
    const { left, right, top } = plot.chartArea;
    if (x < left || x > right || y < top) return;
    const index = plot.scales.x.getValueForPixel(x);
    stopPlayback();
    selectTime(index * intervalsPerPoint);
  }

  charts.occupancyCanvas.addEventListener('click', event => selectChartTime(event, charts.occupancyChart, 1));
  charts.weatherCanvas.addEventListener('click', event =>
    selectChartTime(event, charts.weatherChart, INTERVALS_PER_HOUR),
  );

  async function init() {
    dates.forEach(day => dayControl.add(new Option(day, day)));
    dayControl.value = meta.default_day;
    if (await loadDay(dayControl.value)) {
      applyTime();
    }
  }

  return { init, getCurrentSelection };
}
