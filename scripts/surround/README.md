# Headphone surround data

Headphone surround came from SteamDriver by @Seglats.

- `kemar.head` is the head table the model works from: for every direction on a grid, the level
  each ear hears per frequency and when the sound reaches each ear. SteamDriver derived it from
  the MIT Media Lab KEMAR measurements (Bill Gardner and Keith Martin, 1994), in the SOFA
  conversion by the Acoustics Research Institute (`mit_kemar_normal_pinna.sofa`,
  sofacoustics.org). The data may be used without restriction; citing Gardner and Martin (1995)
  is requested (`licenses/MIT-KEMAR-HRTF.txt`).
- `fitted.txt` holds the 28 settings SteamDriver fitted the model with. The app build bakes them
  into `surround-fitted.sdsurr`, the filters the game plays unless the player saved settings of
  their own.

`scripts/surround_preview.c` plays the model and bakes the filters; `scripts/surround_fit/render2.c`
is the model; `scripts/surround_signal.h` is the test: a short knock, made in code
(`test_sound` in `surround_preview.c`, so no recording is shipped), repeated at different spots
around the listener.
