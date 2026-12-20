# Third-Party Notices

本项目在 `dukesky/rate-my-tennis-skill` 的基础上持续改造，并增加了本地工作台、回放、球路人工确认、训练洞察与安装器。

## Rate My Tennis

- 项目：https://github.com/dukesky/rate-my-tennis-skill
- 参考提交：`bc77498022dde6d7a3b1d42ffb4bf4f699884b54`
- 许可证：MIT

```text
MIT License

Copyright (c) 2026 Rate My Tennis contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

上游 `NOTICE` 还包含：

```text
skill/rate-my-tennis/assets/pose_landmarker_full.task
  MediaPipe Pose Landmarker model, (c) Google LLC, distributed under the Apache License 2.0.
  https://ai.google.dev/edge/mediapipe/solutions/vision/pose_landmarker
  https://www.apache.org/licenses/LICENSE-2.0
```

## 随包运行时与依赖

以下组件不提交到本仓库，由构建环境放入 `bundle/`。它们保留各自上游许可证：

- CPython 3.12：Python Software Foundation License 2.0
- MediaPipe：Apache-2.0
- OpenCV：Apache-2.0
- NumPy：BSD-3-Clause
- Pillow：HPND
- Matplotlib：PSF-based / BSD-compatible
- imageio-ffmpeg：MIT 包装层，随包 FFmpeg 二进制的许可证取决于构建配置
- python-dateutil：Apache-2.0 / BSD
- sounddevice：MIT
- absl-py、flatbuffers、PyYAML、cffi、pycparser、contourpy、cycler、fonttools、kiwisolver、packaging、pyparsing、tzdata 等传递依赖保留各自许可证

重新分发安装包前，应以实际打包的二进制和包元数据为准核对许可证与 NOTICE。
