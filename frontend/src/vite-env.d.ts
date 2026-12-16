/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_URL?: string
  /** Optional Leaflet tile URL templates (defaults: CARTO basemaps) */
  readonly VITE_MAP_TILES_LIGHT?: string
  readonly VITE_MAP_TILES_DARK?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
