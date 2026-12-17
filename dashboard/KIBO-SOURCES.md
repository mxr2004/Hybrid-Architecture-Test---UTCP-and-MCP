# Kibo UI source provenance

`src/components/kibo/status.tsx` and `src/components/kibo/pill.tsx` are unmodified source components from the official Kibo registry:

- https://www.kibo-ui.com/r/status.json
- https://www.kibo-ui.com/r/pill.json

Their corresponding upstream repository sources are `packages/status/index.tsx` and `packages/pill/index.tsx` at commit `3d63cdb15b79d972e3dc38a10997987672f9b263`, https://github.com/shadcnblocks/kibo . The MIT license including copyright and permission notice is reproduced in full in `KIBO-LICENSE.txt` (upstream `license.md`).

The `@/components/ui` primitives and `@/lib/utils` are local compatibility implementations; application CSS supplies styling. Components are bundled locally, with no runtime registry fetching.
