# Publishing the site to lodgr.harshagv.me

`.github/workflows/pages.yml` builds `site/` on every push to `main` (and on demand) and deploys it
to GitHub Pages. One-time setup, done by the repository owner:

1. **Pages must be available for this repository.** GitHub Pages on a private repository needs a
   paid plan (GitHub Pro or above); otherwise make the repository public first.
2. **Source:** repository Settings → Pages → Build and deployment → Source: **GitHub Actions**.
3. **DNS:** at the DNS host for `harshagv.me`, add

   | Type | Name | Value |
   |---|---|---|
   | CNAME | `lodgr` | `harshagv.github.io.` |

4. **Custom domain:** Settings → Pages → Custom domain: `lodgr.harshagv.me`, Save. When the DNS
   check passes, tick **Enforce HTTPS** (the certificate can take up to an hour).
5. **Optional, recommended:** verify `harshagv.me` under your account's Settings → Pages →
   Verified domains, so no other account can claim a subdomain of it.
6. Run the workflow once: Actions → pages → Run workflow (or push to `main`).

`site/public/CNAME` holds `lodgr.harshagv.me`; it is copied into the build so the custom domain
survives every deploy.

Check after the first deploy:

```bash
dig +short lodgr.harshagv.me CNAME   # harshagv.github.io.
curl -sI https://lodgr.harshagv.me | head -1
```
