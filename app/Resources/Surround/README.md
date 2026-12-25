# Headphone surround data

Headphone surround (Settings, Sound) came from SteamDriver by @Seglats, in pull request #89.

- `kemar.head` is the head table the model works from: for every direction on a grid (72
  directions around, 10 heights from 30 degrees below to 60 above), the level each ear hears per
  frequency and when the sound reaches each ear. SteamDriver derived it from the MIT Media Lab
  KEMAR measurements (Bill Gardner and Keith Martin, 1994), in the SOFA conversion by the
  Acoustics Research Institute (`mit_kemar_normal_pinna.sofa`, sofacoustics.org). The data may be
  used without restriction; citing Gardner and Martin (1995) is requested
  (`licenses/MIT-KEMAR-HRTF.txt`). It is binary: 10 x 72 x 2 x 257 levels in dB, then
  10 x 72 x 2 onset times in samples at 48 kHz, as 32-bit floats. The repository's guards accept
  it by its SHA-256.
- `fitted.json` holds the 28 settings SteamDriver fitted the model with, against Dolby Atmos for
  Headphones on a five-minute test recording. The app build bakes them into `surround-fitted.sdsurr`, the filters the
  game plays unless the player saved settings of their own. Fourteen of them are the settings a
  player can change (`SurroundKnobs` in `app/Sources/SurroundSettings.swift`).

`scripts/surround_preview.c` plays the model and bakes the filters; `scripts/surround_model.h` is
the model; `scripts/surround_signal.h` is the test, a short knock made in code and repeated around
the listener, each time from one of the seven speakers.
