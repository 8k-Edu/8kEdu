# devtools

Development-only tooling. Nothing here runs in production, is imported by the app or the
extension, or ends up in an extension package or a deploy.

The rule for this folder: if production or a packaged extension would break without it, it does
not belong here.

| Path | What |
|---|---|
| `panel/` | runs `extension/src/panel.html` as a plain page with a stand-in for `chrome.*`, so the side panel can be edited and driven in a normal tab (`npm run panel`) |
