# Installation

1. [Download the latest release](https://github.com/AsherJN/recall/releases/latest) and open the DMG.
2. Drag Recall into Applications and open it. Opened straight from the DMG,
   Recall offers to move itself to Applications.
3. Follow the setup steps. The app prepares its runtime,
   downloads the official Battle.net installer from Blizzard and opens Battle.net.
4. Sign in to Battle.net, install Overwatch, and press Play. Next time, just
   open Recall again.

The app is signed and notarized with an Apple Developer ID. macOS may still ask
you to confirm the first launch of an app downloaded from the internet. You never
need to disable Gatekeeper or any other macOS protection. If a guide tells you
to, don't.

## Installing with Homebrew

If you use [Homebrew](https://brew.sh), you can install Recall with it instead of
the DMG:

```sh
brew tap asherjn/recall
brew trust asherjn/recall
brew install --cask asherjn/recall/recall
```

Then open Recall from Applications and follow the setup steps. To update, run
`brew update` and then `brew upgrade --cask recall`; **Update Now** in the app
works too. To remove Recall and the game, run `brew uninstall --zap --cask recall`.

A tap can install anything its owner publishes, so only add taps from people you
trust.

## Your first matches

Your first 5 to 10 matches will stutter while your Mac learns Overwatch. It gets
smoother every match; most players are smooth at about 10,000 to 15,000 shaders.
Recall's home screen shows your count.

To speed it up, play Workshop code **929PJ** for 5 to 10 minutes: in Overwatch,
choose **Play › Custom Games › Create › Settings › Import Code**, paste the code
and start. The mode was made by u/Working_Dealer_5102. Or open **Play › Custom
Games**, search for **500%** and join a game.

Still stuttering after 15,000 shaders? See [SUPPORT.md](SUPPORT.md) to report it.

## Requirements

| | |
|---|---|
| Mac | Apple Silicon (M1 or newer). Intel Macs won't work. |
| macOS | macOS Tahoe 26.5 or later required. |
| Memory | 16 GB recommended. Macs with less can still install and try it. |
| Storage | 85–95 GB free, on your Mac or an external SSD (APFS or Mac OS Extended) |
| Also | A Blizzard account and an internet connection |

## What gets installed where

- The app lives in Applications.
- The runtime, Battle.net and the game live in one `Overwatch2Mac` folder. By
  default that is `~/Library/Application Support/Overwatch2Mac`.
- Your Blizzard account, settings and game files belong to Battle.net, the same
  as on Windows. There is no Recall account.

Nothing else is installed, and you never need Terminal, Python or developer tools.

## Installing on an external drive

On the setup screen, open the **Install location** menu and choose **Choose
Another Location…** to pick an external SSD or another folder. The app creates
an `Overwatch2Mac` folder there. The drive must be formatted as APFS or Mac OS
Extended and must not be case-sensitive; ExFAT, FAT and NTFS drives, network
drives and iCloud folders are refused before anything downloads.

## Moving the game to another drive

Once the game is set up, **Settings › General › Move…** moves Overwatch,
Battle.net, your settings and the shaders Recall has learned to another drive
or folder. Nothing downloads again. Quit Overwatch first; Recall closes
Battle.net for you. The same drive rules apply as above.

Recall copies everything, checks the copy against the original, and only then
switches to it and moves the earlier copy to the Trash. Empty the Trash to free
its space. If you cancel, or the drive is unplugged part way, your game stays
where it was and opens as before. Moving to another folder on the same drive
takes a moment, because nothing is copied.

If the app says your drive is case-sensitive, you don't need to erase it. In
Disk Utility, select a volume on the drive, choose **Edit › Add APFS Volume**
and add a volume formatted as APFS. It shares the drive's free space and leaves
your files alone; choose that volume in the **Install location** menu. A drive
formatted as Mac OS Extended (Case-sensitive) needs an APFS partition instead:
back it up first, then use **Partition** in Disk Utility.

Keep the drive connected while you play. If it isn't connected when you open
the app, the app asks you to connect it and continues once you do. A fast USB-C
or Thunderbolt SSD is recommended; slower drives mean longer loading.

If you choose **Set Up on This Mac Instead** on that screen, nothing on the
drive changes, and you can go back to it: choose **Use** with the drive's name
on the setup screens, in the **Install location** menu or in **Settings ›
General**. If setup has already installed something on your Mac, the app asks
whether to move that to the Trash or keep it.

## Updating

The app checks GitHub for a newer version when it opens. If there
is one, it shows what's new before Battle.net opens, or right away while you're
still setting up or when setup stops with an error; choose **Update Now** and
it downloads the new version, checks that it is the signed and notarized
release, replaces itself and reopens. When the update brings new game
components, they install right after, then the app shows what's new. Your game,
settings and Battle.net sign-in are kept. Quit Overwatch first; the app closes
Battle.net for you.

Updating from Recall 1.6.7 or earlier also moves Overwatch from Rosetta to Recall's new
engine, FEX. The first start takes a little longer, and Battle.net may ask you to sign in
again. Rosetta stays available in Settings › Advanced; if you ever go back to Recall
1.6.7, switch to it first. Korean accounts linked to Nexon stay on Rosetta, or go back to
it from Recall 2.0, until you choose an engine yourself.

After a match, Recall prepares the shaders Overwatch used, so they load instantly
next time. The main window shows how far along it is, and it keeps going if you
quit Recall. When you update from an earlier version, Recall offers to update your
shader cache right away; it's a one-time step of about 5 to 15 minutes.

Settings › Graphics › Shader memory sets how much of your shader cache Overwatch
loads when it starts. Lower it only if your Mac runs short of memory during
matches; it's meant for Macs with 8 GB.

Each macOS version builds graphics its own way, so after a macOS update Recall
offers to optimize your shaders for the new version before Battle.net opens.
**Optimize Now** rebuilds them in the background while you keep using your Mac;
Recall shows about how long it takes. **Play Now** starts right away with your
current shaders: some may need rebuilding, so you might see stutters until Recall
optimizes them after your match.

You can turn automatic checks off in Settings › General and check any time with Recall ›
Check for Updates….

## Uninstalling

Choose Uninstall Recall… at the end of Settings › General and confirm. The app moves the
game, Battle.net, its runtime and itself to the Trash; see
[Support](SUPPORT.md#uninstalling). Your Blizzard account is untouched. If you
installed Recall with Homebrew, run `brew uninstall --zap --cask recall` instead.
It removes the same things.

## Bundled components

The runtime bundles Wine, FEX, DXMT and an Apple support library for Windows games,
each under its own license. The license texts ship inside the app under
`Contents/Resources/Licenses` and are summarized in
[THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).
