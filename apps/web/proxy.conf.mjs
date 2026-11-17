// Development only: `ng serve` forwards /api to the FastAPI gateway (EAI_API_URL, default :8000), so no CORS
// setup is needed. Server-Sent Events pass through unbuffered.
export default {
  '/api': {
    target: process.env.EAI_API_URL ?? 'http://127.0.0.1:8000',
    secure: false,
    changeOrigin: true,
  },
};
