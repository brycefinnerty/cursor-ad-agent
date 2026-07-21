# Third-party notices

The repository's original work remains licensed under the root [MIT
License](LICENSE). That license does not replace the terms for the third-party
material identified below.

## HyperFrames agent skills

- **Upstream:** [heygen-com/hyperframes](https://github.com/heygen-com/hyperframes)
- **Content-verified revision:**
  [`1d51a8a9751b6d7f30982d7425a949b254787fb4`](https://github.com/heygen-com/hyperframes/tree/1d51a8a9751b6d7f30982d7425a949b254787fb4)
- **Copyright:** Copyright 2026 HeyGen, Inc. and HyperFrames contributors
- **License:** Apache License 2.0; see
  [LICENSES/Apache-2.0-hyperframes.txt](LICENSES/Apache-2.0-hyperframes.txt)
- **Upstream NOTICE:** No `NOTICE` file exists at the verified revision.
- **Modifications:** None. The 146 distributed files and their executable
  modes match the verified upstream snapshot.

The covered scope is every file under these directories:

- `.agents/skills/animejs/`
- `.agents/skills/contribute-catalog/`
- `.agents/skills/css-animations/`
- `.agents/skills/gsap/`
- `.agents/skills/hyperframes/`
- `.agents/skills/hyperframes-cli/`
- `.agents/skills/hyperframes-media/`
- `.agents/skills/hyperframes-registry/`
- `.agents/skills/lottie/`
- `.agents/skills/remotion-to-hyperframes/`
- `.agents/skills/tailwind/`
- `.agents/skills/three/`
- `.agents/skills/typegpu/`
- `.agents/skills/waapi/`
- `.agents/skills/website-to-hyperframes/`

`skills-lock.json` records `heygen-com/hyperframes`, each upstream skill path,
and a computed content hash, but it has no source-revision field. The release
audit compared all 146 files byte-for-byte with the revision above, so this
notice supplies the missing source-revision provenance without changing the
lock-file schema.

## Excluded Google DeepMind material

`shared/skills/gemini-omni-flash/prompting/guide.md` was described in its
authoring history as scraped from Google DeepMind's [Gemini Omni prompt
guide](https://deepmind.google/models/gemini-omni/prompt-guide/) and [model
page](https://deepmind.google/models/gemini-omni/). It contains substantial
verbatim prose and example prompts. The source pages and [Google Terms of
Service](https://policies.google.com/terms) do not provide an open
redistribution license for that page content; attribution alone is not a
license.

That exact file is therefore excluded from the release index and ignored while
remaining available in the operator's local workspace. It is not covered by
this repository's MIT license.
