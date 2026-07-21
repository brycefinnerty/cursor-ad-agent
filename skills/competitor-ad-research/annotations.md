# Evidence-backed annotation contract

Annotations are optional qualitative notes created after an agent or human visually inspects downloaded creative files. They enrich `BRIEF.md` but never change the objective score.

## Workflow

1. Run the ranker with `--emit-annotation-template`.
2. Copy `annotations.template.json` to `annotations.json`.
3. Open every file referenced by `observed_from`.
4. Describe only visible facts.
5. Leave `motif` empty if the file was not inspected or the pattern is uncertain.
6. Rerun the ranker with `--annotations`.

Do not derive a visual motif from ad copy, filenames, page identity, score, longevity, or another ad from the same page.

## Schema

The preferred form is an Ad Library ID-keyed object:

```json
{
  "schema_version": 1,
  "ads": {
    "1234567890": {
      "observed_from": "outputs/competitor-research/example/creatives/example-page/1234567890/001-image.jpg",
      "motif": "Product bottle centered beside a handwritten three-line benefit list",
      "evidence": "The local image visibly shows one bottle on the right and three marker-written lines on a white card on the left.",
      "why_relevant": "The split composition can be adapted using the user's own product photo and verified benefits.",
      "adaptation_notes": "Keep the one-product/three-line structure; replace all competitor branding and claims.",
      "priority": "high",
      "confidence": 0.94,
      "selected": true
    }
  }
}
```

A list is also accepted when every item has `ad_library_id`, but the ID-keyed form prevents accidental duplicate annotations.

## Fields

| Field | Type | Required | Rule |
|---|---|---|---|
| `observed_from` | string | With `motif` | Must resolve to an existing repo-local file associated with the same ad |
| `motif` | string | No | A reusable visual/structural pattern directly observed in that file |
| `evidence` | string | With `motif` | Concrete visible details that justify the motif |
| `why_relevant` | string | No | Qualitative fit note; clearly labeled as annotation |
| `adaptation_notes` | string | No | What may transfer and what must change |
| `priority` | string | No | `high`, `medium`, or `low` |
| `confidence` | number | No | Finite value from 0 through 1 |
| `selected` | boolean | No | Includes this ad in brief detail even when outside Top N |

Unknown fields are ignored. Unknown Ad Library IDs are rejected.

## Motif gate

When `motif` is non-empty, the ranker requires all of the following:

1. Non-empty `evidence`.
2. Non-empty `observed_from`.
3. `observed_from` remains inside the repository.
4. The file exists.
5. The file is listed as a local creative for the same Ad Library ID.

This verifies provenance, not truth. The reviewing agent must still inspect the pixels/video and write faithful evidence.

## Good versus unsupported annotation

Good:

```json
{
  "motif": "Native testimonial screenshot with two red arrows pointing to one metric",
  "evidence": "The inspected image contains a post-style white card and exactly two red arrows converging on the bold percentage in line four.",
  "observed_from": "outputs/competitor-research/example/creatives/page/123/001-image.jpg"
}
```

Unsupported:

```json
{
  "motif": "High-performing testimonial format",
  "evidence": "It ran for 180 days."
}
```

The unsupported example claims performance, relies on metadata rather than visible evidence, and has no inspected local source.

## Adaptation boundaries

- Reuse format, layout, pacing, camera grammar, or proof structure only after verifying it.
- Replace competitor branding, logos, people, product images, proprietary UI, copy, and claims.
- Do not carry over outcome claims unless the user can substantiate their own replacement.
- Annotation priority is human/agent judgment and must not be presented as objective performance evidence.
- For videos, annotation is a research note only; the Arcads clone-ad skill must still perform its own frame/audio/beat analysis.
