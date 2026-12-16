import { defineConfig } from 'vite'
import tailwindcss from '@tailwindcss/vite'
import { buildLocal } from './build-local.mjs'

export default defineConfig({
  base: '/app/',
  plugins: [tailwindcss(), { name: 'personal-web', apply: 'build', writeBundle: buildLocal }],
})
