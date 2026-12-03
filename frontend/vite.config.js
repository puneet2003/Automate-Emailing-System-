import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
// 5174 must match FRONTEND_URL in .env (used for backend CORS and the OAuth redirect back).
// strictPort: fail loudly instead of silently moving to another port that CORS would block.
export default defineConfig({ plugins: [react()], server: { port: 5174, strictPort: true } });
