# Build a BariStore module

A `.bsm` file can add one feature or combine several. You can build a translation, an installer for a companion app or a store with its own sign-in. You don’t need to supply an app.

[Try the first example](#make-your-first-module) · [All fields](reference.md) · [Permissions](#before-you-install)

## What would you like to build?

| Goal | Start here |
| --- | --- |
| My own store | [List apps](reference.md#list-apps-in-the-catalog) and [require sign-in for downloads](reference.md#offer-a-private-download). Listings stay public. |
| A container or debugger companion | [Add Install to or Install with](reference.md#add-a-destination) and [group apps in My Apps](examples/collection.json). Your app receives the IPA link and handles the next step. |
| Pairing or certificate setup | [Ask BariStore for a transfer](reference.md#exchange-data-with-a-cooperating-app). No signing option is required. |
| Options for specific apps | [Match the original ID](reference.md#configure-installation) or use `ownAppsOnly` for your own offers. |
| Changes inside an app | [Add files, Info.plist keys or libraries](runtime.md#what-an-installation-can-request), or [process the IPA with your own program](runtime.md#change-an-ipa) and show its progress. |
| Apps with their own signature | [Install them as they are signed](runtime.md#install-an-app-as-it-is-signed) and list them in My Apps. |
| Apps on an Apple TV, iPhone or iPad | [Pair other devices on the same Wi-Fi](runtime.md#work-with-other-devices), install there and refresh. |
| Custom logic and settings | [Run WebAssembly](runtime.md) on a command or during installation. |
| Buttons on your apps | [Open the app by its link, or run your code for it](runtime.md#add-buttons-to-your-apps), its documents included. |
| A simpler add-on | [News and folders](examples/collection.json), [names](examples/rename.json), [translations](examples/italiano.json) or [Shortcuts](reference.md#links-and-shortcuts). |

## Make your first module

This example adds a name switch to **Advanced**. You can try it without installing an app.

### 1. Create a file

Save this as **module.json** in a new folder.

```json
{
  "apiVersion": 1,
  "id": "org.example.work",
  "name": "Work",
  "author": "Your name",
  "version": "1.0.0",
  "installOptions": [
    {
      "id": "label",
      "title": "Use work name",
      "changes": {"rename": "Work Notes"}
    }
  ]
}
```

Replace `Work Notes` with the name you want. Choose your own unique ID before sharing.

### 2. Package it

Compress **module.json** by itself into a ZIP. Rename the ZIP to **Work.bsm**.

<details>
<summary>Prefer a command?</summary>

From the BariStore source folder, put `module.json` beside the README and run

```sh
python3 docs/modules/pack.py module.json Work.bsm
```

</details>

### 3. Try it

1. In BariStore, open **Options → Modules → Add module → From Files**.
2. Pick **Work.bsm**. Review the permissions. Your own example is unsigned.
3. Open an app and turn on **Advanced → Work → Use work name**.
4. Tap **Install**. Choose a signer if asked. Check the proposed name and tap **Cancel** to finish the test.

**Missing the option?** Check that both module switches are on. If the file is rejected, open the ZIP and check that `module.json` is at the top level.

[Sign, publish and update your module](reference.md#sign-update-and-publish)

## Before you install

1. Check the publisher and permissions. Unsigned modules need manual updates. A signature alone cannot tell you whether an app is safe.
2. Review the changes. A module whose program works on the IPA can change everything inside the apps you choose it for: use one only from a publisher you trust. Modules cannot read your Apple ID, pairing record or private keys.
3. A module that works with other devices asks first. BariStore connects only to the devices you pair, on your Wi-Fi. **Module settings → Other devices** turns it off.
4. Check the receiving app. Approve each certificate or pairing transfer separately. The recipient gets a real copy. **Permissions → Revoke access** stops future requests. It cannot retrieve files already shared.

Use **Options → Modules → Enable modules** to pause everything without losing your settings.

For a store, use [protected downloads](reference.md#offer-a-private-download). The listing stays public. Your site can offer a Return to BariStore link. The user taps Download and BariStore verifies approval over HTTPS. The link carries no login data.

For a companion app, implement the [install handoff](reference.md#add-a-destination). BariStore can open the receiver's install URL after approval. A debugger companion can accept an IPA link this way. The interface does not provide an interactive debugging session or a general two-way message channel.
