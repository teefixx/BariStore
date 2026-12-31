<p align="center"><img src="baristore/logo.png" width="112" alt="BariStore"></p>

<h1 align="center">BariStore</h1>

<p align="center"><b>An app store for iPhone and iPad that needs no computer.</b><br>
Install, refresh and update sideloaded apps with a free Apple ID.</p>

<p align="center"><a href="https://barismd.github.io/BariStore/">Website</a> ·
<a href="#install">Install</a> ·
<a href="docs/shortcut.md">Shortcuts</a> ·
<a href="https://barismd.github.io/BariStore/docs.html">Documents</a></p>

<p align="center"><a href="https://buymeacoffee.com/barismd"><img src="https://img.shields.io/badge/Buy%20me%20a%20coffee-FFDD00?style=for-the-badge&logo=buymeacoffee&logoColor=black" height="34" alt="Buy me a coffee"></a>
<a href="https://github.com/sponsors/barismd"><img src="https://img.shields.io/badge/Sponsor-EA4AAA?style=for-the-badge&logo=githubsponsors&logoColor=white" height="34" alt="Sponsor on GitHub"></a><br>
<sub>BariStore is free. If it helps you, you can support it here.</sub></p>

<p align="center">
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/dark/featured.jpg"><img src="docs/readme/featured.jpg" width="24%" alt="Apps from your sources"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/dark/lc-apps.jpg"><img src="docs/readme/lc-apps.jpg" width="24%" alt="LiveContainer's apps with JIT, in one tap"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/dark/lc-app.jpg"><img src="docs/readme/lc-app.jpg" width="24%" alt="A JIT script and a Shortcut for each"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/dark/scripts.jpg"><img src="docs/readme/scripts.jpg" width="24%" alt="Import StikDebug's scripts"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/dark/app.jpg"><img src="docs/readme/app.jpg" width="24%" alt="Install, or send to LiveContainer"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/dark/signer.jpg"><img src="docs/readme/signer.jpg" width="24%" alt="An Apple ID or a certificate"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/dark/my-apps.jpg"><img src="docs/readme/my-apps.jpg" width="24%" alt="Refresh all in seconds"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/dark/news.jpg"><img src="docs/readme/news.jpg" width="24%" alt="News from your sources"></picture>
</p>

## Install

On an iPhone or iPad with iOS 17.4 or newer (below iOS 27, pairing needs a file made once on a computer:
[how](docs/pairing.md#below-ios-27-a-file-from-a-computer)):

1. Get [a-Shell](https://apps.apple.com/app/id1473805438) or
   [a-Shell mini](https://apps.apple.com/app/id1543537943), and
   [Clash Mi](https://apps.apple.com/app/id6744321968), from the App Store.
2. Make Clash Mi a loopback VPN: on the [website](https://barismd.github.io/BariStore/#loopback), tap
   **Add to Clash Mi**, then **Add**; choose it and connect.
   <details><summary>Add manually</summary>

   In Clash Mi, **Add Profile Link**:

   ```
   https://barismd.github.io/BariStore/loopback.yaml
   ```

   LocalDevVPN, or another loopback VPN you already have, works too.
   </details>

3. Install BariStore: on the [website](https://barismd.github.io/BariStore/#start-install), tap **Run installer**. a-Shell
   opens and installs it.
   <details><summary>Install by hand</summary>

   Paste this line into a-Shell:

   ```sh
   curl -fsSL https://barismd.github.io/BariStore/install.sh | sh
   ```
   </details>

4. Type `baristore` in a-Shell. The store opens and guides you through the rest.

## Use

| Command | |
|---|---|
| `baristore` | Opens the store. |
| `baristore refresh` | Refreshes all apps, without opening the store. |
| `baristore refresh MODULE` | Refreshes the apps on a module's devices, such as an Apple TV. |
| `baristore expiry` | Says when each app expires (`--json` for a widget or a script). |
| `baristore openjit APP` | Opens an app with JIT (`APP`: its identifier, as My Apps shows it). |
| `baristore openjit lc APP` | Opens an app inside LiveContainer with JIT (`APP`: its identifier, as My Apps › In LiveContainer shows it). |
| `baristore update` | Updates BariStore. |
| `baristore log` | Prints the log, to share when something goes wrong. |

Keep a-Shell open while BariStore works: iOS stops it in the background.
[Shortcuts](docs/shortcut.md) make it one tap: BariStore on the Home Screen, Refresh all (every day by itself, if
you like) and Open an app with JIT. Options › **Open with a-Shell** starts the store whenever a-Shell opens.

## What it does

- **No computer, no second device:** pairing, signing and installing happen on the iPhone or iPad itself. Below iOS 27
  only the pairing file comes from a computer, once.
- **All 3 app slots stay yours:** BariStore runs inside a-Shell or a-Shell mini.
- **Refresh in seconds:** only the profiles are renewed, nothing is signed or sent again. A refresh never changes
  an app's version; its one-line answer says how long the apps last.
- **Off Wi-Fi too:** on mobile data BariStore talks to Apple and downloads there, then asks for Airplane Mode for
  the step on the device; JIT works in Airplane Mode as it is. Every task can be cancelled.
- **JIT with one tap** for emulators and other JIT apps, inside LiveContainer too: My Apps › In LiveContainer
  lists LiveContainer's apps with their updates, and opens one with JIT at once.
- **JIT scripts:** each app gets the script it needs, as StikDebug's; import your own .js in Options › JIT scripts.
- **Sources, news and updates:** BariStore's own source (LiveContainer, SideStore, AltStore and more, made again
  every hour) and yours, their news, any IPA from Files or a link, Update all, beta tracks per app. Import up to
  500 sources at once (a TXT or JSON list), export them, drag them into your order, turn one off without
  removing it.
- **Links:** an `ashell://` link opens a source, an app, an IPA or a certificate in BariStore, and another app can ask for
  your certificate or pairing file with one. Make one with the
  [link maker](https://barismd.github.io/BariStore/links.html), or read the [link reference](docs/links.md).
- **Your App IDs, your icons:** reuse or type App IDs, one App ID for an app and its extensions (or drop them),
  Increased Memory Limit, any picture as an app's icon, your own .dylib files in an app.
- **Apple Watch:** an app's watch app is installed on your watch and refreshed with it.
- **LiveContainer:** send an app or an IPA straight into it; LiveContainer2 and LiveContainer3 run more apps at
  once.
- **iPhone and iPad with one Apple ID:** export the certificate on one (a .bscert, which AirDrop hands to Files, not
  to Settings), import it on the other.
- **More than one Apple ID:** each app is refreshed with the one that signed it.
- **Certificates:** sign with a .p12 and its profile, beside your Apple ID or instead of it: Install asks which.
  Apps keep their own identifier there, so their notifications come, or take an App ID you type; profiles of your own for
  their extensions.
- **Works with the other tools:** SideStore, AltStore, LiveContainer and StikDebug get the pairing file or the
  certificate; BariStore imports both from SideStore.
- **[Modules](docs/modules/README.md):** add sources, installation options, translations and Shortcuts in
  Options › Modules. Browse [Community Modules](https://github.com/barismd/BariStore-Modules) or import a .bsm file.
  [Review module permissions and file transfers](docs/modules/README.md#before-you-install) before installing.
  Run `baristore --safe-mode` to pause all modules and keep their settings.
- **In your language:** the store and the website speak English, Spanish, Portuguese, French, Italian, Dutch,
  Turkish, Vietnamese, Russian, Arabic, Chinese (Simplified and Traditional) and Japanese.
- **Help from the store:** report a problem or suggest something in Options › Help: it opens on GitHub, with the
  log if you want.

More: [Shortcuts](docs/shortcut.md) · [Links](docs/links.md) · [Modules](docs/modules/README.md) ·
[Pairing](docs/pairing.md) · [How it works](docs/how-it-works.md)

MIT licence ([LICENSE](LICENSE)). Not affiliated with Apple.
