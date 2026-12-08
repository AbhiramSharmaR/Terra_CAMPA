# React Bits effects (vendored)

The JavaScript and CSS in this folder are copied **verbatim** from the React
Bits component documentation bundled in this repository:

| File | Source |
| --- | --- |
| `Particles.jsx`, `Particles.css` | `docs/reactbits/Particles.md` |
| `GridDistortion.jsx`, `GridDistortion.css` | `docs/reactbits/GridDistortion.md` |
| `FaultyTerminal.jsx`, `FaultyTerminal.css` | `docs/reactbits/FaultyTerminal.md` |

Source project: [React Bits](https://reactbits.dev) — components are provided
under the React Bits licence (MIT for the component code). The upstream files
are kept byte-for-byte unchanged; all project-specific behaviour lives in the
typed wrappers next to them.

`scripts/geocam/extract_reactbits.py` regenerates these files from the local
documentation so the vendored copy can be audited against its source.

JavaScript is enabled for this folder only (`tsconfig.fx.json`); the main
TypeScript project keeps `allowJs: false` and relies on the `.d.ts`
declarations for typing.
