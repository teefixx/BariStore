# Module reference

[Quick start](README.md) · [Installation options](#configure-installation) · [Publish](#sign-update-and-publish)

## Choose features

An app listing is optional. A news feed, a language pack or one install option can be a complete module. The required fields are `apiVersion` (1), `id`, `name`, `author` and `version` (three decimal components). IDs use lower-case ASCII letters, digits, periods and hyphens. The ID `manager.json` is reserved. Start with a letter and include a period or hyphen between components. Keep names to 80 characters. Permission prompts are derived from the actual fields.

There is no limit on how many apps, news items, options, buttons or files a module has. Only sizes are limited: `module.json` to 4 MiB, the whole package to 64 MiB. BariStore before 1.6.8 took at most 24 apps, 512 KiB of `module.json` and 12 MiB in all. It calls anything larger not valid or too big, so set `minBariStore` to `1.6.8` if you go past those.

| Optional field | Example or behavior |
| --- | --- |
| icon | A single Base64 PNG without a data URL prefix, up to 256 KiB and 1024 × 1024. Used for the module and its actions. |
| sources | An array of up to 500 public HTTPS source URLs, as many as BariStore imports at once. The Sources action asks before using BariStore's normal importer. |
| featured | Catalog bundle IDs or direct IPA listings, as many as you like. See the catalog example below. |
| minBariStore | The oldest BariStore that can use the module, such as `1.6.6`. Set it when you use anything newer than your users may have: the user is told which version is needed. BariStore before 1.6.6 only says that the module is not valid. |
| assets | Files packed beside the manifest: a dictionary from a name to its lowercase SHA-256. Put them in an `assets` folder beside the JSON file and `pack.py` adds and checks them. |
| appActions | [Buttons on your own apps](runtime.md#add-buttons-to-your-apps) in My Apps. |
| devices | `tv`, `mobile` or both: [other devices](runtime.md#work-with-other-devices) the user can pair for this module. |
| folder | `true` for the apps this module installed, shown as "Apps from …" in My Apps. Or a list of original bundle IDs. A custom ID or team suffix applied by BariStore does not change the match. The host builds the My Apps view. |
| news | An array of objects with a plain title and body, and optionally a `date` (YYYY-MM-DD) and an https `url`. The module's News entry lists them. |
| language | A name and strings dictionary. See [the Italian example](examples/italiano.json) for the complete navigation allowlist. Select the pack under Language. Account, permission and signing text stays under host control. |
| commands | A dictionary from a simple lower-case command name to settings, sources, featured, folder, news or requests. For a custom command, map its name to `run` and declare `runtime`. See [the guide command](examples/edition.json). |
| settings | Boolean switches for declared features such as news, folder or processor. Installation choices stay on the app page. |
| ownAppsOnly | Set to `true` to show install controls and alternative installers only for your direct `featured` offers with a `bundleID`. Local files and other catalogs do not qualify, even for the same ID. You can also use `targets` to narrow this list. Requires BariStore 1.6.0 or later. |
| targets | An optional list of original IPA bundle IDs. It limits the installation controls and alternative installer to matching apps. |
| installOptions | App-specific switches or pickers, each with its own title and default. |
| processor | A fixed request for rename (string), icon (true to use the module PNG), increased_memory or remove_extensions (booleans). |
| renameChoices | A list of names including the default rename value. The user can choose one in Advanced. |
| conflicts | A list of incompatible module IDs. Listing on either side is enough. |
| wasm | Base64 WebAssembly, or the name of an asset. Use it for a [program](runtime.md) with `runtime` or a simple [eligibility check](#configure-installation) without it. |
| runtime | Set `abi` to `json-1` and declare the [output fields](runtime.md#what-an-installation-can-request) in `outputs`. A command-only program can use `[]`. `access` and `handles` are for [programs that work on the IPA or with devices](runtime.md). Requires `wasm`. |
| preferences | The module's settings. Each has a title and a default: true or false for a switch, a text for a line of text, or one of its `choices` (two texts or more). Your program receives the chosen values. Requires `runtime`. See [an example](runtime.md). |
| destination | An alternative installer. See below. |
| requests | A list containing apps, pairing or certificate. See below. |
| updateURL | A direct public HTTPS URL to the next .bsm package, not a release page. |

## List apps in the catalog

Use a `featured` entry like the following in your manifest.

```json
{
  "featured": [
    {"bundleID":"org.example.puzzle","name":"Puzzle","category":"games","version":"1.0","ipa":"https://example.org/puzzle.ipa"}
  ]
}
```

The app joins its regular Featured category, search and All apps. Its detail page shows the module name. Sources → Module sources lists the provider separately from ordinary sources. Disabling it hides its listings. Supported categories are `games`, `entertainment`, `stores`, `utilities`, `developer`, `photo-video`, `social`, `lifestyle` and `other`. Each direct bundle ID must be unique within the module. The host checks the downloaded IPA's identifier before signing.

A string entry references a matching app in an existing source and retains that source's attribution. A direct listing can also have `icon`, `description`, `screenshots` (addresses, the first 12 are shown), `size` in bytes, `date`, `minOS` and `notes`. Set `"platform": "tv"` for an Apple TV app: it is offered for a paired Apple TV and cannot be installed on this device. BariStore looks into the IPA as well, so an app for another kind of device, or for a newer system, is refused with the reason before it is signed.

If your module changes the app or its install and another module or a source offers it too, the user is asked where to install it from. A copy that already came from you is not asked about again.

Legacy entries with only a name and IPA URL use the normal Add IPA flow. Use a bundle ID for a full catalog page.

## Add a destination

Use `destination` to send an IPA link to a container or companion app. Add `folder` for a My Apps group, and `requests` for [user-approved transfers](#exchange-data-with-a-cooperating-app). Each works independently. Protected downloads stay inside BariStore.

```json
{
  "destination": {
    "mode": "with",
    "scheme": "examplecontainer",
    "all": ["org.example.container"],
    "any": ["org.example.helper", "org.example.helper2"],
    "absent": ["org.example.conflict"]
  }
}
```

Use mode `to` or `with`. Omit unneeded conditions. All entries in all, one in any if supplied, and none in absent must be installed. The receiving app must support `examplecontainer://install?url=…`. After approval the host sends the encoded download address or a temporary local URL for a picked IPA. Any app registering the scheme might receive it. Only use a trusted target. Never put credentials in this URL. The host revokes the temporary share after completion, cancellation or timeout. No installation result from the receiving app is assumed.

## Configure installation

Use `installOptions` to define a switch or a picker without adding anything to the catalog. The following example only appears on the app with the original ID `org.example.notes`.

```json
{
  "targets": ["org.example.notes"],
  "installOptions": [
    {
      "id": "edition",
      "title": "Notebook edition",
      "default": 1,
      "choices": [
        {"label":"Personal","changes":{"rename":"Notes Plus"}},
        {"label":"Work","changes":{"rename":"Work Notes"}}
      ]
    },
    {
      "id": "large",
      "title": "Large notebooks",
      "default": false,
      "changes": {"entitlements":{"com.apple.developer.kernel.increased-memory-limit":true}}
    }
  ]
}
```

For a switch use `changes` and a boolean default. For a picker use two or more `choices` with a label and changes per choice. Zero means Off, 1 selects the first choice. Omitting the default starts off. The user can change either kind of control under Advanced before approving the installation. On your own app a default-on option is applied unless they turn it off. Pick a unique lowercase option ID starting with a letter. Digits and underscores are allowed. An option of a module with `ownAppsOnly` can be `"required": true`: it is a part of your app, on from the start and shown without Off. It needs a default, and your `settings` cannot hold `processor`. The user sees it on the app's page, in Permissions and in the review. [An example](examples/archive.json). Option-level `targets` can further narrow the package's target list. Both lists use exact original IDs. The host rechecks the actual IPA before it applies any changes, independently of the custom signing ID.

Standard changes are `rename`, `icon`, `remove_extensions` and `increased_memory`. The `entitlements` form above requests the same memory capability. See [program outputs](runtime.md#what-an-installation-can-request) for files, libraries, Info.plist, build selection and other profile flags. Modules cannot add unapproved entitlements or obtain a signing key. A request is not a guarantee that Apple will grant the capability.

BariStore owns the review sheet, signing and installation. Even a default-on change requires explicit review. The module has no access to profiles, signing material, logs or other module data. A conflict in even one field blocks the combination. A revision change invalidates a pending approval. Accepted options belong to the installed app for later re-signing. The module itself does not rerun on refresh.

Use the [JSON runtime](runtime.md) for custom programs. Without a runtime declaration, the original integer decision function remains available. Export `accept(i32) -> i32`. Input bit 0 means Remove Extensions, bit 1 means Increased Memory Limit. Returning 1 allows the declared patch. Other results, a trap or a timeout stop it. Only type, function, export and code sections are allowed. No memory, imports, DOM or host callbacks. The code must fit 4 MiB. BariStore runs it in a disposable worker and ends it after 10 seconds. [The example](examples/sandbox.json) accepts every input. Its WebAssembly text is `(module (func (export "accept") (param i32) (result i32) i32.const 1))`. WebKit support on an actual device is still unverified.

## Exchange data with a cooperating app

Use `"requests": ["pairing", "certificate"]` on its own or alongside `destination` and `folder`. Open Options → Modules → your module → App access. Select a file, choose the installed recipient and confirm Share. No processor or Advanced selection is needed.

Declare a request and let the user choose a target installed by BariStore. The module receives no return data. The host checks the target on the paired device and writes one fixed file under its Documents directory. If the device refuses access the request fails. The receiving app is responsible for importing and deleting the delivered file.

* `apps` sends names and IDs for the intersection of the module folder and BariStore's installed records as BariStore-Apps.json. The user chooses Share or Cancel for every transfer. To block future requests open Module settings → Permissions → Revoke access. To re-enable requests turn on App access.
* `pairing` sends BariStore-Pairing.plist after a one-time prompt. The receiving app gains sensitive device access.
* `certificate` sends BariStore-Certificate.p12 for the matching signing certificate after a one-time prompt. The password is displayed to the user. Never request it in a module. A missing or mismatched certificate stops the transfer.

This contract sends data to a selected app. It does not grant a general incoming API to any caller with a custom URL scheme. The module cannot choose the output path or an upload endpoint. The built-in SideStore and AltStore integrations have their own prompts. Each transfer requires a fresh confirmation.

## Links and Shortcuts

```sh
baristore module add https://example.org/labels.bsm
baristore module list
baristore module org.example.labels configure
baristore --safe-mode
```

Shortcuts lists declared commands. They open host UI and use the same permission checks. A Shortcut skips Review actions where the user turned on Run without asking for the module; a link never does. For links use the [link maker](../links.html). A direct example is `ashell://baristore%20module%20add%20https%3A%2F%2Fexample.org%2Flabels.bsm`.

An action link uses `baristore open action.<base64url>` with an unpadded UTF-8 JSON array. The encoded part has a limit of 4096 characters. Each step contains one key. Include up to 12 steps, with an optional final app or ipa. A module is optional.

```json
[{"module":"https://example.org/labels.bsm"},{"source":"https://example.org/apps.json"},{"app":"org.example.notes"}]
```

Review the sequence before continuing. Each package has its own prompts. A cancellation or failure stops later steps. Completed imports remain. A final app opens the normal install page. No link can approve a processor or grant access.

## Sign, update and publish

Generate a dedicated signing key outside the project and keep it private. Never reuse an Apple key. With OpenSSL and Python cryptography installed on a development computer, use these commands.

```sh
openssl genpkey -algorithm Ed25519 -aes-256-cbc -out /secure/path/module.pem
python3 docs/modules/pack.py my.json Example.bsm --key /secure/path/module.pem
```

The optional signature.json contains Base64 key and signature fields. Sign the exact bytes of module.json. Publish the SHA-256 fingerprint of your public key independently. A new key cannot replace an installed package. A signature establishes continuity, not author identity or quality. Publish a higher version at the declared updateURL. Updates checks the package without executing it. Unsigned packages always require manual review. Update All accepts only a verified same-key package whose only changes are the version or the contents of an existing news section. Other updates require review.

A repository serves `{"schema":1,"modules":[{"id":"org.example.labels","name":"Labels","url":"https://example.org/Labels.bsm","sha256":"…"}]}`. Supply the full lowercase SHA-256 of the archive. Each entry is checked again when downloaded. Users can add a repository by URL. Submit a module through [Community Modules](https://github.com/barismd/BariStore-Modules).

Removing a module deletes its package, preferences, permissions and paired devices. Installed apps, applied app options, explicitly imported sources and files already delivered to another app are independent user data. Remove those separately if necessary.

## Offer a private download

Use a signed module. Each protected release needs its own HTTPS endpoint. The listing is visible to everyone. Your server decides who can download the IPA.

```json
{
  "name": "Field Notes",
  "bundleID": "org.example.notes",
  "version": "1.0",
  "ipa": "https://example.org/releases/notes/1",
  "account": true,
  "sha256": "0000000000000000000000000000000000000000000000000000000000000000"
}
```

Put this object in `featured`. Replace the placeholder hash with the lowercase SHA-256 of your finished IPA. Use a plain path without query parameters. Never include account information or credentials in the module.

1. BariStore asks before opening your endpoint with `?challenge=<hex>` in the browser. Sign the user in on your site, for example with an email link. Show the app and version. Require explicit confirmation and check access before granting the download. Do not approve on GET.
2. Store the challenge against that account and release for at most ten minutes. Prevent cross-site request forgery, avoid third-party scripts, suppress referrer leakage and never log the challenge or verifier. After approval, offer a **Return to BariStore** button linking to `ashell://baristore` (or `ashellmini://baristore` or `ashellplus://baristore` for the matching app). The plain command brings the running store forward. Ask the user to return manually if the browser blocks the link. They tap **Download** in the existing prompt. A link cannot restore an expired or terminated request. Never put a token, verifier or login result in the link.
3. The same path receives a JSON POST with one field, `verifier`. Hash its ASCII value using SHA-256. Atomically consume the matching approved challenge for this exact release. Deny expired, reused or unmatched requests with HTTP 403.
4. Respond with HTTP 200, Content-Length and the exact IPA bytes (up to 16 GiB). No redirects, chunked transfer or compression. BariStore checks the hash, ZIP and original bundle ID before signing.

BariStore never receives the browser session. A normal download needs a new approval. If the user chooses **Sign in and remember**, the POST also contains `"remember":true`. Your server may return a read-only, revocable download grant in the `BariStore-Session` header (32–256 URL-safe letters, digits, underscores or hyphens). Never return a password or a general account token. Issue a separate grant per user, module and provider, with an expiry of at most 30 days.

For later downloads BariStore asks before sending the grant as an Authorization Bearer header with JSON `{}` to the same hostname over HTTPS. Check the requested release on every download. Redirects are refused. A 401 or 403 clears the grant. BariStore keeps one grant per module in a private local file bound to its publisher and host. **Disconnect provider** clears the local grant. It does not log out of the browser or invalidate a remote session. Support revocation on your site.

Private builds use the same host and protocol. External installers are unavailable for protected releases. If a pinned IPA is cleared, install it again from the provider. The catalog listing itself is public.
