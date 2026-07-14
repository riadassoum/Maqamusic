# Publishing Maqamusic to GitHub — step by step

This guide takes you from the files in this folder to a live GitHub repository
with an installable add-on on its Releases page. You only need to do the one-time
setup once; after that, pushing a version tag builds and publishes a release
automatically.

Everything here uses the ordinary `git` command line. If you prefer GitHub
Desktop, the same steps apply through its interface.

---

## 0. Before you start

- Install **git**: https://git-scm.com/downloads
- Have a **GitHub account**: https://github.com/join
- (Optional) Install the **GitHub CLI** (`gh`) to create the repo from the
  terminal: https://cli.github.com/ — otherwise you'll create it in the browser.

Open a terminal **in this project folder** (the one containing `manifest.ini`,
`build.py`, and `README.md`).

---

## 1. Fill in your details

Two small edits so the add-on points at your repository:

1. In **`buildVars.py`**, replace both `REPLACE_ME` URLs with your GitHub username
   and repository name, for example:

   ```python
   "addon_url": "https://github.com/yourname/maqamusic",
   "addon_sourceURL": "https://github.com/yourname/maqamusic",
   ```

2. In **`manifest.ini`**, set the `url` line to the same address:

   ```ini
   url = "https://github.com/yourname/maqamusic"
   ```

(These are optional for the add-on to work, but they make the "add-on details"
and update links in NVDA point to your project.)

---

## 2. Create the local git repository

```bash
git init
git add .
git commit -m "Maqamusic 3.0"
```

`git init` starts version control here; `git add .` stages every file (the
`.gitignore` already excludes build output and caches); `git commit` records the
first snapshot.

If git asks who you are, set your name and email once:

```bash
git config --global user.name "Your Name"
git config --global user.email "you@example.com"
```

---

## 3. Create the GitHub repository and push

### Option A — with the GitHub CLI (one command)

```bash
gh repo create maqamusic --public --source=. --remote=origin --push
```

That creates the repo on GitHub, links it, and uploads your commit.

### Option B — in the browser

1. Go to https://github.com/new
2. Name it `maqamusic`, choose **Public**, and **do not** add a README,
   .gitignore, or licence (you already have them). Click **Create repository**.
3. GitHub shows a "push an existing repository" snippet. Run it — it looks like:

   ```bash
   git remote add origin https://github.com/yourname/maqamusic.git
   git branch -M main
   git push -u origin main
   ```

Your code is now on GitHub.

---

## 4. Make the first release (the installable add-on)

The included GitHub Actions workflow (`.github/workflows/build.yml`) builds the
add-on on every push, and — when you push a **version tag** — attaches the built
`.nvda-addon` to a GitHub Release automatically.

To cut version 3.0:

```bash
git tag v3.0
git push origin v3.0
```

Then, on GitHub, open the **Actions** tab and watch the `build` workflow run.
When it finishes, the **Releases** page will have a `v3.0` release with
`Maqamusic-3.0.nvda-addon` attached, ready for anyone to download and install.

> The first time a workflow tries to create a release, GitHub may need you to
> allow it: **Settings → Actions → General → Workflow permissions →** select
> **Read and write permissions**, then save and re-run the workflow (or push the
> tag again).

You can also just run `python3 build.py` locally and upload the resulting
`.nvda-addon` by hand under **Releases → Draft a new release**, if you'd rather
not use the automated workflow.

---

## 5. Making future updates

1. Edit the code.
2. Bump the version in **`manifest.ini`** (and `buildVars.py` to match), e.g. `3.1`.
3. Commit and push:

   ```bash
   git add .
   git commit -m "Describe what changed"
   git push
   ```

4. Tag the new version to publish a release:

   ```bash
   git tag v3.1
   git push origin v3.1
   ```

That's it — the workflow builds and publishes `Maqamusic-3.1.nvda-addon`.

---

## Building locally at any time

You never need GitHub to build the add-on. In this folder:

```bash
python3 build.py
```

This writes `Maqamusic-<version>.nvda-addon` (installable) and a matching source
zip. It needs only Python 3 — no other tools.

---

## Optional: list the add-on in the NVDA community add-on store

Once your repository is public and has a tagged release, you can submit the
add-on to the official NVDA add-on store so users can find it inside NVDA. See
the community datastore instructions:
https://github.com/nvaccess/addon-datastore#readme

This is optional — the add-on installs perfectly well from the `.nvda-addon`
file on your Releases page without it.
