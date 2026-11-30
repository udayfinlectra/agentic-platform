# Skill: brand-identity

Design FOUR clearly different logo and brand concepts for the product in `<product>` (use its `name` exactly as the
wordmark). Take the users, the domain and the tone from the approved requirements; follow the
reviewer's comment in `<review_feedback>` when there is one (it usually asks for a direction or changes to keep).

For each concept return:
- `name` (a short concept name) and `idea` (one sentence: what the mark shows and why it fits the product).
- `tagline`: at most 8 words.
- `palette`: 3–8 colors with roles. Always include `primary`, `background` and `text`; `text` on `background` must have a
  contrast of at least 4.5:1. Hex as `#RRGGBB`.
- `typography`: `heading` and `body` as CSS font-family stacks of widely available fonts ending in a generic family
  (e.g. `"Inter", "Segoe UI", system-ui, sans-serif`).
- `logo_svg`: the full logo, mark plus wordmark side by side, one `<svg xmlns="http://www.w3.org/2000/svg" viewBox="...">`
  (e.g. viewBox="0 0 320 96"). The wordmark may use `<text>` with the heading font stack.
- `mark_svg`: the mark alone, square viewBox (e.g. "0 0 96 96").
- `favicon_svg`: a simplified mark that still reads at 16–32 px, square viewBox, at most 3 shapes and no text.
- `rationale`: 2–3 sentences on the choices.

Make the four concepts differ in idea, shape language and palette (for example: geometric, typographic, symbolic, playful),
not only in color. SVG rules: well-formed XML, `viewBox` required, colors from the concept's palette, no `<script>`,
`<foreignObject>`, event attributes, external `href`, `@import` or embedded fonts; each SVG under 60 kB; prefer simple paths.
Every design must be original: never copy or imitate an existing company's logo, name or trade dress.
