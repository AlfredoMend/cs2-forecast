# Deployment

Two options. The first is free and needs only a GitHub account.

## A. GitHub Actions and GitHub Pages

A scheduled workflow runs whether or not anyone visits the site. It is asked to start six times an hour, but GitHub skips many scheduled runs: on the first day only one started in ten hours. If you need reliable timing, use option B or start the workflow from an outside scheduler. It restores the database, collects new data, scores finished matches, predicts coming ones and publishes the site.

1. Create a **public** repository and push this project to its `main` branch. Actions minutes are free for public repositories; a private one would use up its free allowance at this pace.
2. In the repository, open **Settings > Pages** and set **Source** to **GitHub Actions**.
3. Open **Actions > Update predictions and publish the site** and choose **Run workflow**. The first run also downloads the history and trains the model.

The site appears at `https://<user>.github.io/<repository>/`.

Good to know:

- The database is kept as a compressed file in a draft release called `cs2-state`, visible only to people who can write to the repository. The last five copies are kept. Do not delete it: it holds the prediction record. If it cannot be read, the run stops instead of starting over.
- Once a day the workflow commits `record/predictions.csv`, a public and dated track record. GitHub switches off schedules in public repositories after 60 days without activity, and this commit is meant to prevent that.
- GitHub can start scheduled runs late. If the data is more than two hours old, the site shows a warning.
- GitHub emails you when a run fails.
- GitHub Pages is not meant for running a commercial service.

## B. Vercel, a live API and PostgreSQL

1. **Database:** create a project at [Supabase](https://supabase.com) or [Neon](https://neon.tech) and copy the PostgreSQL connection string. On Supabase use the *Session pooler* string.
2. **API and updates:** on [Render](https://render.com), choose **New > Blueprint** and select the repository. Render reads [render.yaml](../render.yaml) and asks for `CS2_DATABASE_URL`. The service must be always on and have at least 1 GB of memory, 2 GB to be safe, so this is a paid plan. Any other Docker host works too, using `backend/Dockerfile`.
3. **Site:** on [Vercel](https://vercel.com), import the repository, set **Root Directory** to `frontend`, and add `NEXT_PUBLIC_API_URL` with the value `https://<your-api>/api/v1`.
4. Set `CS2_CORS_ORIGINS` on the API to the address of the site.

Run the update loop in one place only. Do not enable the GitHub schedule and the Render loop against the same database.

**Monitoring:** point an uptime monitor at `/api/v1/health`. It answers 503 when predictions have not been refreshed for about 90 minutes. `/api/v1/status` lists every source and job with its last error.

## Accounts and keys

| Service | Needed for | How to get it |
|---|---|---|
| GitHub | Option A | You already need it for the code |
| PandaScore | Optional second schedule feed | Sign up at [pandascore.co](https://www.pandascore.co), copy the token from the dashboard, and store it as the repository secret or environment variable `CS2_PANDASCORE_TOKEN` |
| Supabase or Neon, Render, Vercel | Option B only | Sign up on their sites |

## What has been tested

The pipeline ran from an empty database on SQLite and on PostgreSQL 16, with the same model scores. The site was tested with the live API and as static files, also under a sub-path as on GitHub Pages. Option A is live: the update workflow has collected data, stored the database, committed the record and published the site. The Docker image and the Render blueprint of option B have not run yet.
