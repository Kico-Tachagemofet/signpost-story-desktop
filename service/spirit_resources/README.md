# Reviewed spirit resources

`tools/` contains the original Lite manual, prayer-container and channel-gate
modules from Kico's local Spirit Tool, copied for the explicitly authorized
local integration. The wrapper records adaptations; these modules retain their
source text. No private profile, talisman, prayer, word-card pool or session log
is bundled here. Private profile files are selected by local configuration.

`method/` is the complete runtime content of Kico's self-contained
[Symbol Anchor Check](https://github.com/Kico-Tachagemofet/symbol-anchor-check)
v4.3, including data, addons, references, source notes and the meaning-reader
license. Upstream tests and repository metadata are not runtime dependencies.

When a local `meanings/` directory is present, it provides the runtime content
of [Kico 大阿卡纳牌意](https://github.com/Kico-Tachagemofet/kico-tarot-meanings)
v1.0.0 (content © 2026 Kico, CC BY-NC-SA 4.0; reader code MIT; see its
`LICENSE-CONTENT` and `LICENSE-CODE`). No content changes are made to copied
method or meaning files. The public desktop edition does not pre-bundle
`meanings/` and defaults to `meanings_enabled=False`; users can install it on
demand in Settings from `Kico-Tachagemofet/kico-tarot-meanings` or a local
directory.

The application validates a downloaded package before activation. Runtime Python
modules must match this reviewed bundle after CRLF/LF normalization (Python reads
both as the same source); all other bytes must match. Method prose and data can
update independently. An unsupported executable version leaves the previous
package active and asks for an application compatibility update.
