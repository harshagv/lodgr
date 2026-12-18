// Static build for GitHub Pages at https://lodgr.harshagv.me.
import { defineConfig } from "astro/config";

export default defineConfig({
  site: "https://lodgr.harshagv.me",
  output: "static",
  trailingSlash: "ignore",
  // External files only, so the page's CSP can be script-src 'self'; style-src 'self'.
  build: { inlineStylesheets: "never", assets: "assets" },
  // cssTarget: without browser targets the CSS minifier folds animation-timeline into the
  // animation shorthand, which browsers reject, and every scroll-driven animation is dropped.
  vite: { build: { assetsInlineLimit: 0, cssTarget: ["chrome111", "edge111", "firefox114", "safari16.4"] } },
  // Keep authored whitespace: the India/Australia spans sit inside running sentences.
  compressHTML: false,
  devToolbar: { enabled: false },
  telemetry: false,
});
