# Grenville playtest on the Pi

Share [the homepage](https://fieldwork.mynetgear.com/) and give players the password separately. Anyone with the shared password can download the build.

Caddy terminates HTTPS and sends the sign-in form and sign-out requests to a Python service over `/run/grenville-auth/auth.sock`. The service checks the submitted password against an Argon2id hash supplied by systemd. It limits password submissions to five per minute per IP and sixty per minute overall.

After sign-in, the service sends a Secure, HttpOnly session cookie and redirects to `/download/`. Caddy checks the session before serving the page or ZIP, including the original share links. Sessions expire after 12 hours. Signing out removes the current session. Restarting the login service clears all sessions.

## Home network and internet access

The NETGEAR RAX20 reserves `192.168.1.35` for the Pi. Its manual **GrenvilleWeb** rule forwards TCP port 443 to the same port on that address. This lets home devices reach the Pi through the public hostname using NAT loopback. The old `grenville-forward.timer` on the Pi is disabled.

The rule persists when Caddy stops. A different service listening on the Pi’s LAN address on TCP 443 would also receive internet traffic. Remove the rule before reassigning that address or port.

To stop forwarding, open the router’s **Advanced → Advanced Setup → Port Forwarding / Port Triggering** page, select **GrenvilleWeb** and choose **Delete Service**. This also stops HTTPS certificate renewal through that port. Leave the separate **Fieldwork** game rule alone.

## Change the password

Run this from the workstation. Both prompts hide the password. Restarting the service loads the new hash and signs everyone out.

```sh
ssh -t charles@directory.local 'sudo python3 -I -B /usr/local/lib/grenville-auth/auth.py --set-password && sudo systemctl restart grenville-auth'
```

## Deployment files

- `auth.py` and `../invite.html` live in `/usr/local/lib/grenville-auth/`. The service uses Debian packages `python3-argon2` and `python3-waitress`.
- `grenville-auth.service` lives in `/etc/systemd/system/`. The root-only password hash lives at `/etc/grenville-auth/password.hash`.
- The static site lives in `/srv/grenville-download/site/`. The ZIP lives in its parent directory. Keep server code and configuration outside the site directory.
- `Caddyfile.template` represents `/etc/caddy/Caddyfile` with the old share path replaced by `__LEGACY__`. Preserve the actual path on the Pi when updating the routes.
- When changing builds, update the filename in the Caddyfile and `../index.html`, including the build label, sizes and SHA-256 checksum. Validate the Caddyfile before restarting Caddy.

## RickFiles storyboard

The unlisted page is at `https://fieldwork.mynetgear.com/rickfiles/`. Unauthenticated requests to the page and its assets go to `/rickfiles/login`. It has a separate password hash, service, session store, and `__Host-rickfiles` cookie. Grenville credentials and sessions do not authorize RickFiles, and vice versa. Both sessions expire after 12 hours. The homepage remains Grenville.

- The source checkout is `/home/charles/code/RickFiles-Storyboard` **on the Pi**.
- `auth.py`, `../rickfiles-invite.html`, `publish_rickfiles.py`, and `rickfiles.caddy.template` are installed in `/usr/local/lib/rickfiles-auth/`.
- `rickfiles-auth.service` is installed in `/etc/systemd/system/` and listens on `/run/rickfiles-auth/auth.sock`.
- The root-only password hash lives at `/etc/rickfiles-auth/password.hash`. Keep passwords and hashes out of this repository.
- Approved static files are copied to versioned `/srv/rickfiles-storyboard/releases/<release>/site/` directories. The Git checkout, README, dotfiles, and release manifest are not served.
- `/etc/caddy/rickfiles.caddy` is imported inside the existing HTTPS site. It checks RickFiles authorization before serving any storyboard file.
- The release generator creates CSP hashes for embedded script and style blocks. This preserves the self-contained viewer without enabling arbitrary inline JavaScript. Regenerate the configuration whenever the HTML changes.
- Literal inline style attributes are authorized by their exact hashes using `style-src-attr`. Inline event-handler attributes still require moving their code into a script block or file.

Change only the RickFiles password:

```sh
ssh -t charles@directory.local 'sudo python3 -I -B /usr/local/lib/rickfiles-auth/auth.py --site rickfiles --set-password && sudo systemctl restart rickfiles-auth'
```

To prepare a later release on the Pi, use a fresh release name:

```sh
sudo python3 -I -B /usr/local/lib/rickfiles-auth/publish_rickfiles.py \
  /home/charles/code/RickFiles-Storyboard \
  /srv/rickfiles-storyboard/releases/RELEASE_NAME
```

The generator copies only tracked files with static web/media extensions and creates `site/`, `rickfiles.caddy`, and `manifest.json` in the release. Review the manifest, set the release's group to `caddy` (directories `0750`, files `0640`), and back up the current `/etc/caddy/rickfiles.caddy` before installing the generated one. Validate the full Caddyfile before restarting Caddy; this installation has its admin API disabled. Keep the previous release and configuration until the new page, login, and direct asset requests have been checked.

The initial storyboard contains no scenes or media. Updating its data or adding media is a separate content edit; publishing this page does not create sample scenes.

## Manual update from Git

Open `https://fieldwork.mynetgear.com/rickfiles/update`, sign in with the RickFiles password, and select **Update from Git**. Any RickFiles session can request an update. A GET only displays the page; the update requires a same-origin POST and a per-session form token. Requests are limited to one per minute and one running job. The page polls for status, retries through the brief web-server restart, and refreshes after completion to show the published revision or an error.

The fixed job reads `origin/main` from `git@github.com:BurningBern/RickFiles-Storyboard.git`. Git runs as `charles` using the Pi's existing SSH credentials. The checkout must be on `main` and clean. Fetch followed by a fast-forward-only merge updates it without overwriting local edits, rebasing, or creating merge commits. Local-only or diverged commits stop the update. Git hooks are disabled for this job.

After a changed revision is pulled, the job prepares a separate static release, regenerates its CSP, and validates the complete Caddy configuration before publishing. It retains the previous release and restores its configuration if the new configuration cannot start or fails its login/access check. An unchanged revision requires no web-server restart. No scripts or build commands from the storyboard repository are executed.

All updater code and service files belong to **fieldwork-website**, not RickFiles-Storyboard:

- `/usr/local/lib/rickfiles-auth/update_rickfiles.py`: fixed root-owned job; accepts no request-supplied command, branch, URL, or path.
- `/usr/local/lib/rickfiles-auth/rickfiles-update.html` and `rickfiles-update-poll.js`: authenticated control page and status polling script.
- `rickfiles-update.path`: watches `/run/rickfiles-auth/update-request`, which only the login service can create.
- `rickfiles-update.service`: runs the job with writes restricted to the checkout and deployment directories.
- `/var/lib/rickfiles-deploy/`: root-owned status, lock, and last working configuration. The login service can read status but cannot change it or the deployment configuration.

The login service keeps its network and filesystem restrictions. It creates only the fixed request marker; it does not run Git or privileged commands. The existing password and hash remain outside Git. The Grenville homepage has no link to either RickFiles page.

Administrators can inspect failures with `sudo journalctl -u rickfiles-update.service`. The shared update page shows a short status, not raw command output or credentials. Restarting the login service signs RickFiles viewers out; ordinary content updates do not restart that service.

Tests: `python3 -B tests/test_auth.py`, `python3 -B tests/test_update.py`, `python3 -B tests/test_publisher.py`, and `node tests/test_update_poll.js` from the website checkout. Git tests use temporary local repositories and do not change the storyboard checkout.
