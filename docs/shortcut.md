# BariStore Shortcuts (a-Shell, a-Shell mini)

Made once in the **Shortcuts** app with a-Shell's **Execute Command** and **Execute Long Command** actions.
BariStore shows the same steps in Options › Shortcuts, with each command ready to copy.

- [BariStore on the Home Screen](#baristore-on-the-home-screen): one tap opens the store.
- [Refresh all](#refresh-all): renews every app, in the background too.
- [Refresh by itself](#refresh-by-itself): an automation runs Refresh all for you.
- [Open an app with JIT](#open-an-app-with-jit): one tap starts an app with JIT.

Execute Command's **Show More** has **Open the app to execute the commands?**: **Yes** opens a-Shell. **Execute Long
Command** (iOS 27) runs the command in the background for as long as it takes, BariStore telling it how far it got,
and gives its output to the Shortcut. Execute Command with **No** gives up after 10 seconds ("The operation took too
long").

The first step connects your loopback VPN with iOS's own **Set VPN**: **Connect**, and the VPN as Settings › VPN
names it (**Clash Mi**, or LocalDevVPN). BariStore waits a few seconds for it to connect.

## BariStore on the Home Screen

1. **Connect the loopback VPN** (Set VPN: Connect, Clash Mi). Optional: then it needs no tap.
2. **Execute Command** (a-Shell): `baristore`, Open the app: **Yes**.

Name it **BariStore**, then ⓘ › **Add to Home Screen**. While BariStore runs, it shows the running store.

<img src="icon.png" width="60" alt="BariStore's icon"> Its icon: touch and hold it, **Save to Photos**, then choose it
in **Add to Home Screen**.

## Refresh all

Free Apple ID apps last 7 days. This renews them all in one tap and keeps their data.

1. **Connect the loopback VPN** (Set VPN: Connect, Clash Mi)
2. **Execute Long Command** (a-Shell): `baristore refresh`
3. **Show Notification**: the result of Execute Long Command.

It answers in one line, in BariStore's language: "All apps are refreshed for 7 more days.", or why not ("Couldn't
refresh the apps. Not on Wi-Fi. Join Wi-Fi and try again.").

- Refresh needs Wi-Fi with the loopback VPN connected, as installing does. Off Wi-Fi it says so at once.
- It takes seconds: only the profiles are renewed. An app signed with another certificate is signed and installed
  again, keeping its data, which takes longer.
- When Apple asks something only you can answer (a certificate to revoke, an App ID to reuse), the refresh stops
  and says so. Open BariStore and tap **Refresh all** in My Apps.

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
