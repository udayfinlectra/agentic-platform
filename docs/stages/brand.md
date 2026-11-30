# Stage S3c: Logo and brand (implemented)

Runs after G-STACK and before S4 Architecture. Code: [`platform_core/stages/brand.py`](../../platform_core/stages/brand.py),
[`governance/brand_checks.py`](../../governance/brand_checks.py). Gate: **G-BRAND** (product owner). For the step-by-step
guide see the [user manual](../user-manual.md#37-g-brand-logo-and-brand).

```
Run Settings → Logo and brand
  None    ──► S3c passes through (brand: {mode: none}) ──► nothing committed
  Auto    ──► A22 brand-identity: 4 concepts (logo, mark, favicon as SVG; palette, fonts, tagline)
          ──► checks B01–B05 ──fail──► back to A22 with the problems (then E2)
          ──► run page: Outputs → S3c Logo & brand → Choose (brand_choice) ──► G-BRAND Approve
  Manual  ──► Brand files location (Run Settings, or the run page's location box) ──► check M01, files and previews
          ──► G-BRAND Approve: the checked files are copied into runs/<id>/brand/
G-BRAND approved ──► brand_approved.json, docs/brand.md (run folder)
Start of Build   ──► publish_brand: commit into the layout's brand_dir on the topic branch ──► brand_published {files, commit}
S6 UX, S9 UI     ──► build_context: palette, fonts, tagline, logo / favicon / tokens.css paths (only when brand_published is set)
```

| Part | Where |
|---|---|
| Agent role | [`agents/a22-brand/role.md`](../../agents/a22-brand/role.md) |
| Skill | [`brand-identity`](../../skills/brand-identity/SKILL.md) |
| Contract | `contracts/brand_concepts.schema.json` (exactly 4 concepts) |
| Run page | `GET /api/brand?run=` (concepts or files and the current choice), `POST /api/brand/choose` `{run, concept, reviewer}`, `POST /api/brand/location` `{run, location, reviewer}` ([`platform_core/inbox/server.py`](../../platform_core/inbox/server.py)) |
| Run Settings | **Logo and brand** (None, Auto, Manual) and **Brand files location** ([`run_settings.py`](../../platform_components/agentic_platform/run_settings.py)) |

## Checks

| Check | Rule |
|---|---|
| B01 contract | the output matches `contracts/brand_concepts.schema.json` (4 concepts) |
| B02 safe SVG | well-formed XML with an `<svg>` root and a `viewBox`; no script, `foreignObject`, event handler, external reference (an `href` must be `#id` or an embedded image), style import, entity declaration or processing instruction other than the `<?xml …?>` declaration; animation elements may not change an `href` |
| B03 SVG size | each SVG at most 60 kB; the mark and the favicon have a square `viewBox` |
| B04 palette | roles `primary`, `background` and `text` present; text on background has a contrast of at least 4.5:1 (WCAG AA) |
| B05 distinct | the 4 concepts have different names and different logos |
| M01 files (manual) | the location exists; only images (`svg png jpg jpeg webp gif ico`), fonts (`ttf otf woff woff2`) and documents (`pdf md txt`), at least one image; at most 5 MB per file and 25 MB together; every SVG passes B02; hidden files and folders, symbolic links and junctions are skipped; more than 200 files is refused as "location too large" |

## Decisions at G-BRAND

| Mode | Approve | Request Changes |
|---|---|---|
| None | nothing to decide | — |
| Auto | needs a concept chosen on the run page (or `concept` in the decision's data); otherwise refused with "G-BRAND: no concept chosen" | 4 new concepts with the comment; the earlier choice is cleared, so the reviewer chooses again |
| Manual | needs a location whose files pass M01; otherwise refused with the problems. The checked bytes are copied into `runs/<id>/brand/` | the stage is checked again (enter another location on the run page) |

A choice belongs to the concept set it was made on: when new concepts are made, it is cleared, and a choice for another set
is ignored. A location entered on the run page wins over Run Settings. Documents in a manual location are listed separately
on the card, because they are committed into the brand folder too.

## Where the files go

| Layout | `brand_dir` |
|---|---|
| `python-web-v1` (platform default) | `frontend/brand/` |
| `modular-monorepo` | `apps/web/public/brand/` |

Auto commits `logo.svg` (mark and wordmark), `logo-mark.svg`, `favicon.svg`, `tokens.css` (the palette and fonts as CSS
variables `--brand-<role>`, `--brand-font-heading`, `--brand-font-body`), `brand.md` and `brand.json`. Manual commits the
checked copies from `runs/<id>/brand/` (each verified against its sha256). The commit (`brand: logo and brand of run <id>
(<mode>)`) is made once on the topic branch at the start of Build, so it goes into the pull request; a later Build commits
again only what changed. Every target must stay inside the repository: a `brand_dir` (from a repository's own
`.agentic/layout.yaml`) that is absolute, has a drive letter or `..` is refused.

`publish_brand` records `brand_published: {files, commit}` in the run state. `build_context` gives the brand to the UX (S6)
and UI (S9) agents only when that is set, so they never reference logo files that were not committed (for example when the
repository had uncommitted changes and the commit was skipped).

**Tests** ([`tests/test_brand_stage.py`](../../tests/test_brand_stage.py), no network): unsafe and broken SVGs refused,
four distinct readable concepts passing, Auto with retries on check failures, choosing a concept and committing its files,
manual files checked, shown and committed, None passing through, the run page's choice used when G-BRAND is approved on the
canvas, and the run page endpoints.
