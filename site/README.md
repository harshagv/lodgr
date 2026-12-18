# site/ — marketing site (M5)

Single-page static site for <https://lodgr.harshagv.me>, built with [Astro](https://astro.build)
(pinned in `package.json`, no other npm dependencies, no client framework). Spec: `CLAUDE.md` →
Marketing site.

`package.json` `overrides` pins Astro's transitive `css-what` to 8.1.0 (Dependabot alerts 1-3:
7.0.0 is affected and `svgo` 4.1.0 still asks for `^7.0.0`; the 8.x API is the same and the built
site was byte-identical). Drop the override once `svgo` accepts `css-what` 8.1.0 or later.

```bash
make site       # acceptance run -> scripts/build_site_data.py -> npm ci && npm run build -> site/dist
make site-dev   # Astro dev server (after make site-data)
```

## Where the content comes from

| Section | Source |
|---|---|
| Status | `results/acceptance.xml` from the acceptance run, mapped to capabilities in `scripts/build_site_data.py`; open issues' `failing_tests` name the gaps |
| Trust hosts, connectors | `Settings.outbound_hosts()` in production and `app.connectors.CONNECTORS` |
| Agents | `AgentInfo` of each agent in `app.agents.AGENTS` |
| Compliance calendar | `watchdog.build_calendar` over `packs/` for the synthetic golden calendar clients, month of the build |
| Screens | synthetic golden datasets in `tests/golden/`; audit hashes from `app.audit.compute_hash` |

`src/data/generated/` is git-ignored and rebuilt on every deploy, so nothing in it can be edited by
hand. `unit/test_site_data.py` checks the generator, and fails if a connector or model host is typed
into the site source instead of coming from the data.

Hero dashboard rows, the notice reply draft (Notice Desk is not built) and the FAQ are written by
hand and labelled as illustrations where they show product screens.

## Rules

- Strict CSP in a meta tag: same-origin scripts and styles only, no inline script or style, no
  third-party requests (no fonts, analytics or CDNs).
- Dark theme, one warm accent, monospace figures, ₹ with Indian grouping and A$ per the country
  toggle (India by default and without JavaScript).
- Text plus colour for every status, never colour alone (WCAG 2.2 AA).
- Motion is decoration only: every section reads the same without it. Load and hover effects are
  CSS; scroll-linked ones use CSS scroll-driven animations behind `@supports`; one-shot reveals,
  the trust-map packets and the status count-up are in `public/motion.js`. Nothing moves under
  `prefers-reduced-motion: reduce`, hidden "before" states apply only under `html.motion` (set by
  that script), and nothing loops for more than five seconds. `astro.config.mjs` gives the CSS
  minifier browser targets (`cssTarget`): without them it folds `animation-timeline` into the
  `animation` shorthand, which browsers reject.

Publishing: `docs/PUBLISHING-SITE.md`.
