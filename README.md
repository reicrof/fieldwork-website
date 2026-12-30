# Fieldwork website

Source for [fieldwork.mynetgear.com](https://fieldwork.mynetgear.com/), currently hosting the Grenville Windows playtest.

## Files

- `invite.html`, `invite.css`, and `invite.js`: the public sign-in page.
- `index.html` and `page.js`: the protected download page and screenshot gallery.
- `style.css`, SVG files, and WebP images: shared styling and assets.
- `server/`: the Python login service, systemd unit, and Caddy configuration template.

The static pages need no build step. The deployed site uses Caddy and the Python login service to protect the download page and game archive.

See [the deployment notes](server/README.md) for the Pi's file locations, dependencies, and update instructions. Game ZIP files, credentials, and the live Caddy configuration are maintained separately from this repository.
