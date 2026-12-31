# Fieldwork website

Source for [fieldwork.mynetgear.com](https://fieldwork.mynetgear.com/), currently hosting the Grenville Windows playtest.

The separate `/rickfiles/` page hosts a private storyboard with its own password and sessions. It is not linked from the Grenville homepage. Storyboard content stays in its separate checkout on the Pi; this repository contains the login and deployment code only.

Signed-in RickFiles viewers can use `/rickfiles/update` to pull and publish the latest storyboard manually. The updater preserves local edits and keeps the previous published version if deployment fails.

## Files

- `invite.html`, `invite.css`, and `invite.js`: the public sign-in page.
- `index.html` and `page.js`: the protected download page and screenshot gallery.
- `style.css`, SVG files, and WebP images: shared styling and assets.
- `server/`: the Python login service, systemd unit, and Caddy configuration template.
- `rickfiles-invite.html`: the separate RickFiles sign-in page.
- `rickfiles-update.html` and `rickfiles-update-poll.js`: the authenticated manual update control and status polling.

The static pages need no build step. The deployed site uses Caddy and the Python login service to protect the download page and game archive.

See [the deployment notes](server/README.md) for the Pi's file locations, dependencies, and update instructions. Game ZIP files, credentials, and the live Caddy configuration are maintained separately from this repository.

Authentication checks: `python3 -B tests/test_auth.py` (requires `argon2-cffi` and `waitress`, or the corresponding Debian packages).
Update and rollback checks: `python3 -B tests/test_update.py` (uses temporary local Git repositories).
Static publishing checks: `python3 -B tests/test_publisher.py`.
Status polling checks: `node tests/test_update_poll.js`.
