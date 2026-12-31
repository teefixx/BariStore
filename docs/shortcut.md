# BariStore Shortcuts (a-Shell, a-Shell mini)

Made once in the **Shortcuts** app with a-Shell's **Execute Command** and **Execute Long Command** actions.
BariStore shows the same steps in Options › Shortcuts, with each command ready to copy.

- [BariStore on the Home Screen](#baristore-on-the-home-screen): one tap opens the store.
- [Add to the Home Screen with a profile](#add-to-the-home-screen-with-a-profile): the same, or JIT, with no Shortcut.
- [Open with a-Shell](#open-with-a-shell): the store starts as a-Shell opens, with no Shortcut.
- [Refresh all](#refresh-all): renews every app, in the background too.
- [Refresh by itself](#refresh-by-itself): an automation runs Refresh all for you.
- [Open an app with JIT](#open-an-app-with-jit): one tap starts an app with JIT.
- [A module's devices](#a-modules-devices): renews its apps on an Apple TV or another iPhone or iPad.
- [When the apps expire](#when-the-apps-expire): for a notification or a widget of your own.

Execute Command's **Show More** has **Open the app to execute the commands?**: **Yes** opens a-Shell. **Execute Long
Command** (iOS 27) runs the command in the background for as long as it takes, BariStore telling it how far it got,
and gives its output to the Shortcut. Execute Command with **No** gives up after 10 seconds ("The operation took too
long").

Below iOS 27 there is no Execute Long Command: where it stands here, use **Execute Command** with **Open the app: Yes**
and leave out Show Notification, as Options › Shortcuts shows. a-Shell opens, so an automation needs the device unlocked.

The first step connects your loopback VPN with iOS's own **Set VPN**: **Connect**, and the VPN as Settings › VPN
names it (**Clash Mi**, or LocalDevVPN). BariStore waits a few seconds for it to connect.

## BariStore on the Home Screen

1. **Connect the loopback VPN** (Set VPN: Connect, Clash Mi). Optional: then it needs no tap.
2. **Execute Command** (a-Shell): `baristore`, Open the app: **Yes**.

Name it **BariStore**, then ⓘ › **Add to Home Screen**. While BariStore runs, it shows the running store.

<img src="icon.png" width="60" alt="BariStore's icon"> Its icon: touch and hold it, **Save to Photos**, then choose it
in **Add to Home Screen**.

## Add to the Home Screen with a profile

Options › Shortcuts › **BariStore on the Home Screen** or **Open an app with JIT** › **Add to Home Screen** (and the
last screen of setup, for BariStore): BariStore makes a configuration profile with a Web Clip, whose address is
the URL scheme of the app it runs in (`ashellplus://baristore` in a-Shell; for JIT a link,
`ashellplus://baristore%20open%20jit%20APP`, or `lcjit` for an app in LiveContainer; `ashellmini` in a-Shell mini:
both apps take `ashell`, and iOS may open the other one), and hands it to Safari. Then **Settings › Profile
Downloaded › Install**: the icon appears on the Home Screen. The Web Clip is full screen, as LiveContainer's: a tap
opens BariStore without Safari and without a question (a Web Clip in Safari asks to open a-Shell at every tap), and
an empty card of it may stay in the App Switcher. BariStore starts JIT at once (no question: the tap is the ask). If the loopback VPN is not connected, BariStore waits for it: connect it (Clash Mi), come back,
and the app opens; on mobile data it asks for Airplane Mode on and off as any JIT task does. Cancel ends the wait.
Refresh all and Refresh by itself stay Shortcuts. To remove it, delete
the icon, or the profile in Settings › General › VPN & Device Management. Adding the same icon again replaces it.
Untested on device.

## Open with a-Shell

Options › **Open with a-Shell** (**Open with a-Shell mini** there; off at first): BariStore starts whenever a-Shell
opens. a-Shell opened by a Shortcut or by a link still does only what that asks. Turn the switch off to get the terminal
again; Quit in BariStore shows the terminal too, until a-Shell opens anew. It is one line, `baristore --opening`, in
`~/Documents/.profile`; your own lines there stay.

## Refresh all

Free Apple ID apps last 7 days from signing. This renews them all in one tap and keeps their data.

1. **Connect the loopback VPN** (Set VPN: Connect, Clash Mi)
2. **Execute Long Command** (a-Shell): `baristore refresh`
3. **Show Notification**: the result of Execute Long Command.

It answers in one line, in BariStore's language: "3 apps refreshed, valid for 6 days.", with "Not refreshed: X (why)."
for an app it could not renew, or why not at all ("Couldn't refresh the apps. Not on Wi-Fi. Join Wi-Fi and try
again."). Apps signed with a certificate need no refresh and are counted apart.

- Refresh needs Wi-Fi with the loopback VPN connected, as installing does. Off Wi-Fi it says so at once.
- It takes seconds: only the profiles are renewed. An app signed with another certificate is signed and installed
  again, keeping its data, which takes longer.
- When Apple asks something only you can answer (a certificate to revoke, an App ID to reuse), the refresh stops
  and says so. Open BariStore and tap **Refresh all** in My Apps.

### Optional progress and Wi-Fi wait

`baristore refresh --progress --wait-wifi=60` waits up to 60 seconds for Wi-Fi before starting.
The wait accepts 0 to 300 seconds. It never changes network settings. The command emits
`STATUS: STARTED`, `STATUS: NO_WIFI`, `STATUS: WAITING_FOR_NETWORK`, `STATUS: RETRYING`,
`STATUS: STEP …` and a final `STATUS: COMPLETED` or `STATUS: FAILED` as applicable.
Shortcuts may deliver command output only after execution. The wait runs inside BariStore.
Without either option the command still returns its usual summary.

## Refresh by itself

Make the Refresh all Shortcut first. Then **Shortcuts › Automation › New Automation**:

1. **When**: Time of Day, Daily (or When Charger Is Connected). Choose **Run Immediately**.
2. **Run Shortcut**: Refresh all.

Once a day keeps 7-day apps going. Off Wi-Fi it does not refresh: Refresh all's notification says so.

## Open an app with JIT

1. **Connect the loopback VPN** (Set VPN: Connect, Clash Mi)
2. **Execute Command** (a-Shell): `baristore openjit` and the app's identifier, Open the app: **Yes**. For example
   `baristore openjit com.kdt.livecontainer.ABCDE12345`; Options › Shortcuts › Open with JIT gives it for
   each app. An app inside LiveContainer: `baristore openjit lc` and its identifier, as My Apps › In
   LiveContainer shows it (`baristore openjit lc com.example.app`): LiveContainer opens it with JIT at once.

Name it after the app, then ⓘ › **Add to Home Screen**.

- JIT needs the loopback VPN connected, on Wi-Fi or in Airplane Mode (as StikDebug); not on mobile data alone.
- The app starts with JIT at once. On a device with TXM (iOS 26 on newer devices, every device from iOS 27) the app
  asks a-Shell for its JIT memory as it runs: leave a-Shell in the background (silent audio keeps it running) until
  you are done with the app.
- The JIT script (universal, legacy, geode, macios or detach, as in StikDebug, or one imported in Options › JIT
  scripts: `js:` and its name) is chosen on the app's page, or given after the identifier:
  `baristore openjit APP universal`.

## Switch guests in AppNest or LiveContainer

This fork supports `baristore openlc APP`. Use the guest identifier from My Apps › In LiveContainer.
For example, replace `baristore openjit lc org.example.Reader` with `baristore openlc org.example.Reader`.
Connect the same loopback VPN and use a-Shell's Execute Command with Open the app set to Yes.
On iOS 27, try Execute Long Command if a-Shell only brings the existing window to the front.

Save your work first. This restarts the host and selects the requested guest's default container.
It uses the paired device and developer disk image without attaching a debugger. Use the original
`openjit lc` command for guests requiring JIT. Both commands are also accepted in a running
BariStore terminal. Finish any active task before switching. Hidden or locked guests are excluded.

For a shortcut that opens the running store, connect the VPN, then use URL and Open URLs.
Use the URL for the installed edition of a-Shell and replace org.example.Reader with the guest ID.

- a-Shell: `ashellplus://baristore%20open%20lcstart%20org.example.Reader`
- a-Shell mini: `ashellmini://baristore%20open%20lcstart%20org.example.Reader`

Use lcjit instead of lcstart to start with JIT. The first tap can show BariStore while it starts the guest.

## A module's devices

A module that installs on other devices (an Apple TV, another iPhone or iPad) has its own command,
`baristore refresh` and the module's identifier; Options › Shortcuts shows it for each such module.
Untested on device.

1. In the module's settings, turn on **Run without asking** (off at first).
2. **Execute Long Command** (a-Shell): `baristore refresh org.example.module`
3. **Show Notification**: the result of Execute Long Command.

BariStore reaches those devices over Wi-Fi, so this one needs no loopback VPN.

It needs no page, so an automation can run it while this device is locked. The other devices must be on, on the same
Wi-Fi. One line answers for all of them and names a device that did not answer. With the switch on, a Shortcut also
runs the module's own commands (`baristore module ID COMMAND`) without **Review actions**; those that work with files or
devices still need BariStore's page. A link never does: it always asks.

## When the apps expire

`baristore expiry` prints a line for each app, the first to expire first: `UTM: 2027-01-02 14:05`. It reads what
BariStore keeps, so it needs no network and no VPN. Run it with **Execute Command**, Open the app: **No**; then **Get
Dates from Input**, or **Show Notification**.

`baristore expiry --json` gives a list for a widget app that runs scripts: `name`, `bundle_id`, `device` (empty for this
one), `expires` (seconds since 1970) and `days`. a-Shell gives BariStore no widget of its own.
