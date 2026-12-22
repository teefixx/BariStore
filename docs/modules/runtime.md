# Write a module program

Use a program when the result depends on an app, a user choice or a calculation. For a fixed change, [one installation option](reference.md#configure-installation) is enough.

## Run the example

1. In the project root run `python3 docs/modules/pack.py docs/modules/examples/edition.json Edition.bsm`.
2. Add the file in Modules. Open Notes Edition and tap **guide**. The same command works from Shortcuts or `baristore module org.example.edition guide`.
3. For your own test IPA, change `org.demo.notes` in [edition.json](examples/edition.json) to its original bundle ID and repack into a new file. Remove the old example before importing the same version.
4. Open Advanced for that IPA, enable Notes Edition and review the file change. The signed app gets `edition.txt`. The source IPA stays unchanged.

[Program source](examples/edition.wat) · [Manifest with compiled program](examples/edition.json)

## Connect your own code

Compile a standalone WebAssembly module. For the sample, use `wat2wasm docs/modules/examples/edition.wat -o edition.wasm`. Base64-encode the binary into the manifest's `wasm` field. Declare the output fields your code can request.

```json
{
  "runtime": {"abi":"json-1","outputs":["resources"]},
  "preferences": {"compact":{"title":"Compact mode","default":false}},
  "commands": {"guide":"run"},
  "installOptions": [{"id":"edition","title":"Notes Edition","changes":{}}]
}
```

Export **memory** and **run(i32) → i32**. BariStore writes UTF-8 JSON at offset zero and passes its byte length to run. Read it before replacing it with your UTF-8 JSON response at offset zero. Return the new byte length. Use a JSON parser in production. The tiny example only checks the event's first letter.

| Event | Input | Return |
| --- | --- | --- |
| command | command name and your preferences | `{"message":"Hello"}` |
| install | original bundleID, version, build, selected values, your preferences and options | `{"changes":{"resources":{"edition.txt":"Notes Edition"}}}` |

Example install input

```json
{"event":"install","bundleID":"org.demo.notes","version":"1.0","build":"","values":{"edition":1},"preferences":{"compact":false},"options":{"removeExtensions":false,"increasedMemory":false}}
```

Only enabled choices appear. Each value is a 1-based index. For a command-only program, set `outputs` to `[]`. To handle commands and installations together, declare the installation outputs and handle both events. Messages appear as plain text inside a host dialog. Program output is validated again by BariStore. Two processors cannot own the same output group.

**Limits** — 128 KiB program, 32 KiB input and output each, 1–16 memory pages with an explicit maximum, 1.2 seconds per worker. No imports, start function, tables, network, DOM, file handles, provider sessions or signing identities. A failed worker stops the request. Programs run only on the user's command or selected installation path.

## What an installation can request

| Output | Accepted value |
| --- | --- |
| rename, icon, remove_extensions, increased_memory | [Standard options](reference.md#configure-installation) |
| resources | Up to 16 UTF-8 files totaling 32 KiB. Use simple names such as `theme.json` or `fr.lproj/Localizable.strings`. Allowed extensions are txt, json, csv and strings. Existing resources can be replaced. Executables, links and InfoPlist.strings are excluded. |
| info | UIUserInterfaceStyle (Light, Dark or Automatic) or boolean UIRequiresFullScreen, UIStatusBarHidden, UIFileSharingEnabled, LSSupportsOpeningDocumentsInPlace and UISupportsDocumentBrowser. File sharing can expose the app's documents. |
| entitlements | Increased Memory Limit uses the existing signing flow. Other supported profile flags can be required with true or omitted with false. |
| build | A named complete IPA supplied by the signed module for its own app. |

Supported profile flags under `com.apple.developer.` are `kernel.extended-virtual-addressing`, `game-center`, `networking.wifi-info` and `networking.multicast`. Use the full key. A true request fails if the selected main profile does not already grant it. Never send a profile to the module.

BariStore applies approved changes before signing. On refresh it uses the approved resource, info and profile data only while the same package and its processor remain enabled. Removing a module clears those records. Reinstall to approve changes after a package update.

## Supply a processed IPA

Process your own app in your build system. You can publish a complete build with a library already linked. Put `ownAppsOnly: true` at the top level and sign your module. Add this array to a direct featured listing with a bundleID.

```json
"builds": [
  {"label":"Studio","ipa":"https://example.org/notes/studio.ipa","sha256":"0000000000000000000000000000000000000000000000000000000000000000"}
]
```

Replace the hash with the actual lowercase SHA-256. Users can select a build in the version picker. To choose from code, declare `build` in outputs and return `{"changes":{"build":"Studio"}}`. The review displays the host and digest. After approval BariStore downloads the chosen IPA, checks the digest and original ID, applies local changes and signs it. The program cannot redirect an arbitrary local IPA or upload it. For private builds use the [provider protocol](reference.md#offer-a-private-download).
