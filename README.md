<p align="center">
  <img src="docs/images/banner.webp" width="860" alt="ClipFarm">
</p>

<h3 align="center">Long streams in. Short clips out.</h3>

<p align="center">It finds the moments worth keeping, cuts and captions them, and waits for your yes.</p>

<p align="center">
  <img src="https://img.shields.io/badge/runs%20on-your%20own%20computer-c6f135?style=flat-square" alt="Runs on your own computer">
  <img src="https://img.shields.io/badge/made%20with-Python-3f8ef0?style=flat-square" alt="Made with Python">
  <img src="https://img.shields.io/badge/clips-1080x1920-8a8a94?style=flat-square" alt="Clips are 1080 by 1920">
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-MIT-2a8f4f?style=flat-square" alt="MIT licence"></a>
</p>

<p align="center">
  <a href="docs/images/clipfarm-trailer.mp4"><b>Watch the trailer</b></a> &nbsp;&bull;&nbsp;
  <a href="#install-on-windows">Install</a> &nbsp;&bull;&nbsp;
  <a href="#what-it-does">What it does</a> &nbsp;&bull;&nbsp;
  <a href="#what-works-today">Status</a> &nbsp;&bull;&nbsp;
  <a href="https://github.com/JlordS32/clipfarm-night-studio">Night Studio</a> &nbsp;&bull;&nbsp;
  <a href="#docs">Docs</a>
</p>

<p align="center">
  <a href="docs/images/clipfarm-trailer.mp4"><img src="docs/images/clipfarm-trailer.webp" alt="ClipFarm trailer: a live stream is recorded at 3 AM, cut into a captioned clip, approved and uploaded"></a>
</p>

<p align="center"><sub><a href="docs/images/clipfarm-trailer.mp4">Watch it with sound</a> (48 seconds). The live watching and upload screens are the real app with sample data. Stream footage is from the Kai Cenat Live channel on YouTube. Kai Cenat is not affiliated with ClipFarm and does not endorse it. The footage is not covered by this repository's MIT licence.</sub></p>

> [!NOTE]
> **ClipFarm is finished for now and may have bugs.** I'm not actively developing it, but I may pick it up again if it gains traction. Pull requests and fixes are welcome. See [how to contribute](CONTRIBUTING.md), and star the repo if you'd like to see it continue.

ClipFarm turns long streams and recordings into short vertical clips. Everything runs on your own computer, and nothing is published until you approve it. This repository is the engine. [Night Studio](https://github.com/JlordS32/clipfarm-night-studio) is the web app in the pictures below, shown with demo data.

<table>
  <tr>
    <td width="50%"><img src="docs/images/find-moments.webp" alt="Moments found in a recording"><br><p align="center">It finds the moments</p></td>
    <td width="50%"><img src="docs/images/clip-review.png" alt="Reviewing a finished clip"><br><p align="center">You say yes or no</p></td>
  </tr>
  <tr>
    <td><img src="docs/images/automations.webp" alt="Rules for live channels"><br><p align="center">Your rules decide what gets recorded</p></td>
    <td><img src="docs/images/publishing.webp" alt="The publishing queue"><br><p align="center">Approved clips wait in a queue</p></td>
  </tr>
</table>

## What it does

| Step | What happens |
| --- | --- |
| **Find** | Scans a YouTube recording or Twitch VOD and ranks moments by loudness, YouTube's "Most replayed" graph and chat activity |
| **Cut** | Renders 1080x1920 clips with word-by-word captions, built-in layouts for webcam and gameplay, and layouts you design yourself |
| **Choose** | Can ask Codex, Claude Code or a model API to pick the cut and write the title. This is off by default, and clips render without it |
| **Watch** | Watches live channels and records only what your rules allow |
| **Publish** | Queues approved clips for YouTube, TikTok, Instagram and Facebook, using developer apps you register |

## What works today

It is an early project built for one owner on one Windows machine.

| Part | How far it has been tested |
| --- | --- |
| YouTube upload | One real clip so far |
| TikTok, Instagram and Facebook | Only against stand-in services |
| Live watching | Short checks only |

[Current status](docs/project-status.md) lists what works and what does not.

## Use it responsibly

Get permission from the creator before you clip or repost their stream, and follow the terms of each platform and model provider you connect. ClipFarm credits and links the source, but it cannot give you the rights to it.

## Install on Windows

You need 64-bit Windows 10 or 11, about 3 GB of free disk space plus room for your clips, and Microsoft's Visual C++ runtime, which most PCs already have. The installer tells you if it is missing. Nothing else needs administrator rights.

1. [Download ClipFarm](https://github.com/JlordS32/clipfarm-backend/archive/refs/heads/main.zip) and extract it to a folder you will keep, such as `Documents\ClipFarm`.
2. Double-click `install.cmd`. It downloads everything ClipFarm needs, including Night Studio and its own database.
3. Double-click `start.cmd`. Your browser opens Night Studio, and the sign-in code is already copied for you to paste.

Windows may warn that the files came from the internet. The scripts are plain text in [`scripts/windows`](scripts/windows), so you can read them first.

Keep the `start.cmd` window open while you use ClipFarm, and press Ctrl+C in it to stop. Your clips, settings and database stay in `%LOCALAPPDATA%\ClipFarm`. The [Windows install guide](docs/windows-install.md) covers updating, removing and fixing problems.

## Run the full app

The Windows installer above sets all of this up. To do it by hand, the full app adds a PostgreSQL queue, separate workers and a private local API, which Night Studio needs. Install PostgreSQL, copy `.env.example` to `.env`, fill in the two values, then follow the [service setup guide](docs/service-setup.md). `clipfarm offline` keeps working without a database.

```powershell
clipfarm migrate
clipfarm start
```

`clipfarm start` runs the API, scanner, worker and publisher together. With it running, set up [Night Studio](https://github.com/JlordS32/clipfarm-night-studio) and open it in your browser.

To queue a file from a second terminal instead:

```powershell
clipfarm submit recording.mp4 --creator creator --source-url https://example.com/broadcast --model gpt-5.6-sol --key recording-001
clipfarm status
```

Submission queues work; the worker does it. AI editing is off until you turn it on.

## Work on the code

You need Python 3.12, [uv](https://docs.astral.sh/uv/), FFmpeg and Git. From the repository root, in PowerShell:

```powershell
uv sync --locked --python 3.12.10
.\.venv\Scripts\Activate.ps1
python -m unittest discover -s tests -v
```

The [development guide](docs/development.md) has the tested versions, the daily checks, running on your own recording and how to reproduce a run.

## Docs

- [Development](docs/development.md): setup, checks and dependencies
- [Architecture](docs/architecture.md): how the parts fit together
- [API reference](docs/api.md) and [database schema](docs/schema.md)
- [Live setup](docs/live-service.md): watching channels
- [Evaluation](docs/evaluation-guide.md): analysing saved reports
- [Everything else](docs/README.md)

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Report security problems privately, as described in [SECURITY.md](SECURITY.md).

## Licence

[MIT](LICENSE). Code, fonts and models from others are listed in [third-party notices](THIRD_PARTY_NOTICES.md).
