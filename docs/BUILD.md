# 构建与验证

## 运行时布局

仓库只追踪源码。要构建与发布包等价的安装器，需要在 `bundle/` 下补齐 Windows 运行时：

```text
bundle/
  python.exe
  pythonw.exe
  Lib/site-packages/       requirements.txt 中的依赖
  DLLs/                    Python 运行时 DLL
  tcl/                     Tk 资源
  assets/pose_landmarker_full.task
  VERSION                  单一版本真源（仓库已包含）
  requirements-cloud.txt   Colab / 云端 Worker 依赖（仓库已包含）
  scripts/                 仓库已包含
  ui/                      仓库已包含（含原生 ES Modules `ui/js/`）
```

已验证环境为 Windows x64、CPython 3.12.14。依赖版本见根目录 `requirements.txt`。

姿态模型使用 MediaPipe Pose Landmarker full：

- 文件：`bundle/assets/pose_landmarker_full.task`
- SHA256：`4EAA5EB7A98365221087693FCC286334CF0858E2EB6E15B506AA4A7ECDCEC4AD`
- 来源：MediaPipe Pose Landmarker，Apache-2.0，详见 `THIRD_PARTY_NOTICES.md`

`imageio-ffmpeg` 会随 Python 依赖提供 FFmpeg 可执行文件，用于本地生成兼容回放副本。不要把二进制或虚拟环境提交到 Git。

## 自检

```powershell
bundle/python.exe -B -X utf8 bundle/scripts/check.py
bundle/python.exe -B -X utf8 tests/verify_insights.py
bundle/python.exe -B -X utf8 tests/verify_cloud.py
bundle/python.exe -B -X utf8 tests/verify_power_chain.py
bundle/python.exe -B -X utf8 tests/verify_gpt_coach.py
bundle/python.exe -B -X utf8 tests/verify_classification.py
bundle/python.exe -B -X utf8 tests/verify_v090.py
bundle/python.exe -B -X utf8 tests/verify_v100.py
```

预期自检会打印版本 `1.0.0`、FFmpeg、OpenCV 与 Python 版本。洞察聚合、云端队列/步法/AI 教练接口、动力链时序/单条删除、GPT 分析包/JSON 导入/个人档案、动作分类与编辑重算、v0.9.0 及 v1.0.0 综合回归测试应全部通过。测试在临时目录中构造合成视频、姿态和占位模型，不需要个人视频或真实 AI 密钥。

## 打包

在仓库根目录执行：

```powershell
bundle/python.exe -B -X utf8 build_release.py
```

脚本会检查关键文件、拒绝视频文件和本机用户名，并生成 `payload.zip`。随后用 .NET Framework 4 的 C# 编译器生成当前用户安装器：

```powershell
New-Item -ItemType Directory -Force outputs | Out-Null
& 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe' /nologo /codepage:65001 /platform:x64 /optimize+ /r:System.IO.Compression.dll /r:System.Windows.Forms.dll /r:System.Web.Extensions.dll /resource:payload.zip,payload /out:outputs\TennisCoach-Setup-1.0.0-x64.exe Install.cs
```

`payload.zip`、`outputs/` 和运行时目录都被 `.gitignore` 排除。
安装器从 v0.8.1 起使用覆盖升级流程：每次运行都解压到新的 `App-<版本>-<guid>` 目录，请求旧工作台退出，验证后更新快捷方式和卸载登记，并清理已退出的旧版本目录；配置、训练记录和个人档案不迁移、不覆盖。
云端 Colab 笔记本位于 `notebooks/TennisCoach_Colab.ipynb`，不会打入安装包；本地工作台发送任务时会把 `runtime/` 复制到 Google Drive 同步目录。

## 手工验收

启动隔离实例：

```powershell
$env:TENNIS_COACH_HOME = (Resolve-Path 'bundle').Path
$env:TENNIS_COACH_NO_SHORTCUT = '1'
bundle/python.exe -B -X utf8 bundle/scripts/studio.py --no-browser --port 8877
```

浏览器打开 `http://127.0.0.1:8877/`。验收时使用公开样片或自备测试视频，不要把个人视频复制进仓库目录。

## 第三方说明

第三方组件、上游项目和许可证见 `THIRD_PARTY_NOTICES.md`。从源码重新分发安装包前，应再次核对随包二进制依赖的许可证。
