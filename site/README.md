# site/ — marketing site (M5)

Single-page static site for <https://lodgr.harshagv.me>, built with [Astro](https://astro.build)
(pinned in `package.json`, no other npm dependencies, no client framework). Spec: `CLAUDE.md` →
Marketing site.

`package.json` `overrides` pins Astro's transitive `css-what` to 8.1.0 (Dependabot alerts 1-3:
7.0.0 is affected and `svgo` 4.1.0 still asks for `^7.0.0`; the 8.x API is the same and the built
site was byte-identical). Drop the override once `svgo` accepts `css-what` 8.1.0 or later.

It pins `domutils` to 4.1.2 too (Dependabot alert 4: versions up to 4.0.2 are affected; `css-select` 6.0.0,
under `svgo`, still asks for `^3.2.2`). The built site was byte-identical. 4.x has no `isTag`, which `css-select`
6 needs only without an adapter of its own; `svgo` brings one, so `domutils` is loaded and not called. Drop the
override once `svgo` accepts `css-select` 7 or later.

```bash
make site       # acceptance run -> scripts/build_site_data.py -> npm ci && npm run build -> site/dist
make site-dev   # Astro dev server (after make site-data)
```

## Where the content comes from

| Section | Source |
|---|---|
| Status | `results/acceptance.xml` from the acceptance run, mapped to capabilities in `scripts/build_site_data.py`; open issues' `failing_tests` name the gaps. Put a new test file into its rows there: until then it counts under "Other acceptance checks", and its row can say "Ready" while it fails |
| Trust hosts, connectors | `Settings.outbound_hosts()` in production and `app.connectors.CONNECTORS` |
| Agents | `AgentInfo` of each agent in `app.agents.AGENTS`; for one that is built, what it does today (`AGENT_TODAY` in `scripts/build_site_data.py`); the badge and "Not yet" from its rows under Status |
| Compliance calendar | `watchdog.build_calendar` over `packs/` for the synthetic golden calendar clients, month of the build |
| Screens | synthetic golden datasets in `tests/golden/`, with words for red flags and mismatches from `CODE_WORDS` in `scripts/build_site_data.py`; audit hashes from `app.audit.compute_hash` |
| Health Check request in "Run it" | the numbers in `sim/data/`, which are all that the simulator of demo mode knows |

`src/data/generated/` is git-ignored and rebuilt on every deploy, so nothing in it can be edited by
hand. `unit/test_site_data.py` checks the generator, and fails if a connector or model host is typed
into the site source instead of coming from the data, or if a red flag or a category of mismatch has
no words. A code without words stops the build too (`CODE_WORDS`, and `wordsFor` in
`src/util/format.ts`), so the page never shows a code or "undefined".

Hero dashboard rows, the notice reply draft (Notice Desk is not built) and the FAQ are written by
hand and labelled as illustrations where they show product screens. What the page says by hand of
production mode, language models and unverified connectors, and the rows, labels, limits and file
formats on the agents' cards, fails a test once the code says otherwise.

## Rules

- Strict CSP in a meta tag: same-origin scripts and styles only, no inline script or style, no
  third-party requests (no fonts, analytics or CDNs).
- Dark theme, one warm accent, monospace figures, ₹ with Indian grouping and A$ per the country
  toggle (India by default and without JavaScript).
- Text plus colour for every status, never colour alone (WCAG 2.2 AA).
- Motion is decoration only: every section reads the same without it. `public/motion.js` sets a
  0..1 scroll progress (`--p`) on `[data-scroll]` sections (statements, the sideways
  "How it works", reveals) and triggers one-shot effects (`[data-animate]`); the CSS reads
  `var(--p, 1)`, so without the script every section shows its finished state. Pinned storytelling
  applies only on screens at least 901 x 600 (`html.pin`). Nothing moves under
  `prefers-reduced-motion: reduce` (the script does not start), nothing loops for more than five
  seconds, dimmed statement words keep 3:1 contrast (large text), and the h1 is never hidden.
  `astro.config.mjs` gives the CSS minifier browser targets (`cssTarget`): without them it folds
  `animation-timeline` into the `animation` shorthand, which browsers reject.

Publishing: `docs/PUBLISHING-SITE.md`.
