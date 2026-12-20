# Test files

Small real files for trying convertly by hand, sorted by category. From the repo root:

```sh
convertly test-files/images/red-panda.jpg -t webp
convertly test-files/images/* -t png -o out
convertly test-files/subtitles/example.srt -t vtt
convertly test-files/documents/garden-guide.pdf -t md -o out
convertly test-files/documents/garden-guide.pdf -t txt -o out
```

## Downloaded

| File | Source | License |
|:--|:--|:--|
| `images/red-panda.jpg` | [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Red_panda_at_Nogeyama_Zoo_(lossless_crop_with_JPEG_Cropper).jpg), Syced | CC0 |
| `images/dice-transparent.png` | [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:PNG_transparency_demonstration_1.png), Ed g2s, Daniel G., CyberShadow | CC BY-SA 3.0 |
| `images/horse-animated.gif` | [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Muybridge_race_horse_animated_184px.gif), Eadweard Muybridge | public domain |
| `images/dyson-ring.webp` | [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Dyson_ring_2.webp), Wikideas1 | CC0 |
| `images/hopper.bmp`, `hopper.tif`, `balloon.jp2` | [Pillow tests](https://github.com/python-pillow/Pillow/tree/main/Tests/images) | MIT-CMU (Pillow) |
| `images/iphone-13-pro.heic` | [Digital Camera Corpus, iPhone 13 Pro, IMG_8565.HEIC](https://github.com/thorsted/digicam_corpus/blob/81c29d98934dc55c771bbc9ae3b54d2570e696de/Apple/iPhone%2013%20Pro/IMG_8565.HEIC) | [CC0 1.0](https://github.com/thorsted/digicam_corpus/blob/master/LICENSE) |
| `audio/speech-romansh.flac` | [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Rm-sursilv-igl_apparat_da_fotografar.flac), Erwin Ardüser | CC0 |
| `audio/example.ogg` | [Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Example.ogg), JesseW | CC BY-SA 3.0 |
| `audio/t-rex-roar.mp3`, `video/flower.webm` | [MDN](https://developer.mozilla.org/) interactive examples | CC0 |
| `audio/pluck.wav` | [CPython tests](https://github.com/python/cpython/tree/main/Lib/test/audiodata) | PSF-2.0 (CPython) |
| `video/rabbit.mp4` | [MDN learning area](https://github.com/mdn/learning-area/tree/main/html/multimedia-and-embedding/video-and-audio-content) | CC0 |
| `documents/basic.pdf` | [pdf.js tests](https://github.com/mozilla/pdf.js/tree/master/test/pdfs) | Apache-2.0 |
| `documents/password.pdf` | [pikepdf tests](https://github.com/pikepdf/pikepdf/tree/main/tests/resources) | public domain |
| `structured/package.json` | [Express](https://github.com/expressjs/express) | MIT |
| `structured/compose.yaml` | [awesome-compose](https://github.com/docker/awesome-compose/tree/master/prometheus-grafana) | CC0 |
| `structured/several-documents.yaml` | [Kubernetes examples](https://github.com/kubernetes/examples) | Apache-2.0 |
| `structured/Cargo.toml` | [ripgrep](https://github.com/BurntSushi/ripgrep) | Unlicense or MIT |
| `structured/pom.xml` | [JUnit 4](https://github.com/junit-team/junit4) | EPL-1.0 |
| `structured/Info.plist` | [Alamofire](https://github.com/Alamofire/Alamofire) | MIT |

The `tables/*` files were made for convertly from one list of capitals (and a small budget), CC0.

The other `video/rabbit.*` files are the first 5 seconds of `rabbit.mp4`, and the other `audio/example*` files are
`example.ogg`, both converted with ffmpeg. The `example*` files keep the CC BY-SA 3.0 license.

## Hand-authored

| File | Notes |
|:--|:--|
| [`documents/garden-guide.pdf`](documents/garden-guide.pdf) | One-page PDF with headings, a bulleted list and a ruled table for trying Markdown and plain-text extraction |
| `subtitles/example.srt`, `example.vtt`, `example.ass`, `example.ssa`, `example.sub` | Small English subtitle samples for each supported format; the MicroDVD file states its frame rate |

## Files that fail on purpose

| Conversion | Why |
|:--|:--|
| `documents/password.pdf` without a password | It is encrypted; the password is `user` |
| `structured/several-documents.yaml` to anything | It holds 6 YAML documents |
| `structured/compose.yaml` to `toml` or `plist` without `--null` | They cannot hold its empty value (null) |
| `tables/capitals.sqlite` without `--table` | It holds two tables, `capitals` and `cities` |
| `tables/capitals-cp1251.csv` without `--encoding cp1251` | It is not UTF-8 |
| `structured/package.json` to a table format | Nested JSON is not a list of records |

There is no `.ape` file: no complete, small one was found.
