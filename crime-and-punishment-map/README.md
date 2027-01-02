# Saint Petersburg in *Crime and Punishment*: a video you can change

This folder builds a silent map video about the streets of Dostoevsky's *Crime and Punishment*: where the places are, which way
Raskolnikov walks, and what scholars say about it. Everything a viewer sees is listed in one text file, [`video.toml`](video.toml): the
places, the walks, the captions, the sources and the pictures. If something is wrong, or you want your own version, change that file and
build the video again.

## Change it on GitHub, without installing anything

1. Fork this repository. In your fork, open the **Actions** tab and switch workflows on.
2. Open `crime-and-punishment-map/video.toml`, click the pencil, make your change and commit it.
3. Go back to **Actions** and open the newest run. When it has finished, the preview and the video are at the bottom of the page.

To offer your change to everyone, open a pull request.

## What to change

| To do this | Change this in `video.toml` |
|---|---|
| Change the wording | `caption` and `source`. Put `*asterisks*` around words in italics. |
| Give viewers more time | `seconds` |
| Leave something out, or change the order | Delete or move a whole `[[shot]]` block |
| Correct a position | `lat` and `lon` |
| Correct a walk | `points`: the corners of the way, each with latitude and longitude |
| Move the camera | `view`: latitude, longitude and the width of the view in metres |
| Swap a picture | Put the name of another Wikimedia Commons file in `file`. Change `caption` and `credit`. |

To find a position on the plan, run `python make_video.py where 59.9258 30.3136`. It gives the pixel of the full-size plan on Commons.
With two pixel numbers instead, it gives the latitude and longitude.

The timing and the position of names and pictures adjust by themselves. A new picture is downloaded from Commons, and its credit is
added to the closing page. `coordinates` is not shown in the video. It goes into the credits file, so that others can check it.

## What is drawn, and what is not

- A solid red line is a walk in the novel. It is drawn only as far as the novel, or the source named under the caption, gives the way. The
  line of the first walk stops at Kokushkin Bridge, because the novel does not say how he goes on. His return to the house in part II has
  no line, because the streets are not named.
- The dashed line is the shortest way to the house, which scholars match to the 730 steps of the novel. He never takes it.
- The houses of Raskolnikov and the pawnbroker stand where most researchers place them. Dostoevsky gives no addresses.

## The Russian version, and other languages

[`translation_ru.toml`](translation_ru.toml) holds the Russian text: each line has the English words of `video.toml` on the left and the
Russian on the right. The places, the walks and the pictures still come from `video.toml`, so a correction there reaches both versions. If
you change a text in `video.toml`, change the left side of its line in the translation as well. Until then the Russian video shows that
text in English, and the script says so. Quotations from the novel are taken from the Russian text, not translated back from English.

For another language, copy the file to `translation_xx.toml`, translate the right side, and run the script with `xx` in place of `ru`. To
have GitHub build it too, add `xx` to the `language` line in `.github/workflows/crime-and-punishment-map.yml`.

## Build it on your own computer

You need [Python](https://www.python.org/) 3.11 or newer and [ffmpeg](https://ffmpeg.org/). Once:

```
cd crime-and-punishment-map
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
a caption is too long. The second makes the finished video (MP4, and WebM for Commons) and a credits file. That takes several minutes,
or longer on an older computer.

## The other files

- `translation_ru.toml`: the Russian text
- `photos/`: the pictures, as on Commons
- `map/`: the plan. `plan.json` says how it fits real coordinates.
- `make_video.py`: the script
- `fonts/`: Arimo and Libertinus Serif

## The map

It is the [plan of Saint Petersburg by M. I. Musnitsky, 1868](https://commons.wikimedia.org/wiki/File:Plan_of_Saint-Petersburg_by_Musnitsky,_1868.jpg),
public domain. It was matched to today's coordinates with bridges, squares and churches that are still in place. The median error at
these points is 13 metres, and the largest 35.

**The pictures in `map/` are made from a small copy of the plan (3,840 pixels wide), so close views are soft.** To use the full size,
download the original file from that page (30 MB) and run this once. Nothing else has to change, because all positions are kept as
latitude and longitude.

```
python make_video.py plan "Plan of Saint-Petersburg by Musnitsky, 1868.jpg"
```

Changes to the plan: colours softened; in the small copy, the noise of its compression removed from the centre.

## Licence

The video, `video.toml` and the script: [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). Each picture keeps its own
licence, given in `video.toml` next to the picture. The fonts are under the SIL Open Font License (see `fonts/`). If you publish a
changed version, say what you changed.
