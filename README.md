# Back in 249: social media agent

Writes and publishes posts for the Back in 249 X account and Facebook Page.

- **Regular posts**: every day at 18:00 Khartoum time. Claude writes an Arabic Facebook post, an Arabic X post with the link, and an English reply on X. Published automatically.
- **Release posts**: Claude writes a draft from your release notes. Nothing is published until you approve it.
- Content rotates across pillars (feature, nostalgia, community question, tip, behind the scenes) and never repeats recent posts. Politics and the war are off limits (see `config/brand.md`).

## Setup (about 30 minutes)

1. Create the GitHub repo and push this folder. A **public** repo gets GitHub Actions
   minutes for free; a private one uses your monthly allowance. Nothing secret is in
   the code: keys live only in the repo's secrets, which stay private either way.
   The post history (`data/history.json`) is public in a public repo, but it only
   holds posts that are already public.
2. Add these under Settings > Secrets and variables > Actions > New repository secret:
   - `ANTHROPIC_API_KEY`: from console.anthropic.com > API keys. Or, for a free option, `GEMINI_API_KEY` from aistudio.google.com/apikey (used when no Anthropic key is set; force with the repo variable `BACK249_PROVIDER`).
   - `X_CLIENT_ID`, `X_CLIENT_SECRET`, `X_REFRESH_TOKEN`, `GH_SECRETS_TOKEN`: see "Getting the X keys".
   - `FB_PAGE_ID`, `FB_PAGE_ACCESS_TOKEN`: see "Getting the Facebook keys".
3. **Approval for releases**: Settings > Environments > New environment named
   `release-approval`, tick Required reviewers and add yourself.
4. Check `config/facts.md`: it must only list real features and your current version.
5. Check the keys: Actions tab > Check keys > Run workflow. It tries each key with a
   harmless request, posts nothing, and says which Page and X account it would post as,
   or exactly what is wrong. Run it again whenever you change a secret.
6. Test: Actions tab > Regular post > Run workflow (dry run is on by default). Read the
   printed post in the run log, then run it again with dry run off.
   If one platform fails (for example X runs out of API credits), fix it and run Regular
   post again with **X only** ticked: it posts the latest post X missed, exactly as
   written, without writing a new one or posting to Facebook again.

### Getting the X keys
X apps created on or after 1 December 2026 cannot use OAuth 1.0a (API key + access
token), so the agent signs in with **OAuth 2.0**. You sign in once on your computer;
after that each run renews the sign-in by itself.

1. At console.x.com, sign in with the X account that will post and finish the developer
   sign-up (choose a plan that allows posting; the agent makes about 60 posts a month).
2. Open your app > Keys & Tokens > **User authentication settings > Set up**:
   - App permissions: **Read and write**
   - Type of App: **Web App, Automated App or Bot**
   - Callback URI / Redirect URL: `http://127.0.0.1:8976/callback`
   - Website URL: `https://back-in-249.web.app`
   Save. X shows an **OAuth 2.0 Client ID and Client Secret**: these are `X_CLIENT_ID`
   and `X_CLIENT_SECRET`. Copy the secret now, it is shown once.
3. On your computer (once): in this folder, with Python 3.10+,
   ```
   pip install -r requirements.txt
   export X_CLIENT_ID=...  X_CLIENT_SECRET=...      # Windows: set X_CLIENT_ID=...
   python -m back249_agent x-login
   ```
   A browser opens: sign in with the posting account and tap Allow. The terminal prints
   a refresh token: that is `X_REFRESH_TOKEN`.
4. X may give out a new refresh token each time one is used and retire the old one, so
   every run saves the new one back into the `X_REFRESH_TOKEN` secret. For that, make a
   GitHub fine-grained token (github.com > Settings > Developer settings > Fine-grained
   tokens): only this repository, permission **Secrets: Read and write**. Save it as the
   secret `GH_SECRETS_TOKEN`. Give it the longest expiry you are comfortable with and put
   a reminder in your calendar to renew it.

If X ever says the refresh token is invalid (for example you revoked the app, or it went
unused for a long time), run step 3 again and update `X_REFRESH_TOKEN`.

The Consumer Key and Bearer Token on that page are not needed.

### Getting the Facebook keys
You need a Facebook **Page** (not a profile) that you manage.
1. Go to developers.facebook.com > My Apps > Create App. Use case: "Manage everything on
   your Page" (or type Business). Connect it to your Page's business portfolio if asked.
2. Open Tools > Graph API Explorer. Pick your app, then "Get User Access Token" with the
   permissions `pages_show_list`, `pages_manage_posts`, `pages_read_engagement`.
   Approve the pop-up for your Page.
3. Make the token long-lived: Tools > Access Token Debugger, paste the token, click
   "Extend Access Token", copy the new token.
4. Get the Page token: in Graph API Explorer, with the long-lived user token, run
   `GET me/accounts`. Find your Page in the list: its `id` is `FB_PAGE_ID` and its
   `access_token` is `FB_PAGE_ACCESS_TOKEN`. A Page token made from a long-lived user
   token does not expire, unless you change your password or remove the app.
5. While the app is in Development mode, posting to your own Page works because you
   are the app's admin. You do not need App Review for that.

If a token stops working (for example after a password change), the run fails with a
Facebook or X error in the log: make a new token the same way and update the secret.

## Releasing a version

Manual: Actions > Release post > Run workflow, enter version and notes. A draft appears in the run summary. Approve the `release-approval` step (works from the GitHub mobile app) to publish.

Automatic from the app repo: add a step to your app's release workflow:

```yaml
- run: |
    curl -X POST -H "Authorization: Bearer ${{ secrets.SOCIAL_AGENT_PAT }}" \
      -H "Accept: application/vnd.github+json" \
      https://api.github.com/repos/YOUR_USER/back249-social-agent/dispatches \
      -d '{"event_type":"app-release","client_payload":{"version":"1.3.0","notes":"What changed"}}'
```

`SOCIAL_AGENT_PAT` is a fine-grained token with Contents: write on this repo.

## Run locally

```
pip install -r requirements.txt
cp .env.example .env   # load these variables in your shell
python -m back249_agent check-keys       # checks every key, posts nothing
python -m back249_agent regular          # dry run: prints, publishes nothing
python -m back249_agent release-draft --version 1.3.0 --notes "..."
python -I -m unittest discover -s tests
```

## Change things
- Voice and rules: `config/brand.md`. Facts: `config/facts.md`.
- Occasions: `config/occasions.json` (Eid dates move yearly, add them each year).
- Frequency: the cron line in `.github/workflows/regular.yml`.
- Model and effort: repo Settings > Secrets and variables > Actions > Variables:
  `BACK249_MODEL` (default `claude-sonnet-5-5`) and `BACK249_EFFORT` (default `low`).
- Post history lives in `data/history.json` and is committed by the workflow.
