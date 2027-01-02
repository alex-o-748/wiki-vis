# *War and Peace* on the map: a video you can change

This folder builds a silent map video about the places of Tolstoy's *War and Peace*. It has two zoom levels: a relief map of Europe for
the wars, and old plans of Petersburg (1804) and Moscow (1805, and 1813 after the fire) for the two cities. One camera goes from one to the
other and back. Everything a viewer sees is listed in one text file, [`video.toml`](video.toml): the places, the journeys, the captions,
the sources and the pictures. If something is wrong, or you want your own version, change that file and build the video again.

## Change it on GitHub, without installing anything

1. Fork this repository. In your fork, open the **Actions** tab and switch workflows on.
2. Open `war-and-peace-map/video.toml`, click the pencil, make your change and commit it.
3. Go back to **Actions** and open the newest run. When it has finished, the preview and the video are at the bottom of the page.

To offer your change to everyone, open a pull request.

## What to change

| To do this | Change this in `video.toml` |
|---|---|
| Change the wording | `caption` and `source`. Put `*asterisks*` around words in italics. |
| Give viewers more time | `seconds` |
| Leave something out, or change the order | Delete or move a whole `[[shot]]` block |
| Correct a position | `lat` and `lon`, as on today's map. The script finds the place on the old plan. |
| Correct a journey | `points`: the places on the way, each with latitude and longitude |
| Move the camera | `view`: latitude, longitude and the width of the view in kilometres. 3000 shows Europe, 10 a city. |
| Swap a picture | Put the name of another Wikimedia Commons file in `commons`, and a new name in `file`. Change `caption` and `credit`. |

To find a position on a city plan, run `python make_video.py where 55.7508 37.6181`. It gives the pixel of the full-size plan on Commons.
`python make_video.py where moscow 5451 6612` does the opposite. For the other city, write `petersburg`.

The timing and the position of names and pictures adjust by themselves. A new picture is downloaded from Commons, and its credit is
added to the closing page. `coordinates` is not shown in the video. It goes into the credits file, so that others can check it.

## What is drawn, and what is not

- **Red lines** are journeys of the characters. Where the novel does not say which way they went, the line is straight, or follows the
  known march of the army, and the small text says so where it matters.
- **Blue and dark bands** are Napoleon's army on its way to Moscow and back. They are as wide as the army is large, after Charles Joseph
  Minard's chart of 1869. Only the band of Murat's cavalry, on the plan of Moscow, has no such scale.
- **Dashed lines** are a distance, or a part of the war that the novel passes over. **A wide pale line** points out a street.
- **The houses in Moscow.** The novel names only the streets. The Rostovs' house stands at Povarskaya 52, as tradition has it. The
  Bolkonskys' house stands at Vozdvizhenka 9, after A. Vaskin (2013). The house of Natasha's godmother is put in the middle of its lane.
- **The Horse Guards' barracks** stand where the plan of 1804 shows them (no. 58). Later barracks of the regiment stood elsewhere, and
  the novel does not say which ones it means.
- **Invented places.** Bald Hills is placed from the novel: 60 versts beyond Smolensk, three versts off the Moscow road. Otradnoe is only
  said to be in the province of Ryazan. Shamshevo is a village that the prisoners reach some days after Dorogobuzh, on the way to
  Smolensk. Both stand there roughly.
- **The plan of 1813** colours whole blocks. It shows the block of the Bolkonskys' house as burned, though the house survived in the novel
  and, after Vaskin, in fact.
- **Dates** are Old Style, as in the novel.

## Where the chapters are set

The last shot counts every chapter once, by its main scene. The numbers follow the Russian edition (361 chapters with the epilogue).
The last group of places in each table is not drawn in that shot: none of them has more than three chapters.

| Towns and estates | Chapters |
|---|---|
| Moscow, with Fili, Poklonny Hill and Mytishchi | 110 |
| Petersburg | 40 |
| The Bolkonskys' estates: Bald Hills 29, Bogucharovo 11 | 40 |
| Otradnoe, the Rostovs' estate | 15 |
| Yaroslavl | 6 |
| Voronezh | 5 |
| Torzhok 2, Orel 2, the province of Kiev 1 | 5 |
| **Together** | **221** |

| Battlefields and camps | Chapters |
|---|---|
| Austria, 1805: from Braunau to Austerlitz | 34 |
| Borodino | 21 |
| The retreat: Shamshevo 13, Krasnoe 6 | 19 |
| The Niemen and Vilna 8, Drissa 3, Ostrovna 4 | 15 |
| Tarutino and headquarters | 10 |
| Prussia and Tilsit, 1807 | 7 |
| Tsarevo-Zaymishche 3, Mozhaysk 2, Smolensk 1 | 6 |
| **Together** | **112** |

Another 28 chapters are essays without a place.

## The Russian version, and other languages

[`translation_ru.toml`](translation_ru.toml) holds the Russian text: each line has the English words of `video.toml` on the left and the
Russian on the right. The places, the journeys and the pictures still come from `video.toml`, so a correction there reaches both versions.
If you change a text in `video.toml`, change the left side of its line in the translation as well. Until then the Russian video shows that
text in English, and the script says so. Quotations from the novel are taken from the Russian text, not translated back from English.

For another language, copy the file to `translation_xx.toml`, translate the right side, and run the script with `xx` in place of `ru`. To
have GitHub build it too, add `xx` to the `language` line in `.github/workflows/war-and-peace-map.yml`.

## Build it on your own computer

You need [Python](https://www.python.org/) 3.11 or newer and [ffmpeg](https://ffmpeg.org/). Once:

```
cd war-and-peace-map
pip install -r requirements.txt
playwright install chromium
```

Then, after each change:

```
python make_video.py preview
python make_video.py
```

For the Russian version, add `ru`: `python make_video.py preview ru`, then `python make_video.py ru`.

The first command takes about a minute. It makes `output/preview.jpg`, with one frame of every shot, and tells you if names overlap, are
hidden by a picture or run out of the map, or if a caption is too long. The second makes the finished video (MP4, and WebM for Commons)
and a credits file. That takes about 20 minutes on a computer with four cores, and longer on an older one.

## The other files

- `translation_ru.toml`: the Russian text
- `photos/`: the pictures, as on Commons
- `map/`: the maps. `maps.json` says how they fit real coordinates, `rivers.json` holds the rivers of the relief map and `water.json` the
  rivers on the plans.
- `make_video.py`: the script
- `fonts/`: Arimo and Libertinus Serif

## The maps

All come from Wikimedia Commons.

**The relief map** (`europe.jpg`, and `war.jpg` for the sharper middle) is joined from these files, in the Mercator projection:

- [Europa - mapa físico mudo con relieve (Atlas Abierto).png](https://commons.wikimedia.org/wiki/File:Europa_-_mapa_f%C3%ADsico_mudo_con_relieve_%28Atlas_Abierto%29.png)
  by Atlas Abierto, CC BY 4.0
- by [Tschubby](https://commons.wikimedia.org/wiki/User:Tschubby), CC BY-SA 3.0, from NASA's SRTM data: the files `Reliefkarte …` for
  Austria, Belarus, Czechia, Estonia, France, Germany, Hungary, Italy, Latvia, Lithuania, Poland, Russia, Slovakia, Switzerland and Ukraine
- by Nzeemin: [Relief Map of Central Russia.png](https://commons.wikimedia.org/wiki/File:Relief_Map_of_Central_Russia.png) and
  [Relief Map of Tver Oblast.png](https://commons.wikimedia.org/wiki/File:Relief_Map_of_Tver_Oblast.png), CC BY-SA 3.0, and
  [Relief-Moskovskaya.png](https://commons.wikimedia.org/wiki/File:Relief-Moskovskaya.png), CC BY-SA 2.0

The rivers are lines drawn along the rivers of these maps. For some of them
[Relief Map of Smolensk Oblast.png](https://commons.wikimedia.org/wiki/File:Relief_Map_of_Smolensk_Oblast.png) (Nzeemin, CC BY-SA 2.0) and
[Relief Map of Ryazan Oblast.png](https://commons.wikimedia.org/wiki/File:Relief_Map_of_Ryazan_Oblast.png) (Виктор В, public domain) were
used too. Changes: colours matched and softened; modern borders and reservoirs removed. The exact file names are in `maps.json`.

**The city plans** are in the public domain:

- [Plan SPB 1804.jpg](https://commons.wikimedia.org/wiki/File:Plan_SPB_1804.jpg), by A. Savinkov
- [1805 map of Moscow by freres Courtener.jpg](https://commons.wikimedia.org/wiki/File:1805_map_of_Moscow_by_freres_Courtener.jpg)
- [1813 moscow-pozar.jpg](https://commons.wikimedia.org/wiki/File:1813_moscow-pozar.jpg), by A. N. Bulgakov. It is stretched to fit the plan
  of 1805, so that one can fade into the other.

They were matched to today's coordinates at churches, palaces, squares and bridges whose position is known: 9 in Petersburg and 23 in
Moscow. To test this, each of these points was left out in turn. It then came out 65 metres from its true place in Petersburg and 97 in
Moscow (the median). The worst were about 400 metres off, near the edges. Changes: colours softened, rivers tinted blue.

To cut a plan again, download the full-size file from its page and run one of these:

```
python make_video.py plan petersburg "Plan SPB 1804.jpg"
python make_video.py plan 1805 "1805 map of Moscow by freres Courtener.jpg"
python make_video.py plan 1813 "1813 moscow-pozar.jpg"
```

## Licence

The video, the relief map, `video.toml` and the script: [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). The relief map
requires this licence for the video. Each picture keeps its own licence, given in `video.toml` next to the picture. The fonts are under the
SIL Open Font License (see `fonts/`). If you publish a changed version, say what you changed.
