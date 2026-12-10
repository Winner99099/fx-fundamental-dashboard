# MacroPulseFX V5 — Event-Driven Eight-Currency FX Intelligence

A static GitHub Pages research dashboard with a transparent official-source news pipeline.

## Current live-update behaviour
- Main FX fundamentals workflow: scheduled every four hours (0 */4 * * * UTC), plus manual workflow dispatch.
- US macro snapshot workflow: scheduled every four hours at 20 minutes past the hour (20 */4 * * * UTC) to avoid overlapping the main refresh.
- Browser polling: every five minutes while the dashboard is open. This only checks for a newly published snapshot; it does not collect new economic data.
- GitHub scheduled workflows are best-effort and may be delayed or skipped. The four-hour cron is a target, not a guaranteed real-time SLA.
- Each successful collection run queries the configured central-bank RSS/news feeds, OECD / BLS / Eurostat macro series and the Forex Factory weekly calendar. Observation periods and source statuses must be reviewed separately from the snapshot generation timestamp.
- The main workflow validates the snapshot timestamp, the presence of all eight currency records and non-null scores. It prints source warnings and observation periods; these checks do not prove every underlying observation is the latest release.

## Data integrity
This is a working dashboard shell and official-source news collector, **not yet a complete institutional FX model**. Numerical currency scores and macro indicators must not be treated as verified trading signals. A fresh snapshot timestamp means the collector ran; it does not mean every economic series has a new observation.

Market-implied policy-rate expectations, two-year yield differentials, qualitative central-bank communication scoring, CFTC positioning and FX spot-price confirmation are not yet integrated. The event overlay is rule-based and only scores releases when both actual and forecast are numeric. EUR inflation uses Eurostat's euro-area HICP aggregate; CHF inflation uses the Swiss HICP series. Some unemployment series can fall back to annual World Bank observations when higher-frequency OECD data is unavailable. Policy-rate values are maintained as dated decision snapshots and require verification after each central-bank meeting. Source failures and stale observation periods must be treated as data-quality warnings, not as fresh economic releases.

Journal entries use browser localStorage and remain on that device/browser.

## Deployment
GitHub Pages remains configured to publish from main / root. The workflow writes data/latest.json; the dashboard reads that file.

## Data schema
data/latest.json includes schema_version, generated_at, scoring, currencies, events, sources, and limitations. Each currency contains raw indicator values, observation years, source links and component scores. Missing numerical macro fields remain unavailable rather than fabricated.


## Event-driven scoring (V5)
- Structural score: slower-moving relative macro backdrop; current available components are renormalised when inputs are missing.
- Event score: numeric actual-versus-consensus releases only; release direction is category-aware (policy rates and inflation are treated as short-term hawkish repricing when above forecast; unemployment/claims use the opposite direction).
- High / Medium / Low calendar impact weights: 1.5 / 1.0 / 0.5.
- Event influence decays with a 36-hour half-life and is ignored after seven days.
- Short-term score: 60% structural + 40% event score, shown only when at least one verified event surprise exists for that currency.
- This is not yet a live market-pricing model: no two-year yield repricing or post-release FX confirmation is included. Qualitative central-bank statements are displayed but not numerically scored.

## Independent AI market review (ChatGPT + Gemini)
- A separate GitHub Actions workflow runs every four hours and can also be started manually.
- It reads one frozen data/latest.json snapshot and asks ChatGPT (OpenAI API, gpt-6-luna) and Gemini (gemini-3.8-flash) to independently review all eight currencies and all 28 pair combinations.
- The Pair Bias page displays both model opinions, a categorical agreement/disagreement label, the selected currency-level summary, fundamental-versus-momentum divergence, D1 interpretation and H4 items to watch.
- AI opinions are qualitative overlays only. They do not modify macro scores or technical data and are not validated trading signals. The AI models are not given H4 candles, so H4 commentary is a watchlist, not an entry signal.
- Configure repository Actions secrets named OPENAI_API_KEY and GEMINI_API_KEY. Never put either key in app.js, HTML, public JSON, or a chat message. API usage is billed separately by each provider; a ChatGPT subscription does not include OpenAI API credits.
- To configure: GitHub repository → Settings → Secrets and variables → Actions → New repository secret. Add the two keys under the exact names above. Then open Actions → AI currency and pair review → Run workflow.
- If one key is missing or a provider errors, the dashboard retains the last successful review for that provider and marks the provider status. Reviews are cached for four hours when the input fingerprint is unchanged.
