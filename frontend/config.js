// Environment-separated configuration for the NIGHT WATCH static console.
//
// IMPORTANT:
// - Never put secrets or API keys in this file.
// - Never hardcode localhost as the production API URL.
// - Set productionApiBaseUrl to your deployed Railway HTTPS URL before hosting
//   the frontend publicly (e.g., "https://night-watch-production.up.railway.app").

window.NIGHT_WATCH_CONFIG = Object.freeze({
  productionApiBaseUrl: "https://night-watch-bytecity-production.up.railway.app",
  developmentApiBaseUrl: "http://127.0.0.1:8000",
  requestTimeoutMs: 10000,
});

