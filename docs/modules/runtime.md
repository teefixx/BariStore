# Write a module program

Use a program when the result depends on an app, a user choice or a calculation. For a fixed change, [one installation option](reference.md#configure-installation) is enough.

There are two kinds, and `runtime.access` tells them apart.

| | Without `access` | With `"access"`: `ipa`, `devices`, `documents` |
| --- | --- | --- |
| Runs | While the user reviews the install, or on a command | Inside the install or the command, with its progress on screen |
| Can do | Calculate and answer with changes | Read and change every file of the app, show its progress, ask the user, work with paired devices |
| Imports | None | `baristore.call` and `baristore.take` |
| Limits | 4 MiB program, 64 MiB memory, 10 seconds | 16 MiB program, [memory as the device has it](#memory-and-time), as long as it needs |

Neither kind has a network, sockets, the page, files of BariStore or a signing key. Everything goes through BariStore, which checks each request.

## Change an IPA

[workshop.wat](examples/workshop.wat) adds a file to an app, sets an Info.plist key, reports its progress and renames the app. [Its manifest](examples/workshop.json) declares the access:

```json
{
  "minBariStore": "1.6.6",
  "targets": ["org.demo.notes"],
  "assets": {"welcome.txt": "<sha256>"},
  "wasm": "<base64 or the name of an asset>",
  "runtime": {"abi": "json-1", "access": ["ipa", "documents"], "outputs": ["rename"], "handles": ["rename"]},
  "installOptions": [{"id": "workshop", "title": "Add the notebook", "changes": {}}]
}
```

Try it with `python3 docs/modules/pack.py docs/modules/examples/workshop.json Workshop.bsm`, then change `org.demo.notes` to the original bundle ID of your own test IPA and turn the option on under Advanced.

The program works on a copy. What it changed is written as one new IPA after it ended well, then signed and installed. If it stops, traps, is cancelled or fails, nothing is installed and the original stays as it was. On a refresh the changed IPA is signed again without running the program. An update of the app runs it again with the same choices while the module is unchanged. Otherwise BariStore asks the user to install the app again.

### The two calls

```
(import "baristore" "call" (func (param i32 i32 i32 i32) (result i32)))
(import "baristore" "take" (func (param i32 i32) (result i32)))
```

`call(request, size, data, dataSize)` sends one JSON request, with bytes beside it for `write` (otherwise 0, 0). It returns the size of the answer. A negative number means the request was refused: its absolute value is the size of the reason. `take(pointer, capacity)` copies the next part of the answer into memory and returns how much it copied. Call it until it returns 0, or ignore the answer.

Export **memory** (one, with a maximum) and **run(i32) → i32**. BariStore writes the input as JSON at offset zero and passes its size. Return the size of your JSON result, also at offset zero. A refused request is not the end: the program may go on. A trap ends it.

### Requests

| Request | Answer |
| --- | --- |
| `{"op":"stage","text":"Adding files","percent":40}` | Shown on the task's square at once. `percent` is optional. |
| `{"op":"ask","text":"Which theme?","options":["Light","Dark"]}` | `{"index":0}`. Up to 200 options. The user can also cancel the task. |
| `{"op":"files","path":"Frameworks"}` | `{"files":[{"path","size"}]}`. Without `path` the whole app. |
| `{"op":"bundles"}` | `{"bundles":[{"path","id","executable"}]}`: the app (`""`), its extensions and frameworks. |
| `{"op":"read","path":"Theme.json","at":0,"length":65536}` | The bytes, at most 4 MiB at a time. `asset` instead of `path` reads one of the module's own files. |
| `{"op":"write","path":"Theme.json"}` with bytes | Replaces or adds a file. With `at` the bytes go there, so a large file is written in pieces of up to 4 MiB. With `asset` that file of the module is written. |
| `{"op":"remove","path":"Watch"}` | A file or a whole folder. The main executable and Info.plist stay. |
| `{"op":"info"}` | Info.plist as JSON. With `set` its keys are changed, `null` removes one. `bundle` names another bundle than the app. |
| `{"op":"load","path":"Frameworks/Kit.dylib"}` | The app loads this arm64 library when it starts. `weak: true` lets the app start without it, `bundle` names an extension. |

Paths are the app's own, such as `Frameworks/Kit.dylib`, and cannot leave it. Binary values of Info.plist are `{"$data":"<base64>"}`. The bundle identifier and executable of existing bundles stay, because BariStore signs by them. To add an extension, first use `info` with `bundle` and `set` naming its identifier and executable, then write its files. Everything the app contains is signed by BariStore afterwards.

The input is `{"event":"process","bundleID","version","build","values","preferences","ios"}`. Return `{"changes":{}}` or signing choices declared in `outputs`: `rename`, `icon`, `remove_extensions`, `increased_memory` and `entitlements`.

### Take over a step

`handles` lists what the module does itself: `rename`, `icon` or `remove_extensions`. The matching control disappears from Advanced and BariStore leaves that step out, so the two cannot undo each other. Checks that protect the user (identifiers, paths, signing, the device's compatibility) cannot be taken over.

### Several modules

Modules run one after another, each on what the one before left. A file, an Info.plist key or an option belongs to the first module that changed it. If a second one wants something else there, the install stops before anything is installed. Libraries add up.

## Memory and time

BariStore looks after the memory, so a program cannot take the phone down with it.

* A program with access gets an eighth of the device's memory: at least 256 MiB, at most 768 MiB on an iPhone and 1 GiB on an iPad. BariStore puts this in place of the maximum your memory declares when that is higher. Past it `memory.grow` returns -1, as anywhere else where memory runs out: handle it. A program that starts with more than the device gives is not run, and the user is told so.
* Work in pieces. `read` and `write` take 4 MiB at a time, so an IPA of any size fits in a few megabytes. Declare a small memory at first and grow it in large steps.
* A program that asks for nothing for three minutes is stopped. Call `stage` during long calculations.
* The program exists only while its task runs. Finished, failed, cancelled or timed out, its worker is ended and its memory given back at once. One that keeps calculating without asking for anything is ended together with the page, which BariStore then opens again. Nothing runs in the background and nothing stays in memory between runs.
* If the program takes so much that iOS closes the page, the task ends, nothing is installed and the user reads that the device may not have the memory for it.

Before 1.6.8 a program had 4 MiB and at most 1024 pages (64 MiB), and was stopped after 60 seconds of silence. BariStore refuses a module that asks for more there: set `minBariStore` to `1.6.8`. You do not need Asyncify, since `call` answers before it returns. Build for size.

## Install an app as it is signed

`{"changes":{"keep_signature":true}}` installs an IPA with the signature it has. BariStore does not sign it, needs no Apple ID for it and does not refresh it. It cannot be combined with changes to the app. [archive.json](examples/archive.json) is a store that does this and lists its apps in My Apps.

iOS still decides. It opens an ad hoc or enterprise app only while its profile is valid for the device, and an App Store IPA only with its own licence for the Apple ID on the device. BariStore looks at the signature, the date, the device list and whether the licence file is there before it sends the app. It does not remove or replace App Store protection.

## Work with other devices

A module with `"devices": ["tv","mobile"]` gets **Paired devices** in its settings, a row for each device in My Apps ("Ada's iPad", "Living Room") and **Other Installs → Install on …** on app pages. No program is needed for that. Pairing, signing, installing, the list of installed apps, Refresh and Delete are BariStore's.

* The user is asked before the module may use other devices and can turn it off again in its settings. Removing the module removes the pairings.
* The user pairs each device on that device. `tv` is an Apple TV on **Settings → Remotes and Devices → Remote App and Devices**, `mobile` an iPhone or iPad on **Settings → Privacy & Security → Developer Mode**.
* BariStore connects only to paired devices on the same Wi-Fi. If the address changed, it looks for the device again and lets it prove its identity before anything is sent. Nothing starts by itself: the user does, or their Shortcut (`baristore refresh ID`, below).
* A module never gets an address, a socket or a pairing record.
* Each app is checked for the device: Apple TV apps go to an Apple TV only, iPhone and iPad apps not to an Apple TV, and the system version must fit.

A program with `"access": ["devices"]` can also use these requests, from a command or during an install. [sideload.wat](examples/sideload.wat) refreshes every device.

| Request | Answer |
| --- | --- |
| `{"op":"devices"}` | `{"devices":[{"id","name","kind","apps":[{"bundleID","name","version","expires"}]}]}`, only this module's devices |
| `{"op":"device_refresh","device":"<id>"}` | `{"message"}` |
| `{"op":"device_install","device":"<id>","ipa":"https://…"}` | The user confirms, then `{"message"}` |
| `{"op":"device_remove","device":"<id>","bundleID":"…"}` | The user confirms, then `{"message"}` |

A command returns `{"message":"Done"}`, shown as plain text. Its input is `{"event":"command","command","preferences"}`. Commands with access need BariStore's page open.

To refresh your module's devices from a Shortcut, use `baristore refresh ID` instead: BariStore does it itself, with no page and none of your program, also while the device is locked. The user first turns on **Run without asking** in the module's settings.

## Add buttons to your apps

`appActions` puts buttons on the page and in the menu of the apps your module installed or changed, never on others.

```json
"appActions": [
  {"id": "open", "title": "Open the notebook", "open": "demonotes://notebook"},
  {"id": "note", "title": "Write a first note", "targets": ["org.demo.notes"]}
]
```

- With `open` the button opens the app by its own URL scheme. The app must declare the scheme in its Info.plist: BariStore checks this, so the link cannot go to another app. The address is fixed, up to 2000 characters.
- Without `open` it runs your program, which needs `access`. Its input is `{"event":"action","action":"note","preferences","app"}`. `app` has `bundleID`, `originalID`, `name`, `version`, `expires` (0 when it does not expire) and `device`. Answer with `{"message":"…"}`.
- On an app of a paired device only the program's buttons are shown, and `device` has that device's id.

With `"access": ["documents"]` a button's program can use these requests for the app it was pressed on. The user is asked once for each module and can turn it off in its settings.

| Request | Answer |
| --- | --- |
| `{"op":"documents","path":"Notebook"}` | `{"names":[…]}`. Without `path`, the Documents folder itself |
| `{"op":"document_read","path","at","length"}` | The file's bytes. With `at` and `length` a part of it: a file over 4 MB is read in pieces of up to 4 MB. 1 GB in one run |
| `{"op":"document_write","path"}` with bytes | Writes the file. Its folders are made. With `at` the bytes go there, so a file over 4 MB is written in pieces |
| `{"op":"document_remove","path"}` | Removes a file or an empty folder |

iOS opens the documents of an app signed for development. An app installed as it is signed must share its documents itself (`UIFileSharingEnabled`), otherwise the request fails and your program is told why.

## When the page is loaded again

iOS reloads BariStore's page when the user comes back to a-Shell. The program then starts again from the untouched app. Answers of `ask`, `devices`, `device_install`, `device_refresh` and `device_remove` it already had are given again without asking or doing anything twice, as long as the program makes the same requests in the same order. Do not base their order on random values.

## A program without access

Use this for a decision or a small text file. [edition.wat](examples/edition.wat) with [its manifest](examples/edition.json) is one.

```json
{
  "runtime": {"abi":"json-1","outputs":["resources"]},
  "preferences": {"compact":{"title":"Compact mode","default":false}},
  "commands": {"guide":"run"},
  "installOptions": [{"id":"edition","title":"Notes Edition","changes":{}}]
}
```

| Event | Input | Return |
| --- | --- | --- |
| command | command name and your preferences | `{"message":"Hello"}` |
| install | original bundleID, version, build, selected values, your preferences and options | `{"changes":{"resources":{"edition.txt":"Notes Edition"}}}` |

```json
{"event":"install","bundleID":"org.demo.notes","version":"1.0","build":"","values":{"edition":1},"preferences":{"compact":false},"options":{"removeExtensions":false,"increasedMemory":false}}
```

Only enabled choices appear. Each value is a 1-based index. Input and output are at most 1 MiB each, the memory has an explicit maximum and gets up to 1024 pages (64 MiB), and there are no imports. For a command-only program, set `outputs` to `[]`.

## What an installation can request

| Output | Accepted value |
| --- | --- |
| rename, icon, remove_extensions, increased_memory | [Standard options](reference.md#configure-installation) |
| resources | Files by their path in the app: a text, or `{"asset":"name"}` for one of the module's own files. Existing files can be replaced. |
| info | Info.plist keys and their values, `null` to remove one. The bundle's identifier and executable stay. |
| libraries | Names of assets that are arm64 dylibs. They go to Frameworks and the app loads them. |
| entitlements | Increased Memory Limit uses the existing signing flow. Other supported profile flags can be required with true or omitted with false. |
| keep_signature | `true`: [installed as it is signed](#install-an-app-as-it-is-signed). |
| build | A named complete IPA supplied by the signed module for its own app. |

A program with `ipa` access writes files itself, so it returns only the signing choices. Supported profile flags under `com.apple.developer.` are `kernel.extended-virtual-addressing`, `game-center`, `networking.wifi-info` and `networking.multicast`. Use the full key. A true request fails if the selected main profile does not already grant it.

The user reviews the changes before the install. For a program with `ipa` access the review says that it can change everything inside the app.

## Supply a processed IPA

Process your own app in your build system. Put `ownAppsOnly: true` at the top level and sign your module. Add this array to a direct featured listing with a bundleID.

```json
"builds": [
  {"label":"Studio","ipa":"https://example.org/notes/studio.ipa","sha256":"0000000000000000000000000000000000000000000000000000000000000000"}
]
```

Replace the hash with the actual lowercase SHA-256. Users can select a build in the version picker. To choose from code, declare `build` in outputs of a program without access and return `{"changes":{"build":"Studio"}}`. The review displays the host and digest. For private builds use the [provider protocol](reference.md#offer-a-private-download).
