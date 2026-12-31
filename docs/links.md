# BariStore links

A link opens something in BariStore from Safari, Notes, a message or another app. BariStore asks before it adds,
installs or sends anything.

- [The form](#the-form)
- [What a link can open](#what-a-link-can-open)
- [Ask for the certificate or the pairing file](#ask-for-the-certificate-or-the-pairing-file)
- [When a link does not open](#when-a-link-does-not-open)

The [link maker](https://barismd.github.io/BariStore/links.html) writes these links for you.

## The form

```
ashell://baristore%20open%20<kind>.<part>[.<part>]
```

- **Scheme:** `ashell://` works with a-Shell and a-Shell mini. With both installed iOS picks one of them:
  `ashellplus://` is a-Shell alone, `ashellmini://` a-Shell mini alone.
- **Part:** UTF-8 text in Base64url (`-` and `_` instead of `+` and `/`, no `=`), 4096 characters at most.
- `%20` is a space. Keep it as it is.

`ashell://baristore` alone opens the store.

**Readable form.** The same link with the parts as they are, percent-encoded and separated by `%20`:

```
ashell://baristore%20open%20source%20https%3A%2F%2Fexample.org%2Fapps.json
```

a-Shell reads the link as a command. A part with any character other than letters, digits and `. _ : / -` must stand
between `%27` (single quotes), with an apostrophe of its own written `%2527`. Base64url needs none of this: use it when
an app or a script makes the link.

## What a link can open

| Kind | Parts | Opens |
|---|---|---|
| `source` | the source's address | the source, or the question to add it |
| `app` | the app's bundle ID | the app's page, from any source the user has |
| `sourceapp` | the source's address, the app's bundle ID | the app's page in that source, or the question to add the source |
| `ipa` | the IPA's address | the question to download it, then its page |
| `certificate` | the .p12's address, its .mobileprovision's address | Add certificate with both files; the user types the password |
| `action` | a JSON list of steps | several of these in order ([modules](modules/reference.md#links-and-shortcuts)) |
| `jit` | an installed app's bundle ID | the app, with JIT, without a question |
| `lcjit` | the bundle ID of an app inside LiveContainer | the same, inside LiveContainer |

- Addresses are `https://` only, without a user name or password in them.
- `app` never adds a source. Use `sourceapp` when the user may not have it.
- For `jit` the bundle ID is the one the app is installed with, as Options › Shortcuts › Open an app with JIT gives it.

A module has a command of its own, in the readable form:

```
ashell://baristore%20module%20add%20https%3A%2F%2Fexample.org%2Flabels.bsm
```

Example: LiveContainer's page (`Y29tLmtkdC5saXZlY29udGFpbmVy` is `com.kdt.livecontainer`).

```
ashell://baristore%20open%20app.Y29tLmtkdC5saXZlY29udGFpbmVy
```

## Ask for the certificate or the pairing file

From BariStore 1.7.6 on, an app can ask for the user's signing certificate, the pairing file, or both. It opens a
BariStore link that holds an address of its own; BariStore asks the user, fills that address in and opens it.

| Kind | Placeholders the address must have |
|---|---|
| `sendcertificate` | `$(BASE64_CERT)` and `$(PASSWORD)` |
| `sendpairing` | `$(BASE64_PAIRING)` |
| `sendboth` | all three |

| Placeholder | Becomes |
|---|---|
| `$(BASE64_CERT)` | the certificate and its key as a .p12, in Base64 |
| `$(PASSWORD)` | that .p12's password, a new one each time |
| `$(BASE64_PAIRING)` | the pairing file (a remote pairing property list), in Base64 |

1. Write the address your app will be opened with. Its scheme must be your app's own, not `https`.

   ```
   myapp://import?cert=$(BASE64_CERT)&password=$(PASSWORD)&pairing=$(BASE64_PAIRING)
   ```

2. Encode the whole address in Base64url, as the link's only part, and open the link.

   ```swift
   let address = "myapp://import?cert=$(BASE64_CERT)&password=$(PASSWORD)&pairing=$(BASE64_PAIRING)"
   let part = Data(address.utf8).base64EncodedString()
       .replacingOccurrences(of: "+", with: "-")
       .replacingOccurrences(of: "/", with: "_")
       .replacingOccurrences(of: "=", with: "")
   UIApplication.shared.open(URL(string: "ashell://baristore%20open%20sendboth." + part)!)
   ```

3. The user sees what your app will get and taps **Send**. BariStore opens your address with every placeholder replaced.
   The values are percent-encoded: `URLComponents` decodes them once, then decode the Base64.

Good to know:

- To know which answer is yours, put a random value of your own in the address (`&state=…`) and check it.
- If the user cancels, your app is not opened.
- The certificate is the one of the Apple ID in use. Without an Apple ID it is the first certificate the user added; its
  .mobileprovision is not sent.
- BariStore must be set up: signed in for the certificate, paired for the pairing file. If not, it tells the user.
- iOS does not say which app opened a link, and any app can register any scheme. BariStore therefore shows only the
  scheme, and asks every time.

The certificate can sign apps as the user, and the pairing file can install, open and delete apps on the device. Ask only
for what your app needs, and keep it in the Keychain.

## When a link does not open

BariStore says why on its page. The usual causes:

- **a-Shell opens and nothing else happens:** BariStore is not installed in the a-Shell that opened.
- **"This link's kind is not known":** a misspelt kind, or a BariStore too old for it.
- **"This link's Base64 is broken":** the part was cut, or is not UTF-8 text.
- **"Links open https:// addresses only":** another scheme, or a space in the address.
- **"This link does not say where in the address the files go":** a placeholder is missing, or is not one of that kind.

On an iPad, iOS may open the link in a new a-Shell window. BariStore shows it in its own window and closes the new one.
