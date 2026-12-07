import { INTERVALS_PER_HOUR, WEATHER_METRICS, formatWeatherValue } from './config.js';

export function createCharts({ meta, timeControl, weatherMetric }) {
  const occupancyCanvas = document.getElementById('velib-occupancy');
  const weatherCanvas = document.getElementById('velib-weather');
  const weatherDayEl = document.getElementById('velib-weather-day');
  const weatherEmptyEl = document.getElementById('velib-weather-empty');
  const weatherSelectionEl = document.getElementById('velib-weather-selection');

  let currentIntervals = [];
  let currentHourlyWeather = [];

  const occupancyChart = new Chart(occupancyCanvas, {
    type: 'line',
    data: {
      labels: [],
      datasets: [{
        data: [],
        borderColor: meta.capacity_color,
        borderWidth: 2,
        pointBackgroundColor: meta.capacity_color,
        pointRadius: ({ dataIndex }) => (timeControl.value === String(dataIndex) ? 5 : 2),
      }],
    },
    options: {
      maintainAspectRatio: false,
      animation: false,
      interaction: { mode: 'index', intersect: false },
      scales: {
        x: {
          type: 'category',
          title: { display: true, text: 'Time (Paris)' },
          ticks: { maxRotation: 0, maxTicksLimit: 12 },
        },
        y: {
          min: meta.y_min,
          max: meta.y_max,
          title: { display: true, text: 'Occupancy (%)' },
          ticks: { maxTicksLimit: 5 },
        },
      },
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: {
            label: ({ dataIndex, parsed }) =>
              `${parsed.y.toFixed(1)}% occupied · ${currentIntervals[dataIndex]?.captured ?? ''}`,
          },
        },
      },
    },
  });

  const weatherChart = new Chart(weatherCanvas, {
    type: 'line',
    data: {
      labels: [],
      datasets: [{
        data: [],
        borderWidth: 2,
        pointRadius: ({ dataIndex }) =>
          timeControl.value !== '' &&
          Math.floor(Number(timeControl.value) / INTERVALS_PER_HOUR) === dataIndex
            ? 5
            : 2,
      }],
    },
    options: {
      maintainAspectRatio: false,
      animation: false,
      interaction: { mode: 'index', intersect: false },
      scales: {
        x: {
          type: 'category',
          title: { display: true, text: 'Time (Paris)' },
          ticks: { maxRotation: 0, maxTicksLimit: 6 },
        },
        y: {
          title: { display: true, text: '' },
          ticks: { maxTicksLimit: 5 },
        },
      },
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: {
            label: ({ parsed, dataset }) =>
              `${dataset.label} · ${formatWeatherValue(parsed.y, WEATHER_METRICS[weatherMetric.value].unit)}`,
          },
        },
      },
    },
  });

  function loadWeatherMetric() {
    const key = weatherMetric.value;
    const { label, unit, color } = WEATHER_METRICS[key];
    const values = currentHourlyWeather.map(hour => hour?.[key] ?? null);
    Object.assign(weatherChart.data.datasets[0], {
      label,
      data: values,
      borderColor: color,
      pointBackgroundColor: color,
      showLine: key !== 'rain',
    });
    weatherChart.options.scales.y.title.text = `${label} (${unit})`;
    weatherChart.options.scales.y.beginAtZero = key !== 'temperature_2m';
    weatherEmptyEl.hidden = values.some(Number.isFinite);
  }

  function setDayData(intervals, weatherForDay) {
    currentIntervals = intervals;
    const labels = intervals.map(({ label }) => label);
    occupancyChart.data.labels = labels;
    occupancyChart.data.datasets[0].data = intervals.map(({ occupancy }) => occupancy);

    const daily = weatherForDay?.daily ?? null;
    currentHourlyWeather = weatherForDay?.hourly ?? [];
    weatherChart.data.labels = labels.filter((_, index) => index % INTERVALS_PER_HOUR === 0);
    weatherDayEl.textContent =
      daily && Object.values(daily).some(Number.isFinite)
        ? `Daily · Min ${formatWeatherValue(daily.temperature_2m_min, '°C')} · ` +
          `Max ${formatWeatherValue(daily.temperature_2m_max, '°C')} · ` +
          `Precipitation ${formatWeatherValue(daily.precipitation_sum, 'mm')} · ` +
          `Max wind ${formatWeatherValue(daily.wind_speed_10m_max, 'km/h')}`
        : 'No daily weather summary for this date.';

    loadWeatherMetric();
  }

  function updateWeatherSelection(interval) {
    const hourIndex = Math.floor(Number(timeControl.value) / INTERVALS_PER_HOUR);
    const weather = currentHourlyWeather[hourIndex];
    const hour = currentIntervals[hourIndex * INTERVALS_PER_HOUR]?.label;

    if (!interval) {
      weatherSelectionEl.textContent = 'Choose a time to see hourly values.';
    } else if (!weather || !Object.values(weather).some(Number.isFinite)) {
      weatherSelectionEl.textContent = `No hourly weather for ${hour}.`;
    } else {
      weatherSelectionEl.textContent =
        `${hour} · ${formatWeatherValue(weather.temperature_2m, '°C')} · ` +
        `Rain in preceding hour ${formatWeatherValue(weather.rain, 'mm')} · ` +
        `Wind ${formatWeatherValue(weather.wind_speed_10m, 'km/h')}`;
    }
  }

  function update() {
    occupancyChart.update();
    weatherChart.update();
  }

  weatherMetric.addEventListener('change', () => {
    loadWeatherMetric();
    weatherChart.update();
  });

  return {
    occupancyCanvas,
    weatherCanvas,
    occupancyChart,
    weatherChart,
    setDayData,
    updateWeatherSelection,
    update,
  };
}
