# London in the Sherlock Holmes stories: a video you can change

This folder builds a silent map video about the real London places in Arthur Conan Doyle's Sherlock Holmes stories. Everything a viewer
sees comes from three text files:

- [`video.toml`](video.toml): the shots in their order, with the captions, sources, pictures and camera views
- [`stories.toml`](stories.toml): the 34 stories, each with its main London scene, the coordinates and the other places it names
- [`routes.toml`](routes.toml): the lines on the map

If something is wrong, or you want your own version, change these files and build the video again.

## Change it on GitHub, without installing anything

1. Fork this repository. In your fork, open the **Actions** tab and switch workflows on.
2. Open `sherlock-holmes-map/video.toml`, click the pencil, make your change and commit it.
3. Go back to **Actions** and open the newest run. When it has finished, the preview and the video are at the bottom of the page.

To offer your change to everyone, open a pull request.

## What to change

| To do this | Change this |
|---|---|
| Change the wording | `caption` and `source` in `video.toml`. Put `*asterisks*` around words in italics. |
| Give viewers more time | `seconds`. Everything in the shot stretches with it. |
| Change the order, or drop something | Move or delete a whole `[[shot]]` block. |
| Swap a picture | Put the name of another Wikimedia Commons file in `file`. Delete the `crop` line if there is one. Change `caption` and `credit`. |
| Make a picture smaller, or move it | `width`, `top` and `side` of the picture. Without them it is as large as the map allows, on the right. |
| Move the camera | `camera`. Each view is a moment in the shot (0 to 1), a latitude, a longitude and a width in kilometres. |
| Correct the place of a story | `lat` and `lon` in `stories.toml` |
| Add or remove a story | Add or delete a `[[story]]` block. Then correct the numbers in the captions of `pattern` and `strand`: they are written by hand. |
| Correct a line | `points` in `routes.toml` |

A new picture is downloaded from Commons, and its credit is added to the closing page.

## How the places were chosen

- **Which stories.** A story is included if part of its case happens in London, away from Baker Street, at a real street or district
  that the story names. That is true of 34 of the 60 stories. Invented and disguised addresses are not placed on the map. Where a story
  gives an invented street in a real district, the dot marks the district.
- **One main scene each.** The red dot marks the place of the crime or of the main London scene. `stories.toml` says what happens there
  and which reason the story gives for the place. The small grey dots are other places in the same stories.
- **Coordinates.** They are those of English Wikipedia's article on each street or district.
- **Lines.** A line is solid where the story names the streets and dotted where it does not. Dotted parts show one possible way.

## Build it on your own computer

You need [Python](https://www.python.org/) 3.11 or newer and [ffmpeg](https://ffmpeg.org/). Once:

```
cd sherlock-holmes-map
pip install -r requirements.txt
playwright install chromium
```

Then, after each change:

```
python make_video.py preview
python make_video.py
```

The first command takes under a minute. It makes `output/preview.jpg`, with two frames of every shot, and tells you if names overlap or
a caption is too long. The second makes the finished video (MP4, and WebM for Commons) and a credits file. That takes several minutes, or
longer on an older computer.

The Russian text is in [`translation_ru.toml`](translation_ru.toml): `python make_video.py preview ru`, then `python make_video.py ru`.

For another language, make a file `translation_xx.toml` with a table `[text]`: the English words of `video.toml` on the left, the
translation on the right. Then run the script with `xx` at the end: `python make_video.py preview xx`. To have GitHub build it too, add
`xx` to the `language` line in `.github/workflows/sherlock-holmes-map.yml`.

## The other files

- `photos/`: the pictures, as on Commons
- `map/`: the three old maps, fitted to modern coordinates, and the outline of the Thames
- `make_video.py`: the script
- `fonts/`: Arimo and Libertinus Serif

## The maps

All four are from Wikimedia Commons:

- [London drawn and engraved expressly for the Post Office Directory](https://commons.wikimedia.org/wiki/File:London_drawn_and_engraved_expressly_for_the_Post_office_Directory_-_btv1b530605145.jpg),
  Kelly, 1888, from the Bibliothèque nationale de France, public domain
- [Descriptive Map of London Poverty](https://commons.wikimedia.org/wiki/File:Armutskarte_London.png), Charles Booth, 1889, four sheets
  joined by Kopiersperre, public domain
- [Bacon's New Ordnance Map of London and Suburbs](https://commons.wikimedia.org/wiki/File:Bacon%27s_new_ordnance_Map_of_London_and_suburbs,_shewing_the_entire_parliamentary,_metropolitan_and_school_board_areas..._-_btv1b53239477b.jpg),
  G. W. Bacon, 1880s, from the Bibliothèque nationale de France, public domain
- [Greater London UK location map 2](https://commons.wikimedia.org/wiki/File:Greater_London_UK_location_map_2.svg) by Nilfanion, with
  Ordnance Survey data, CC BY-SA 3.0. Only the outline of the river is used.

Changes: the old maps are bent slightly so that their streets and the river lie at modern coordinates. Kelly's and Bacon's maps have a
plain background tint and a blue river. Booth's colours are his own; where his four sheets do not quite meet, the gap is left plain.
Close views use `post-office-1888-centre.jpg`, an enlarged and sharpened copy of the middle of Kelly's map.

## Licence

The video, `video.toml`, `stories.toml`, `routes.toml`, the maps as changed here and the script:
[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). The outline of the river requires a licence of this kind for the video.
Each picture keeps its own licence, given in `video.toml` next to the picture. The fonts are under the SIL Open Font License (see
`fonts/`). If you publish a changed version, say what you changed.
