# Third-party files

Served from the hub itself, never from a CDN at run time, so the pages work with the
internet down and no page tells another server who looked at it. Checked against jsdelivr's published sha256 when added; a test checks them
against the hashes below on every commit.

| File | Package | Version | License | sha256 (base64) |
|---|---|---|---|---|
| `htmx.min.js` | [htmx.org](https://htmx.org) | 2.0.4 | 0BSD | `4gndpcgjVHnzFm3vx3UOHbzVpcGAi3eS/C5nM3aPtEc=` |
| `sse.js` | [htmx-ext-sse](https://htmx.org/extensions/sse/) | 2.2.2 | 0BSD | `g+ym+gYR/isL8XALQkuIteztOO9Ejvl2Ci6gj7yHVhE=` |

Fonts, in `fonts/`: the Latin subset (letters, numbers and common signs) of the official
Google Fonts files, already cut to the weights the CSS uses, one variable file a family.
Each licence sits beside its font. The SIL Open Font License lets the hub serve and share
the fonts with the app, as long as the licence goes with them and the fonts are not sold on
their own. None of the three has a Reserved Font Name. The app's code stays Apache-2.0.
Added 2026-12-03.

| File | Font | Weights | License | sha256 (base64) |
|---|---|---|---|---|
| `fonts/space-grotesk.woff2` | [Space Grotesk](https://github.com/floriankarsten/space-grotesk) v22 | 600 to 700 | OFL-1.1 (`fonts/space-grotesk.OFL.txt`) | `3i7AxVps0t2JHfv776ny9WjEnKUnzIi+zkjOGQYvvKg=` |
| `fonts/inter.woff2` | [Inter](https://github.com/rsms/inter) v20 | 400 to 700 | OFL-1.1 (`fonts/inter.OFL.txt`) | `NtkSOWlBKomul/MTBkUOXwBrJ7bIXbclJrBlnJ0Cylk=` |
| `fonts/jetbrains-mono.woff2` | [JetBrains Mono](https://github.com/JetBrains/JetBrainsMono) v24 | 400 | OFL-1.1 (`fonts/jetbrains-mono.OFL.txt`) | `09zczaujFkPe/iMXlCFV1K8+4DlR0FitvovAKxPmGwo=` |
