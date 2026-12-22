# Third-party notices

ClipFarm is released under the [MIT License](LICENSE). It also includes or downloads the work below, under the licenses shown.

## gtavi-claudecode

The saved-source heuristic detector adapts scoring concepts and logic from [gtavi-claudecode](https://github.com/Bodila51/gtavi-claudecode). The webcam-box geometry in `src/clip_factory/features/processing/framing/webcam_box.py` is adapted from its `scripts/facecam.py`.

```text
MIT License

Copyright (c) 2026 Bodila51

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
```

## YuNet face detector

The framing estimator downloads the YuNet model (`face_detection_yunet_2023mar.onnx`) from the [OpenCV Model Zoo](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) on first use. The model is not committed to this repository.

MIT License

Copyright (c) 2020 Shiqi Yu <shiqi.yu@gmail.com>

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

## Clip fonts

Rendered clips use display fonts bundled in `src/clip_factory/features/processing/fonts/`, each from [google/fonts](https://github.com/google/fonts) under the SIL Open Font License 1.1. Each font's copyright notice and license text are in the `OFL.txt` beside it: Archivo Black, Anton, Bebas Neue, Bangers, Titan One, Russo One, Alfa Slab One and Rubik Mono One. The fonts are unmodified and are not sold on their own.

## Agent skills

The folders under `.agents/skills/` and `.claude/skills/` are copies of published skills. Each keeps its own `LICENSE` file; sources are listed in [.claude/skills/README.md](.claude/skills/README.md).
