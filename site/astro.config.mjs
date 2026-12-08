// Static build for GitHub Pages at https://lodgr.harshagv.me.
import { defineConfig } from "astro/config";

export default defineConfig({
  site: "https://lodgr.harshagv.me",
  output: "static",
  trailingSlash: "ignore",
  // External files only, so the page's CSP can be script-src 'self'; style-src 'self'.
  build: { inlineStylesheets: "never", assets: "assets" },
  vite: { build: { assetsInlineLimit: 0 } },
  // Keep authored whitespace: the India/Australia spans sit inside running sentences.
  compressHTML: false,
  devToolbar: { enabled: false },
  telemetry: false,
});
