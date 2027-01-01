# Geography of Procopius's *On Buildings*: a video you can change

This folder builds a silent map video about the places in Procopius's *On Buildings*. Everything a viewer sees is listed in one
text file, [`video.toml`](video.toml): the order of the places, the size of each circle, the captions, the sources and the photos.
If something is wrong, or you want your own version, change that file and build the video again.

## Change it on GitHub, without installing anything

1. Fork this repository. In your fork, open the **Actions** tab and switch workflows on.
2. Open `on-buildings-map/video.toml`, click the pencil, make your change and commit it.
3. Go back to **Actions** and open the newest run. When it has finished, the preview and the video are at the bottom of the page.

To offer your change to everyone, open a pull request.

## What to change

| To do this | Change this in `video.toml` |
|---|---|
| Change the order | Move a line inside `places`, or move a whole `[[shot]]` block. The red line follows the order of the file. |
| Make a circle larger or smaller | `size = "long"`, `"medium"` or `"short"` |
| Correct a position | `lat` and `lon` |
| Add or remove a place | Add or delete a line in `places`. A place needs `name`, `lat`, `lon` and `size`. |
| Swap a photo | Put the name of another Wikimedia Commons file in `file`. Delete the `crop` line. Change `caption` and `credit`. |
| Change the wording | `caption` and `source`. Put `*asterisks*` around words in italics. |
| Give viewers more time | `seconds` |

A line in `places` looks like this:

```toml
{ name = "Dara", lat = 37.1778, lon = 40.9411, size = "long", passage = "II.1.4–3.26", coordinates = "Wikipedia: Dara (Mesopotamia)" },
```

The camera, the timing and the position of names and photos adjust by themselves. A new photo is downloaded from Commons, and its
credit is added to the closing page. `passage` and `coordinates` are not shown in the video. They go into the credits file, so that
others can check them.

**What the circle sizes mean.** They show how long Procopius's passage about a place is in H. B. Dewing's translation: long is over
2,000 words, medium is 400 to 1,200, short is under 400. No passage falls between these groups.

## The Russian version, and other languages

[`translation_ru.toml`](translation_ru.toml) holds the Russian text: each line has the English words of `video.toml` on the left and the
Russian on the right. The places, their order, the circles and the photos still come from `video.toml`, so a correction there reaches both
versions. If you change a text in `video.toml`, change the left side of its line in the translation as well. Until then the Russian video
shows that text in English, and the script says so.

For another language, copy the file to `translation_xx.toml`, translate the right side, and run the script with `xx` in place of `ru`. To have
GitHub build it too, add `xx` to the `language` line in `.github/workflows/on-buildings-map.yml`. If some names
need another position, the tables at the end of the file move them.

## Build it on your own computer

You need [Python](https://www.python.org/) 3.11 or newer and [ffmpeg](https://ffmpeg.org/). Once:

```
cd on-buildings-map
pip install -r requirements.txt
playwright install chromium
```

Then, after each change:

```
python make_video.py preview
python make_video.py
```

For the Russian version, add `ru`: `python make_video.py preview ru`, then `python make_video.py ru`.

The first command takes under a minute. It makes `output/preview.jpg`, with one frame of every shot, and tells you if names overlap or
a caption is too long. The second makes the finished video (MP4, and WebM for Commons) and a credits file. That takes several minutes, or longer on an older computer.

## The other files

- `translation_ru.toml`: the Russian text
- `list_of_forts.txt`: the names that scroll past in the shot `forts` (`list_of_forts_ru.txt` in the Russian version, from S. P. Kondratiev's
  translation of 1939)
- `photos/`: the photos, as on Commons
- `map/`: the map, cut into tiles
- `fine_tuning.toml`: positions and timings set by hand. They are used only for shots whose places have not changed. You can ignore it.
- `make_video.py`: the script
- `fonts/`: Arimo and Libertinus Serif

## The map

It is joined from these files on Wikimedia Commons, in the Mercator projection:

- [Relief Map of Mediterranean Sea hires.png](https://commons.wikimedia.org/wiki/File:Relief_Map_of_Mediterranean_Sea_hires.png) by Nzeemin, CC BY-SA 4.0
- [Near East topographic map-blank.svg](https://commons.wikimedia.org/wiki/File:Near_East_topographic_map-blank.svg) by Sémhur, CC BY-SA 4.0
- [Middle East topographic map-blank.svg](https://commons.wikimedia.org/wiki/File:Middle_East_topographic_map-blank.svg) by Sémhur, CC BY-SA 4.0
- [Srtm ramp2.world.21600x10800.jpg](https://commons.wikimedia.org/wiki/File:Srtm_ramp2.world.21600x10800.jpg) by Reto Stöckli, NASA Earth Observatory, public domain

Changes: colours matched and softened; modern borders, the Suez Canal and large reservoirs removed; rivers along the borders redrawn.
It covers 7° W to 50° E and 27° to 48° N, so the script can also show places that Procopius does not mention.

## Licence

The video, the map, `video.toml` and the script: [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). The map requires this
licence for the video. Each photo keeps its own licence, given in `video.toml` next to the photo. The fonts are under the SIL Open Font
License (see `fonts/`). If you publish a changed version, say what you changed.
