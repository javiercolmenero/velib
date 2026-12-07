export const INTERVALS_PER_HOUR = 4;

export const WEEKDAYS = [
  'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday',
];

export const CLOCK_HOURS = Array.from(
  { length: 24 },
  (_, hour) => `${String(hour).padStart(2, '0')}:00`,
);

export const WEATHER_METRICS = {
  temperature_2m: { label: 'Temperature', unit: '°C', color: '#b25021' },
  rain: { label: 'Rain in preceding hour', unit: 'mm', color: '#1769a3' },
  wind_speed_10m: { label: 'Wind speed', unit: 'km/h', color: '#287967' },
};

export const PLAN_IGN_URL =
  'https://data.geopf.fr/wmts?SERVICE=WMTS&VERSION=1.0.0&REQUEST=GetTile' +
  '&STYLE=normal&TILEMATRIXSET=PM_0_19&FORMAT=image/png' +
  '&LAYER=GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}';

export function formatWeatherValue(value, unit) {
  return Number.isFinite(value) ? `${value.toFixed(1)} ${unit}` : '—';
}

export async function fetchJson(path) {
  const response = await fetch(path);
  if (!response.ok) {
    throw new Error(`Failed to load ${path} (HTTP ${response.status})`);
  }
  return response.json();
}
