# Ryause Discord Bot

Discord front-end for the Ryause profile catalogues.

* **Browse** the official profiles (`SkidderiumX/Ryause-Official-Profiles`) and the
  community catalogue (`SkidderiumX/Ryause-Community-Profiles`) without opening the game.
* **Upload** a profile exported from `Manager` → `Create profile`. It is stored in
  Supabase Storage and queued for review.
* **Review** uploads with `/usercontent approve`, which publishes the file to the
  community repository through a pull request.
* **Download** any listed profile straight from Discord as a `.json` attachment.

Everything is a slash command; the bot also works in DMs for downloads.

```
/───────────────────────────────────────
usercontent upload   upload a .json profile for review
usercontent list     list published configs (sort, author, search)
usercontent info     one config, with a Download button
usercontent refresh  refresh a config, or repost the list
usercontent delete   delete one of your configs
usercontent approve  staff: approve + open a pull request
usercontent reject   staff: reject with a reason
/───────────────────────────────────────
profiles official    browse the official catalogue
profiles community   browse community profiles
profiles refresh     re-download an index.json from GitHub
```

Passing `query:all` (or `*`, `everything`) to `/profiles official`,
`/profiles community` or `/usercontent list` skips the text filter and shows the
whole catalogue, page by page. Without it, `query:` is a normal substring search
over titles, authors and descriptions.

## How it fits together

```
Discord ──▶ bot (Python) ──▶ Supabase Postgres + Storage   (uploads, review queue)
                    └──────▶ raw.githubusercontent.com      (official + community lists)
                    └──────▶ GitHub API                    (pull request on approval)
```

* Uploads always land as `status = 'pending'` and are invisible to everyone but
  staff and the uploader.
* Approving copies the stored bytes into `profiles/<name>.json` on a new branch and
  updates `index.json`, so the in-game browser sees it as soon as the PR is merged.
* Deleting a published config opens a removal PR instead of rewriting history.
* The bot keeps the original file bytes, so the `sha1` still matches what the client
  downloaded and the in-game checksum passes.

## 1. Create the Discord application

1. Open <https://discord.com/developers/applications> → **New Application**.
2. **Bot** → **Reset Token** → copy it into `DISCORD_TOKEN`.
3. **OAuth2 → URL Generator**: scopes `bot` + `applications.commands`, permissions
   `Send Messages`, `Attach Files`, `Embed Links`, `Use Slash Commands`.
   Open the generated URL to invite the bot.
4. Copy the server id (right click the server → *Copy Server ID*) into `DISCORD_GUILD_ID`
   so commands appear immediately instead of after an hour.
5. Optional: create a `Reviewer` role, copy its id into `STAFF_ROLE_IDS`
   (comma separated if you have several).

## 2. Set up Supabase

The schema lives in [`schema.sql`](schema.sql) and is already applied to the
project used by the website (`lqkokegmgwtfilscrjay`). For a fresh project:

1. Dashboard → **SQL Editor** → paste `schema.sql` → **Run**.
2. Dashboard → **Project Settings → API**:
   * `Project URL` → `SUPABASE_URL`
   * `service_role` **secret** → `SUPABASE_SERVICE_KEY`

> The service role key bypasses row level security. It only belongs in this bot's
> environment; never in the website or the Minecraft client. The site keeps using
> the publishable key.

The schema creates:

| Object | Purpose |
| --- | --- |
| `public.user_configs` | One row per upload: name, author, SHA-1, status, counters. |
| `public.user_config_stats` | Approved / pending / rejected / download totals. |
| `public.increment_config_downloads(uuid)` | Atomic counter used by the Download button. |
| Storage bucket `user-configs` | Private files, 256 KiB limit, served through 15 minute signed URLs. |

Row level security lets `anon` read **approved** rows only. Writes require the
service role, so nobody can push a file by calling the REST API directly.

## 3. GitHub token for publishing

Approvals open a pull request, so the bot needs a token that can write to
`Ryause-Community-Profiles`:

1. GitHub → **Settings → Developer settings → Personal access tokens → Fine-grained**.
2. Repository access: only `SkidderiumX/Ryause-Community-Profiles`.
3. Permissions: **Contents: Read and write**, **Pull requests: Read and write**.
4. Put the token in `GITHUB_TOKEN`.

Without it the bot still works; approvals are recorded in Supabase and the reply
says that no pull request was opened.

## 4. Run it

```powershell
Copy-Item .env.example .env
notepad .env            # fill in DISCORD_TOKEN, SUPABASE_SERVICE_KEY, GITHUB_TOKEN
.\run.ps1 -Check        # validates the configuration
.\run.ps1               # starts the bot
```

On Linux/macOS:

```sh
cp .env.example .env && $EDITOR .env
./run.sh
```

The first run creates `.venv/` and installs `discord.py` + `requests`.

### Docker / free host

```sh
docker build -t ryause-bot .
docker run --env-file .env ryause-bot
```

Or, on a VPS or home server, with automatic restarts:

```sh
docker compose up -d --build
```

Any host that keeps a process alive works (Railway, Fly.io, a VPS, Oracle Cloud
Always Free). [`HOSTING.md`](HOSTING.md) walks through each option and lists what
to watch out for. `DISCORD_TOKEN`, `SUPABASE_URL` and `SUPABASE_SERVICE_KEY` are
required. The bot needs no inbound port and no disk beyond its catalogue cache.

## Configuration reference

| Variable | Required | Default | Notes |
| --- | --- | --- | --- |
| `DISCORD_TOKEN` | yes | — | Bot token. |
| `SUPABASE_URL` | yes | — | `https://<ref>.supabase.co` |
| `SUPABASE_SERVICE_KEY` | yes | — | Service role secret. |
| `GITHUB_TOKEN` | no | — | Enables pull requests on approval. |
| `DISCORD_GUILD_ID` | no | global | Instant command sync when set. |
| `STAFF_ROLE_IDS` | no | — | Roles allowed to review / delete anything. |
| `LOG_CHANNEL_ID` | no | — | Channel for upload / approve / delete logs. |
| `OFFICIAL_REPO` | no | `SkidderiumX/Ryause-Official-Profiles` | Catalogue source. |
| `COMMUNITY_REPO` | no | `SkidderiumX/Ryause-Community-Profiles` | Upload target. |
| `REPO_BRANCH` | no | `main` | Branch read and merged into. |
| `SUPABASE_BUCKET` | no | `user-configs` | Storage bucket. |
| `CATALOGUE_TTL` | no | `300` | Seconds an `index.json` stays cached. |

`.env` is git-ignored. Use `.env.example` as the template.

## Profile rules

A file is accepted when it is at most 256 KiB, parses as a JSON object with a
non-empty `modules` array, and its name is 1–14 characters of letters, digits,
space, `_` or `-` (the same check the client's `Profiles.validName` uses). Profile
files written by the Java client are often cp1252 rather than UTF-8; the bot detects
the encoding, validates it, and stores the untouched bytes so SHA-1 checks still pass.

`name` defaults to a slug of the title: `Hypixel config` → `hypixel-config`.
If the name is taken by someone else, pass `name:` explicitly.

## Tests

```sh
.\.venv\Scripts\python.exe -m unittest discover -s tests -t .
```

The suite covers the name/validation rules, cp1252 handling, SHA-1 over raw bytes,
index parsing and the slash-command tree. No network or token required.

## Troubleshooting

| Symptom | Cause |
| --- | --- |
| `SUPABASE_SERVICE_KEY looks like a publishable key` | Uploads will fail with an RLS error; use the service role secret. |
| Commands missing in Discord | Global sync can take an hour — set `DISCORD_GUILD_ID` and restart. |
| `GitHub rejected the request: 403` | Token lacks Contents / Pull requests write, or is expired. |
| `Storage upload failed: 400` | File over 256 KiB, or the bucket is missing — re-run `schema.sql`. |
| Download button says the link expired | Signed URLs last 15 minutes; press Download again. |
#### SkidderiumX's Brain Share
 Just Take EVERYTHING U WANT :3
