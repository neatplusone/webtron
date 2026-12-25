# Webtron — Proxmox LXC deployment (Ansible)

Configures Webtron inside a Debian-based LXC: Python venv + Playwright Chromium, the
app under `systemd` (single uvicorn worker, bound to loopback), behind an **nginx**
reverse proxy, with **daily SQLite backups** and a safe one-time **data migration**.

Two flows:
- **Manual host (current setup):** you already created the container — Ansible just
  configures it over SSH. Run `playbooks/deploy.yml`. ← this is what you want.
- **Provision too (optional):** let Ansible create the LXC via the Proxmox API first,
  then configure it. Run `site.yml`. Requires the `[proxmox]`/API config below.

```
ansible-deployment/
├── ansible.cfg            inventory + ssh + vault-password-file
├── requirements.yml       ansible.posix + community.general + community.proxmox
├── inventory/hosts.yml    webtron host (192.0.2.20) + optional [proxmox]
├── inventory/group_vars/
│   └── all/
│       ├── main.yml       non-secret config — EDIT THIS
│       └── vault.yml      encrypted secrets — YOU CREATE THIS
├── secrets.example.yml    template for the vault
├── site.yml               provision → deploy (optional flow)
├── playbooks/             provision-lxc.yml, deploy.yml
├── roles/                 lxc_provision, base, webtron_app, nginx_proxy
└── scripts/make-db-snapshot.sh   consistent DB snapshot for migration
```

## Prerequisites

**On the Ansible controller (this machine):**

```bash
ansible-galaxy collection install -r requirements.yml
# also needs: rsync, sqlite3, and the SSH private key in inventory/group_vars/all/main.yml
# (proxmoxer/requests + community.proxmox only needed for the optional provision flow)
```

**On the existing container** (you created it): a Debian/Ubuntu LXC reachable at
`192.0.2.20` with your SSH public key in `root`'s `authorized_keys`. Because the
app patches Chromium with `--no-sandbox --disable-dev-shm-usage`, it runs even in an
unprivileged LXC with a small `/dev/shm`. For best results, ensure the container was
created with the `nesting=1` feature (Proxmox: container → Options → Features).

<details><summary>Optional provision flow — Proxmox API prerequisites</summary>

- An **API token** (`user@realm!tokenid`) → `vault_proxmox_api_user` (`root@pam`),
  `vault_proxmox_api_token_id`, `vault_proxmox_api_token_secret`.
- A `rootdir` storage for the rootfs and a `vztmpl` storage for the template.
- `pip install proxmoxer requests` on the controller; root SSH to the PVE node.
</details>

## Configure

1. Edit **`inventory/group_vars/all/main.yml`** — at minimum the SSH key paths, `webtron_timezone`,
   `webtron_port`, and `webtron_memory_mb` (used as the systemd `MemoryMax`). The
   container address (`192.0.2.20` in these examples) is set in `inventory/hosts.yml`. (Proxmox/static-IP
   vars only matter for the optional provision flow.)
2. Create the **encrypted vault** from the template:
   ```bash
   ansible-vault create inventory/group_vars/all/vault.yml
   # paste the keys from secrets.example.yml with real values
   ```
   Put your vault password in `.vault_pass` (gitignored) or drop `vault_password_file`
   from `ansible.cfg` and use `--ask-vault-pass`.

> ⚠️ `vault_webtron_password` is required; the deploy stops if it is empty or the vault
> isn't loaded. An empty password would disable auth and expose the whole API, including
> the SSRF-capable `/proxy` endpoint.

## Migrate existing data (recommended)

Your live DB is WAL-mode; recent writes sit in `tracker.db-wal`. **Do not** rsync the
raw files. Instead, with the **source app stopped**:

```bash
./scripts/make-db-snapshot.sh
# prints the absolute path of tracker-migrate.db and verifies integrity + row counts
```

Set `webtron_db_snapshot:` in `inventory/group_vars/all/main.yml` to that path. The seed step is
tagged and guarded, so include it on the first deploy with `--tags all,seed-data`
(below). Leave `webtron_db_snapshot` empty to start fresh (the app creates a new DB).

## Deploy

```bash
# first run, including the one-time data seed:
ansible-playbook playbooks/deploy.yml --tags all,seed-data --ask-vault-pass

# subsequent runs (idempotent; never re-seeds data):
ansible-playbook playbooks/deploy.yml --ask-vault-pass
```

(Use `site.yml` instead only if you want Ansible to create the LXC first.)

## Verify

```bash
# from your LAN
curl http://192.0.2.20/                       # returns the SPA HTML
# inside the container (ssh root@192.0.2.20)
systemctl status webtron                         # active (running)
journalctl -u webtron -n 50                       # logs
```

Then in the UI, run a check on a Playwright-fetched item (validates Chromium works in
the unprivileged LXC) and confirm migrated items/history appear.

## Notes & decisions

- **Chromium needs `--no-sandbox`** in an unprivileged LXC. This is handled in the app
  (`tracker/fetchers/playwright.py`, matching the selenium/puppeteer fetchers) plus
  `nesting=1,keyctl=1` features and a sized `/dev/shm`.
- **Single uvicorn worker** is mandatory (in-process scheduler, SQLite single-writer,
  in-process auth tokens).
- **No TLS** by default — the app binds loopback and nginx serves plain HTTP on `:80`,
  intended for LAN/VPN use. The login posts a password in clear text, so add TLS
  (certbot) or use a VPN/Tailscale before exposing it more widely. Restrict `:80` with
  the Proxmox firewall as defense-in-depth.
- **Backups**: `webtron-backup.timer` runs nightly (`backup.sh`, online `.backup` API),
  keeping `webtron_backup_keep_days` of gzipped copies in `<app_dir>/backups`. Pair with
  Proxmox/PBS snapshots for offsite retention.
