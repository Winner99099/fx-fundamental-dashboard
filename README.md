# MacroPulseFX V6 — Eight-Currency FX Intelligence

A static GitHub Pages research dashboard with a transparent official-source news pipeline.

## Current live-update behaviour
- Main FX fundamentals workflow: scheduled every four hours (0 */4 * * * UTC), plus manual workflow dispatch.
- US macro snapshot workflow: scheduled every four hours at 20 minutes past the hour (20 */4 * * * UTC) to avoid overlapping the main refresh.
- Browser polling: every five minutes while the dashboard is open. This only checks for a newly published snapshot; it does not collect new economic data.
- GitHub scheduled workflows are best-effort and may be delayed or skipped. The four-hour cron is a target, not a guaranteed real-time SLA.
- Each successful collection run queries configured central-bank news feeds, OECD / BLS / Eurostat macro series and the Forex Factory calendar. The separate US macro workflow updates its own snapshot.
- The main workflow validates the snapshot timestamp, all eight currency records and non-null scores. It prints source warnings and observation periods; these checks do not prove every underlying observation is the latest release.
- Policy-rate figures in `scripts/update_data.py` are dated decision snapshots. They are checked against official central-bank publications and must be revised after each decision; the four-hour data refresh does not automatically extract every new policy rate.
- The Central Bank Intelligence narrative is maintained separately in `data/central_bank_intelligence.json`. Its review date is checked by the page; an assessment older than seven days is flagged for review. This qualitative policy assessment is not automatically generated from headlines.

## Data integrity
This is a working dashboard shell and official-source news collector, **not yet a complete institutional FX model**. Numerical currency scores and macro indicators must not be treated as verified trading signals. A fresh snapshot timestamp means the collector ran; it does not mean every economic series has a new observation.

Market-implied policy-rate expectations, two-year yield differentials, qualitative central-bank communication scoring, CFTC positioning and FX spot-price confirmation are not yet integrated. The event overlay is rule-based and only scores releases when both actual and forecast are numeric. EUR inflation uses Eurostat's euro-area HICP aggregate; CHF inflation uses the Swiss HICP series. Some unemployment series can fall back to annual World Bank observations when higher-frequency OECD data is unavailable. Policy-rate values are maintained as dated decision snapshots and require verification after each central-bank meeting. Annual World Bank fallbacks are excluded from relative scoring when they are too stale to represent current conditions. Source failures and stale observation periods must be treated as data-quality warnings, not as fresh economic releases.

Journal entries use browser localStorage and remain on that device/browser.

## Deployment
GitHub Pages remains configured to publish from main / root. The workflow writes data/latest.json; the dashboard reads that file.

## Data schema
data/latest.json includes schema_version, generated_at, scoring, currencies, events, sources, and limitations. Each currency contains raw indicator values, observation years, source links and component scores. Missing numerical macro fields remain unavailable rather than fabricated.


## Scoring and limitations
- Structural score: cross-sectional relative macro measure using available policy-rate level, inflation relative to target, GDP growth and employment inputs. Missing components are not treated as zero.
- Short-term score: combines the structural baseline with dated macro-trend inputs; verified event surprises are included only when numeric actual-versus-consensus data are available.
- Policy-rate level is a carry proxy, not a market-implied forecast of the next central-bank move.
- This is not a live market-pricing model: two-year yield repricing, a complete consensus-surprise feed, CFTC positioning and post-release FX price confirmation are not yet integrated.

## AI review status
The automated AI currency/pair review workflow has been removed/disabled. The AI Momentum Review interface remains under Additional Tools but should not be relied on until the integration is repaired and tested.
